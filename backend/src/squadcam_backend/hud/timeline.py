"""HUD event timeline: per-frame reads to events, the stored record, and the facts block.

`derive_events` turns `readers.FrameRead`s into events (ported from the spike's
`derive.py`); `classify_owner_icons` asks the DGX router for the weapon-icon class of
the owner's own new kill lines; `build_timeline` runs both inside one wall budget and
returns the `clips.hud_events_json` record; `read_clip_hud` is the never-raising stage
the worker and the trim path call; `facts_block` renders a record for detection's
prompt.

Event kinds (the contract the auto editor reads; no game names): `down` (t, t_end,
killer/title/weapon/weapon_class/card_t from the killer card), `deploy` and `black`
(t, t_end), `kill` (killer, victim, owner_killer, owner_victim, icon_class,
pre_existing, conf, y), `label` and `ribbon` (text), `banner` (t, t_end, text: the
centre banner row's stakes words). Every event carries `reader`:
`template`, `luma` or `ocr`; a model-read icon class adds `icon_reader: "vlm"`.
"""

from __future__ import annotations

import base64
import logging
import re
import threading
import time
from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from ..auto_edit import analysis_rendition_path
from ..config import Settings, get_settings
from ..db import engine
from ..dgx_http import session_key
from ..errors import describe, summarize
from ..models import Clip, Game, Gamertag, User
from . import readers
from .games import GameHud, hud_for_game
from .readers import FrameRead

log = logging.getLogger("squadcam.hud")

RECORD_VERSION = 1
Event = dict[str, Any]

# A kill-feed track stays alive while its (killer, victim) pair is seen within this
# many seconds; lines scroll and fade over ~0.3 s, so a re-read inside it is the same line.
TRACK_LIVE_S = 3.0
# A new track needs a weapon icon and this OCR confidence, because fading lines garble
# into new-looking names (without it 309 produced eight phantom owner kills).
NEW_TRACK_CONF = 0.8
# A line read on the row a live track of the same killer held at most this long ago
# (within REREAD_ROW_PX) is a re-read of that track when its victim is this similar,
# because a fading line can garble past `_similar` while staying on its row (309 at
# 2 fps: neighXTOE re-read as haigbXT08, ratio 0.56, at 18.5 s). The ratio alone can't
# decide it: two real victims of one killer reach 0.55 (spatial_tub57/greatgait8).
REREAD_ROW_S = 1.0
REREAD_ROW_PX = 4
REREAD_RATIO = 0.4
# The icon crop prefers the line's next sighting within this window, because the
# frame where a line first shows can catch the feed mid-scroll with rows overlapping.
ICON_SETTLE_S = 1.0
# A label or ribbon re-read within this many seconds is the same one.
LABEL_DEDUPE_S = 4.0
# Down, deploy and black spans are merged across gaps up to this long, because the
# prompts flicker as the down state hands over to the killer card.
SPAN_MERGE_GAP_S = 1.0
# One icon call never waits longer than this, whatever the stage budget has left.
ICON_CALL_MAX_S = 60.0
# Owner kill lines this close together are one burst in the facts block.
BURST_S = 1.0

ICON_CLASSES = (
    "gun", "sniper", "gadget", "launcher", "vehicle", "melee", "squad_wipe", "environment",
    "unknown",
)
_ICON_PROMPT = (
    "This is ONE line of a Battlefield 6 kill feed, upscaled: `killer [weapon icon] "
    "[optional modifier icons] victim`. Classify the main weapon icon between the two "
    "names: gun (rifle, SMG, LMG, shotgun, pistol silhouette), sniper (long rifle with a "
    "scope), gadget (C4 block, mine, grenade, smoke canister, launcher ammo, any small "
    "equipment), launcher (rocket launcher tube), vehicle (tank, jeep, helicopter, jet "
    "silhouette), melee (knife), squad_wipe (several skulls), environment (no killer / "
    "fall / X), or unknown. Answer JSON only: {\"icon\": str}."
)

FACTS_HEADER = (
    "HUD events (read from the screen; times are exact; an event missing here may still "
    "have happened):"
)
FACTS_ABSENCE = (
    "Absence is not evidence: the reader misses kill-feed lines on bright sky or sand, so "
    "a kill, label or death missing from this list may still have happened."
)


# --- fuzzy gamertags (ported from the spike's names.py) ------------------------

# OCR confusions seen on these fonts (0/O, 1/l/I, 5/S, 8/B ...) fold to one symbol.
_FOLD = str.maketrans({
    "0": "o", "1": "l", "i": "l", "|": "l", "5": "s", "8": "b", "6": "b", "2": "z",
    "_": "", " ": "", "-": "",
})


def fold(s: str) -> str:
    return s.lower().translate(_FOLD)


def lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# An OCR'd name may carry this many extra characters around a gamertag and still
# match it inside (`WlfRunnerX`: the kill-confirm X icon read as a letter; `6 m
# WolfRunner`: a world-marker distance fused on), because a whole-string edit distance
# counts the extras against the name's budget.
NAME_EXTRA_CHARS = 4


def name_match(a: str, b: str) -> bool:
    """OCR'd name `a` is gamertag `b` after folding: edit distance <= len/4 for the
    whole string, or for a window of `a` the gamertag's length +-1 when `a` is no shorter
    and longer by at most NAME_EXTRA_CHARS."""
    fa, fb = fold(a), fold(b)
    if not fa or not fb:
        return False
    budget = max(1, len(fb) // 4)
    if lev(fa, fb) <= budget:
        return True
    if len(fb) < 5 or not len(fb) <= len(fa) <= len(fb) + NAME_EXTRA_CHARS:
        return False
    return any(lev(fa[i:i + n], fb) <= budget
               for n in (len(fb) - 1, len(fb), len(fb) + 1)
               for i in range(len(fa) - n + 1))


# A word of a feed line's right-hand text this similar to one of the game's
# `feed_comms_words` marks a comms line; 0.75 takes the garbles seen on 312 (`Ringed`,
# `inged`, `Lancele`, `Caneeled`) while a gamertag rarely holds a whole comms word.
COMMS_WORD_RATIO = 0.75


def is_comms(victim: str, game: GameHud) -> bool:
    """The feed line's right-hand text is a comms message (a ping), not a victim. A
    comms word under 5 letters must match a word exactly (`ping`, never `Pingu99x`); a
    longer one matches a word or its head fuzzily (`Pingedidanger`, merged by OCR)."""
    words = [w for w in re.split(r"[^a-z]+", victim.lower()) if w]
    for c in game.feed_comms_words:
        if len(c) < 5:
            if c in words:
                return True
            continue
        if any(SequenceMatcher(None, w, c).ratio() >= COMMS_WORD_RATIO
               or SequenceMatcher(None, w[:len(c)], c).ratio() >= COMMS_WORD_RATIO
               for w in words if len(w) >= 4):
            return True
    return False


def _similar(a: str, b: str) -> bool:
    """Two folded reads are the same player despite OCR noise (fading lines garble)."""
    if not a or not b:
        return False
    return lev(a, b) <= max(1, len(b) // 4) or SequenceMatcher(None, a, b).ratio() >= 0.6


# Share of the shorter read a common run must cover for two killer reads to be one
# player; 0.7 takes `stormle`/`ormlercoastss` (5 of 7) and every substring.
FRAGMENT_COVER = 0.7


def _same_killer(fk: str, tk: str) -> bool:
    """Folded killers are the same player, a missing one matching anything; so are two
    reads sharing a run of 3+ characters that covers FRAGMENT_COVER of the shorter,
    because a line half-hidden by fire or fading reads as `Wol`/`W0l` for WolfRunner
    (312) or `Stormie` against an earlier `soast55` (309) and would start a phantom
    track."""
    if not fk or not tk or _similar(fk, tk):
        return True
    short, long_ = sorted((fk, tk), key=len)
    run = SequenceMatcher(None, short, long_).find_longest_match().size
    return run >= 3 and run >= FRAGMENT_COVER * len(short)


def _is_reread(t: float, y: int, fk: str, fv: str, track: list[Any]) -> bool:
    """A garbled re-read of `track` ([t_last, killer, victim, y_last]) on its own row:
    same killer, the row it held within REREAD_ROW_S, a loosely similar victim. A track
    already seen in this frame is another line, so it never absorbs a second one."""
    t_last, tk, tv, ty = track[:4]
    return (
        t_last < t and t - t_last <= REREAD_ROW_S + 1e-6 and abs(y - ty) <= REREAD_ROW_PX
        and _same_killer(fk, tk) and SequenceMatcher(None, fv, tv).ratio() >= REREAD_RATIO
    )


def split_owner_prefix(text: str, owners: Sequence[str]) -> tuple[str, str] | None:
    """(owner gamertag, victim) when a killer-less feed line's single OCR box starts
    with an owner's gamertag followed by 2+ more characters, else None, because OCR
    merges a short victim into the owner's name across the weapon icon (`WolfRunnerZi`,
    clip 312)."""
    # Raw index of each folded character, because fold drops spaces, `_` and `-`.
    kept = [i for i, ch in enumerate(text) if fold(ch)]
    ft = fold(text)
    for o in owners:
        fo = fold(o)
        n = len(fo)
        if n < 5 or len(ft) < n + 1:
            continue
        # The best-matching head length, ties to the gamertag's own, because a shorter
        # window inside the budget would hand the name's last letter to the victim.
        k = min((n, n - 1, n + 1), key=lambda k: lev(ft[:k], fo))
        if lev(ft[:k], fo) <= max(1, n // 4) and len(ft) - k >= 2:
            victim = text[kept[k]:].strip(" -_")
            if len(fold(victim)) >= 2:
                return o, victim
    return None


def _is_fragment(t: float, y: int, fk: str, fv: str, track: list[Any]) -> bool:
    """A partial read of a live `track`'s line by the same killer: the victim is a piece
    of the track's victim (`ger` of `Pinged danger`, `asilic` of `Basilip`), because
    fire, smoke and fading hide part of a line. 2-character pieces count only on a comms
    track, because a real 2-character victim (Zi) can sit inside a longer name. On a
    comms track the row alone may stand in for the killer, because both names garble."""
    t_last, tk, tv, ty, comms = track
    return (
        t_last < t and t - t_last <= TRACK_LIVE_S
        and (_same_killer(fk, tk) or (comms and abs(y - ty) <= REREAD_ROW_PX))
        and (len(fv) >= 3 or comms) and fv in tv
    )


def _match_track(tracks: list[list[Any]], t: float, y: int, fk: str,
                 fv: str) -> list[Any] | None:
    """The live track a feed read belongs to, else None: the same pair seen within
    TRACK_LIVE_S, else a garbled re-read on its row, else a fragment. Each rule in turn,
    the nearest row winning within one, because two lines can read alike (a squadmate's
    two "Pinged danger" lines) and the wrong one moves a track off its row."""
    rules: tuple[Callable[[list[Any]], bool], ...] = (
        lambda tr: (tr[0] < t and t - tr[0] <= TRACK_LIVE_S
                    and _similar(fv, tr[2]) and _same_killer(fk, tr[1])),
        lambda tr: _is_reread(t, y, fk, fv, tr),
        lambda tr: _is_fragment(t, y, fk, fv, tr),
    )
    for rule in rules:
        track = min((tr for tr in tracks if rule(tr)),
                    key=lambda tr: abs(tr[3] - y), default=None)
        if track is not None:
            return track
    return None


# --- derivation -------------------------------------------------------------------


def norm_label(tok: str, game: GameHud) -> tuple[str, str] | None:
    """An OCR token to (`text`, kind) when it fuzzy-matches the game's label or ribbon
    vocabulary (`KILLX2` -> `KILL x2`, `VEHICLE DAMAGE ×2` -> `VEHICLE DAMAGE x2`,
    `MARAUDER6` -> `MARAUDER 6`), else None. The Unicode `×` becomes X before the
    strip, because the OCR reads the multiplier sign as `×` as often as `x`."""
    t = re.sub(r"[^A-Z0-9 ]", "", tok.replace("×", "X").upper()).strip()
    t = re.sub(r"\s+", " ", t)
    if len(t) < 4:
        return None
    base = re.sub(r" ?X?\d+$", "", t)
    best: tuple[str, str] | None = None
    best_rank: tuple[int, int] = (-1, 0)
    for v in (*game.label_vocab, *game.ribbon_vocab):
        dist = lev(base, v)
        if not (base.startswith(v) or dist <= max(1, len(v) // 5)):
            continue
        mult = re.search(r"X ?(\d)$", t)
        num = re.search(r"(\d+)$", t)
        if v in game.counted and num:
            cand = f"{v} {num.group(1)}"
        elif mult:
            cand = f"{v} x{mult.group(1)}"
        else:
            cand = v
        # The entry closest to the whole string, then the longest: `KILLS CONFIRMED`
        # starts with KILL but is one edit from KILL CONFIRMED, `SQUAD SPOT ASSIST` is
        # three edits from SQUAD PILOT ASSIST, and `FFENSIVE` one from OFFENSIVE and two
        # from DEFENSIVE.
        rank = (-dist, len(v))
        if best is None or rank > best_rank:
            best, best_rank = (cand, v), rank
    if best is None:
        return None
    return best[0], "ribbon" if best[1] in game.ribbon_vocab else "label"


# Because the shortest fuzzy-safe suffix is the two-word SECONDS LEFT (12), while
# DOWNED (6) and DEAD (4) are one edit from everyday words.
BANNER_SUFFIX_FUZZ_MIN = 10
# A whole-banner match allows one edit per 5 characters but never more than this,
# because no real banner needs more (the 200,732-box inventory sweep, 2026-10-15, has
# none past 2, and SQUAD WIPE needs its 2: SOUAL WIPE, SOLAD WIPE, SQUAD WI), while the
# 3-4 that `len // 5` gives the long strings only widen what other centre text can hit.
BANNER_MAX_EDITS = 2
# A <name> before DOWNED/DEAD shorter than this (spaces dropped) is an OCR fragment
# (`m |Downed`, `X Dead` from the kill feed). A 2-character squadmate (Zi, 312) loses
# their banner to it, because 1-2 character heads are almost all fragments.
BANNER_MIN_HEAD = 3


def norm_banner(tok: str, game: GameHud) -> str | None:
    """A centre-banner OCR string to its banner text when it is one of the game's
    stakes banners (`SOUAD WIPE` -> `SQUAD WIPE`, `REDFOX13 DOWNED`), else None. A
    trailing number is dropped first, because world-marker distances fuse onto the row
    (`LAST SQUAD MEMBER ALIVE 150`)."""
    t = re.sub(r"[^A-Z0-9 ]", "", tok.upper()).strip()
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r" ?\d+M?$", "", t)
    # Because no stakes banner is shorter than a short name plus DEAD, and a 1-3
    # character string is an OCR fragment that edit distance would land anywhere.
    if len(t) < 4:
        return None
    best = min(game.banner_vocab, key=lambda v: lev(t, v), default=None)
    if best is not None and lev(t, best) <= min(max(1, len(best) // 5), BANNER_MAX_EDITS):
        return best
    for suffix in game.banner_suffixes:
        words = suffix.split()
        parts = t.split()
        if len(parts) <= len(words):
            continue
        tail = " ".join(parts[-len(words):])
        head = " ".join(parts[: -len(words)])
        # Exact for a short suffix, because one edit turns DEAD into LEAD, HEAD, DEAL
        # and DAD (WE HAVE TAKEN THE LEAD read as a squadmate's death in 7 inventory
        # clips); one edit per 6 characters only from BANNER_SUFFIX_FUZZ_MIN up
        # (SECONDS LEFT), where no common word sits that close.
        tolerance = len(suffix) // 6 if len(suffix) >= BANNER_SUFFIX_FUZZ_MIN else 0
        if lev(tail, suffix) > tolerance:
            continue
        if any(_squash(head).endswith(_squash(p)) for p in game.banner_not_prefixes):
            return None
        if suffix in ("DOWNED", "DEAD") and (
                len(head.replace(" ", "")) < BANNER_MIN_HEAD
                or set(head.split()) <= game.banner_generic_heads):
            return None
        return f"{head} {suffix}"
    return None


def _squash(text: str) -> str:
    """Spaces dropped and a 0 read as O, so `ISEEYOU` and `I SEE Y0U` compare equal to
    `SEE YOU` as a suffix."""
    return text.replace(" ", "").replace("0", "O")


def _spans(reads: list[FrameRead], pred: Callable[[FrameRead], bool]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    start: float | None = None
    last = 0.0
    for r in reads:
        if pred(r):
            start = r.t if start is None else start
            last = r.t
        elif start is not None:
            out.append((start, last))
            start = None
    if start is not None:
        out.append((start, last))
    merged: list[tuple[float, float]] = []
    for a, b in out:
        if merged and a - merged[-1][1] <= SPAN_MERGE_GAP_S + 1e-6:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def _matches_state(r: FrameRead, game: GameHud, state: str) -> bool:
    return any(
        r.ncc.get(spec.name, 0.0) >= game.ncc_on for spec in game.templates if spec.state == state
    )


def _card_fields(reads: list[FrameRead], a: float, b: float) -> dict[str, Any]:
    """The killer card over one down span: `card_t` = the first frame the card gate
    matched, each field the most common non-empty read (the card animates in, so the
    first frame can read garbage)."""
    cards = [r for r in reads if a <= r.t <= b and r.card is not None]
    if not cards:
        return {}
    out: dict[str, Any] = {"card_t": cards[0].t}
    for name in ("killer", "title", "weapon", "weapon_class"):
        values = [c.card[name] for c in cards if c.card and c.card.get(name)]
        if values:
            out[name] = Counter(values).most_common(1)[0][0]
    return out


def _frame_interval(reads: list[FrameRead], fps: float | None) -> float:
    if fps:
        return 1.0 / fps
    if len(reads) >= 2:
        return reads[1].t - reads[0].t
    return 0.5


def derive_events(
    reads: list[FrameRead],
    game: GameHud,
    owner_gamertags: Iterable[str],
    *,
    fps: float | None = None,
) -> list[Event]:
    """Per-frame reads to events, sorted by time. Times are the first sampled frame
    showing the event (no back-dating: offline reads land within one frame)."""
    owners = [g for g in owner_gamertags if g]
    interval = _frame_interval(reads, fps)
    events: list[Event] = []

    for a, b in _spans(reads, lambda r: r.luma < game.black_luma):
        events.append({"t": a, "t_end": b, "kind": "black", "reader": "luma"})
    for a, b in _spans(reads, lambda r: _matches_state(r, game, "deploy")):
        events.append({"t": a, "t_end": b, "kind": "deploy", "reader": "template"})
    for a, b in _spans(reads, lambda r: _matches_state(r, game, "down")):
        events.append({"t": a, "t_end": b, "kind": "down", "reader": "template",
                       **_card_fields(reads, a, b)})

    # [t_last, folded killer, folded victim, y_last, comms]
    tracks: list[list[Any]] = []
    for r in reads:
        for ln in r.feed:
            killer, victim, split = ln.killer, ln.victim, False
            if killer is None:
                parts = split_owner_prefix(victim, owners)
                if parts is not None:
                    (killer, victim), split = parts, True
            fk, fv = fold(killer or ""), fold(victim)
            # 2, because gamertags can be two characters (Zi, clip 312).
            if len(fv) < 2:
                continue
            # `tr[0] < r.t`: a track already matched by a row in this frame is another
            # line (feed_rows yields one entry per row), so two simultaneous kills with
            # similar victims (ClanMate01/ClanMate02) stay two.
            track = _match_track(tracks, r.t, ln.y, fk, fv)
            if track is not None:
                track[0], track[3] = r.t, ln.y  # alive while it's on screen
                # Keep the fullest read of each name, because a track first seen as a
                # fragment (`soast55`) would match nothing of its own later reads.
                if len(fk) > len(track[1]):
                    track[1] = fk
                if len(fv) > len(track[2]):
                    track[2] = fv
                continue
            # A comms line ("OneTeaSpoon Pinged danger") is tracked but never an event,
            # because its ping marker can pass the icon test, and its garbled re-reads
            # (`ger`, `Lancele`) must land on its track, not start kill tracks (312).
            if is_comms(victim, game):
                tracks.append([r.t, fk, fv, ln.y, True])
                continue
            # A fading line reads below the confidence bar. A split line has no icon
            # read (no killer box to measure from); the owner's name stands in for it.
            if (ln.icon is None and not split) or ln.conf < NEW_TRACK_CONF:
                continue
            tracks.append([r.t, fk, fv, ln.y, False])
            as_killer = next((o for o in owners if killer and name_match(killer, o)), None)
            as_victim = next((o for o in owners if name_match(victim, o)), None)
            ev: Event = {
                "t": r.t, "kind": "kill", "reader": "ocr",
                "killer": killer.strip() if killer else None,
                "victim": victim.strip(),
                "owner_killer": as_killer is not None,
                "owner_victim": as_victim is not None,
                "icon_class": None,
                # On screen at the first frame = a kill from before the clip started.
                "pre_existing": r.t <= interval + 1e-6,
                "conf": ln.conf, "y": ln.y,
            }
            if as_killer or as_victim:
                # The gamertag it matched, because the OCR'd name is often garbled.
                ev["owner_tag"] = as_killer or as_victim
            events.append(ev)

    banner_texts = [{b for tok in r.banners if (b := norm_banner(tok, game))} for r in reads]
    for text in sorted(set().union(*banner_texts)):
        flags = {id(r): text in found for r, found in zip(reads, banner_texts, strict=True)}
        for a, b in _spans(reads, lambda r, flags=flags: flags[id(r)]):
            events.append({"t": a, "t_end": b, "kind": "banner", "reader": "ocr", "text": text})

    last_seen: dict[str, float] = {}
    for r in reads:
        for tok in r.labels:
            hit = norm_label(tok, game)
            if hit is None:
                continue
            text, kind = hit
            seen = last_seen.get(text)
            last_seen[text] = r.t
            if seen is not None and r.t - seen <= LABEL_DEDUPE_S:
                continue
            events.append({"t": r.t, "kind": kind, "reader": "ocr", "text": text})

    events.sort(key=lambda e: e["t"])
    return events


# --- the VLM icon class --------------------------------------------------------


def _icon_messages(png: bytes) -> list[dict]:
    b64 = base64.b64encode(png).decode("ascii")
    return [{
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            {"type": "text", "text": _ICON_PROMPT},
        ],
    }]


@dataclass
class RowCrop:
    """One owner kill-feed row cut from the decoded frame it was read in: the feed's
    full width, +-11 px around the row's centre `y` (the spike's crop). Cut during the
    read, because re-seeking the rendition by a read's `t` lands on another frame (the
    fps filter's frame for `t` is a later source frame, see `readers.iter_frames`) and
    the rows there belong to other lines."""

    t: float
    y: int
    victim: str  # folded
    img: Any  # BGR ndarray


def owner_row_crops(read: FrameRead, frame: Any, game: GameHud,
                    owners: Sequence[str]) -> list[RowCrop]:
    """Crops of `read`'s feed rows whose killer is the owner and that carry an icon."""
    if frame is None:
        return []
    x, _fy, w, _h = game.feed_box
    out = []
    for ln in read.feed:
        if ln.icon is None or not ln.killer or not any(name_match(ln.killer, o) for o in owners):
            continue
        # A source frame is W2xH2; the row is cut on the 720p grid its `y` was read on.
        frame = readers.frame_720(frame)
        row = frame[max(0, ln.y - 11) : ln.y + 11, x : x + w]
        if row.size:
            out.append(RowCrop(read.t, ln.y, fold(ln.victim), row.copy()))
    return out


def _pick_crop(ev: Event, crops: Sequence[RowCrop]) -> RowCrop | None:
    """The event's line in its next sighting within ICON_SETTLE_S (the feed has
    settled), else the row it was first read on."""
    fv = fold(str(ev.get("victim") or ""))
    first: RowCrop | None = None
    for c in sorted(crops, key=lambda c: c.t):
        if c.t == ev["t"] and c.y == ev.get("y"):
            first = c
        elif ev["t"] < c.t <= ev["t"] + ICON_SETTLE_S + 1e-6 and _similar(c.victim, fv):
            return c
    return first


def _row_png(row: Any) -> bytes | None:
    """A row crop upscaled 4x, as PNG."""
    import cv2

    row = cv2.resize(row, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    ok, buf = cv2.imencode(".png", row)
    return buf.tobytes() if ok else None


def classify_owner_icons(
    events: list[Event],
    crops: Sequence[RowCrop],
    settings: Settings,
    *,
    deadline: float,
    clock: Callable[[], float] = time.monotonic,
    job_key: str | None = None,
) -> dict[str, int]:
    """Fill `icon_class` on the owner's new kill lines, oldest first, one DGX router
    call each (class only: the VLM's headshot/arrow modifiers are hallucinated on 9 of
    11 lines). At most `hud_icon_calls` calls; each waits at most
    min(remaining budget, 60 s); none is issued once `deadline` has passed. A failed
    call leaves `icon_class` None. Returns {calls, classified}."""
    from ..detect import call_vlm  # lazy: detect imports this module for facts_block

    stats = {"calls": 0, "classified": 0}
    if not settings.dgx_configured:
        return stats
    wanted = [e for e in events if e["kind"] == "kill" and e.get("owner_killer")
              and not e.get("pre_existing")]
    for ev in wanted:
        if stats["calls"] >= settings.hud_icon_calls:
            break
        remaining = deadline - clock()
        if remaining <= 0:
            break
        crop = _pick_crop(ev, crops)
        png = _row_png(crop.img) if crop is not None else None
        if png is None:
            continue
        stats["calls"] += 1
        diag: dict = {}
        raw = call_vlm(_icon_messages(png), settings, diag, retry=False,
                       timeout_s=min(remaining, ICON_CALL_MAX_S), component="hud-icon",
                       session_key=job_key)
        icon = str((raw or {}).get("icon") or "").strip().lower()
        if raw is None:
            log.info("hud: icon call failed at %.2fs (%s)", ev["t"], diag.get("error"))
            continue
        ev["icon_class"] = icon if icon in ICON_CLASSES else "unknown"
        ev["icon_reader"] = "vlm"
        stats["classified"] += 1
    return stats


# --- the record ---------------------------------------------------------------------


# One OCR pool per worker count for the process, created on first use and kept, because
# each worker thread builds its own engine (readers.ocr_engine, ~1 s per model load) and
# a pool per clip would rebuild them for every clip and for a fallback re-read.
_pools: dict[int, ThreadPoolExecutor] = {}
_pools_lock = threading.Lock()


def _ocr_pool(workers: int) -> ThreadPoolExecutor:
    with _pools_lock:
        pool = _pools.get(workers)
        if pool is None:
            pool = _pools[workers] = ThreadPoolExecutor(workers, thread_name_prefix="hud-ocr")
        return pool


def _read_frames(
    inp: readers.HudInput, game: GameHud, owners: list[str], settings: Settings,
    deadline: float, *, frames: Callable[..., Iterator[tuple[float, Any]]],
    read: Callable[..., FrameRead], clock: Callable[[], float],
) -> tuple[list[FrameRead], list[RowCrop], str | None, dict | None]:
    """`build_timeline`'s decode-and-read loop over one input: the reads, the owner row
    crops, and the error that stopped it (None when the decode ran to its end).

    With more than one `hud_ocr_workers` the frames are read on the OCR pool, at most
    two per worker in flight, and taken back in decode order on this thread, so the
    reads and the owner row crops come out exactly as a serial read's. Every frame
    handed to the pool before the deadline (or before a decode error) is still read and
    kept, so a timeout keeps up to 2 x workers more frames than a serial read and ends
    a few seconds past the budget; after a failed read the queued ones are cancelled."""
    reads: list[FrameRead] = []
    crops: list[RowCrop] = []
    error: str | None = None
    error_detail: dict | None = None
    gen = None
    workers = settings.hud_ocr_workers
    pending: deque[tuple[Future[FrameRead], Any]] = deque()

    read_failed = False

    def keep(fr: FrameRead, img: Any) -> None:
        reads.append(fr)
        crops.extend(owner_row_crops(fr, img, game, owners))

    def take(fut: Future[FrameRead], img: Any) -> None:
        nonlocal read_failed
        try:
            keep(fut.result(), img)
        except BaseException:
            read_failed = True
            raise

    try:
        extra: dict[str, Any] = ({"retime_vf": inp.retime_vf, "source_vf": inp.source_vf}
                                 if inp.source_vf else {})
        if inp.qsv_format:
            extra["qsv_format"] = inp.qsv_format
        # The watchdog bounds a decode that blocks between frames (readers.iter_frames).
        gen = frames(inp.path, settings.hud_fps,
                     timeout_s=max(0.0, deadline - clock()), **extra)
        for t, img in gen:
            if clock() > deadline:
                error = "hud_timeout"
                break
            if workers <= 1:
                keep(read(t, img, game, ocr_threads=settings.hud_ocr_threads), img)
                continue
            pending.append((_ocr_pool(workers).submit(
                read, t, img, game, ocr_threads=settings.hud_ocr_threads), img))
            while len(pending) >= 2 * workers:
                take(*pending.popleft())
        while pending:
            take(*pending.popleft())
    except readers.HudDecodeTimeout:
        error = "hud_timeout"
    except ImportError as exc:
        error, error_detail = "hud_unavailable", describe(exc)
    except readers.HudDecodeError as exc:
        error, error_detail = "hud_decode_failed", describe(exc)
    except Exception as exc:
        log.warning("hud: reading %s failed", inp.path.name, exc_info=True)
        # A read failing in the post-deadline drain keeps the timeout as the cause.
        error, error_detail = error or "hud_exception", error_detail or describe(exc)
    finally:
        # Frames handed to the pool before the decode stopped (a timeout, a decode
        # error) were read before it, as a serial read would have; after a failed
        # read the rest are dropped.
        try:
            while pending and not read_failed:
                take(*pending.popleft())
        except Exception as exc:
            log.warning("hud: reading %s failed", inp.path.name, exc_info=True)
            if error is None:
                error, error_detail = "hud_exception", describe(exc)
        for fut, _ in pending:
            fut.cancel()
        close = getattr(gen, "close", None)
        if close is not None:
            try:
                close()
            except Exception:
                log.warning("hud: closing the frame reader failed", exc_info=True)
    return reads, crops, error, error_detail


def build_timeline(
    rendition: Path,
    game: GameHud,
    owner_gamertags: Iterable[str],
    settings: Settings,
    *,
    source: Path | None = None,
    frames: Callable[..., Iterator[tuple[float, Any]]] = readers.iter_frames,
    read: Callable[..., FrameRead] = readers.read_frame,
    clock: Callable[[], float] = time.monotonic,
    job_key: str | None = None,
) -> dict[str, Any]:
    """Read one clip into a `hud_events_json` record: its `source` capture when
    `readers.choose_input` accepts it, else the rendition (`input` says which). A source
    that passes the probe but fails to decode is read again from scratch on the
    rendition while budget remains (`input.fallback: "source_decode_failed"`); a source
    decoded on the iGPU is first read again on the CPU (`input.decode_fallback`), and
    `input.decode` says which decoder produced the frames. Never
    raises: a failure sets `error` (+ `error_detail`) and keeps whatever was read before
    it; running past `hud_timeout_s` sets `error: "hud_timeout"` and keeps the partial
    events."""
    start = clock()
    deadline = start + settings.hud_timeout_s
    fps = settings.hud_fps
    owners = list(owner_gamertags)
    inp = readers.HudInput(rendition, {"read": "rendition", "fallback": "no_source"})
    if source is not None:
        try:
            inp = readers.choose_input(source, rendition)
        except Exception as exc:
            log.warning("hud: probing %s failed", source.name, exc_info=True)
            inp = readers.HudInput(rendition, {"read": "rendition",
                                               "fallback": "source_unreadable",
                                               "source_error": describe(exc)})
    if inp.record["read"] == "source" and not inp.qsv_format:
        inp = replace(inp, record={**inp.record, "decode_skip": "format"})
    elif inp.qsv_format and not settings.hud_hw_decode:
        inp = replace(inp, qsv_format=None, record={**inp.record, "decode_skip": "off"})
    elif inp.qsv_format and not readers.qsv_decode_available():
        qsv_err = readers.qsv_probe_error()
        inp = replace(
            inp,
            qsv_format=None,
            record={
                **inp.record,
                "decode_skip": "no_device",
                **({"qsv_probe_error": qsv_err} if qsv_err is not None else {}),
            },
        )
    reads, crops, error, error_detail = _read_frames(
        inp, game, owners, settings, deadline, frames=frames, read=read, clock=clock)
    # A QSV decode can crash when Plex or Frigate contend for the iGPU, so a failed one
    # reads the source again on the CPU before falling back to the rendition. Only a
    # decode failure: a reader exception isn't the decoder's, and would fail again.
    if inp.qsv_format and error == "hud_decode_failed" and clock() < deadline:
        log.warning("hud: QSV decode of %s failed (%s), decoding it on the CPU",
                    inp.path.name, error)
        inp = replace(inp, qsv_format=None, record={
            **inp.record, "decode_fallback": "qsv_failed",
            "decode_fallback_at_s": round(clock() - start, 1), "qsv_error": error_detail})
        reads, crops, error, error_detail = _read_frames(
            inp, game, owners, settings, deadline, frames=frames, read=read, clock=clock)
    source_failed = (inp.record["read"] == "source"
                     and error in ("hud_decode_failed", "hud_exception"))
    if source_failed and clock() < deadline:
        log.warning("hud: decoding source %s failed (%s), reading the rendition",
                    inp.path.name, error)
        tried = {k: inp.record[k] for k in ("decode_fallback", "decode_fallback_at_s",
                                             "qsv_error") if k in inp.record}
        inp = readers.HudInput(rendition, {"read": "rendition",
                                           "fallback": "source_decode_failed",
                                           "source_error": error_detail, **tried})
        reads, crops, error, error_detail = _read_frames(
            inp, game, owners, settings, deadline, frames=frames, read=read, clock=clock)

    events: list[Event] = []
    icon_stats = {"calls": 0, "classified": 0}
    try:
        events = derive_events(reads, game, owners, fps=fps)
        if clock() > deadline:
            error = error or "hud_timeout"
        else:
            icon_stats = classify_owner_icons(events, crops, settings,
                                              deadline=deadline, clock=clock, job_key=job_key)
            # An icon call can run past the budget (each waits up to ICON_CALL_MAX_S).
            if clock() > deadline:
                error = error or "hud_timeout"
    except Exception as exc:
        log.warning("hud: deriving events for %s failed", rendition.name, exc_info=True)
        error = error or "hud_exception"
        error_detail = error_detail or describe(exc)

    template_hits = {
        spec.name: sum(1 for r in reads if r.ncc.get(spec.name, 0.0) >= game.ncc_on)
        for spec in game.templates
    }
    record: dict[str, Any] = {
        "version": RECORD_VERSION,
        "game": game.slug,
        "hud_version": game.version,
        "fps": fps,
        "input": {**inp.record, "decode": "qsv" if inp.qsv_format else "cpu",
                  **({"spin": readers.ocr_spin()} if readers.ocr_spin() else {})},
        "reader_s": round(clock() - start, 1),
        "stats": {
            "frames": len(reads),
            "feed_lines": sum(len(r.feed) for r in reads),
            "labels": sum(len(r.labels) for r in reads),
            "cards": sum(1 for r in reads if r.card is not None),
            "banners": sum(len(r.banners) for r in reads),
            # Frames whose banner row passed readers.BANNER_MIN_STROKE_PX and was OCR'd.
            "banner_ocr_frames": sum(1 for r in reads if "banner" in r.ocr_region_s),
            "templates": template_hits,
            "ocr_s": round(sum(r.ocr_s for r in reads), 1),
            "ocr_region_s": {
                region: round(sum(r.ocr_region_s.get(region, 0.0) for r in reads), 1)
                for region in dict.fromkeys(k for r in reads for k in r.ocr_region_s)
            },
            "icon_calls": icon_stats["calls"],
            "icons_classified": icon_stats["classified"],
        },
        "events": events,
    }
    if error is not None:
        record["error"] = error
    if error_detail is not None:
        record["error_detail"] = error_detail
    return record


def owner_gamertags(session: Session, clip: Clip) -> list[str]:
    """`users.gamertag` plus every `gamertags` row of the clip's owner, the same rows
    `detect.build_roster_context` lists, because an owner plays under several names."""
    owner = session.get(User, clip.owner_user_id)
    tags = [owner.gamertag] if owner and owner.gamertag else []
    rows = session.exec(select(Gamertag).where(Gamertag.user_id == clip.owner_user_id)).all()
    tags.extend(g.tag for g in rows if g.tag)
    return list(dict.fromkeys(tags))


def read_clip_hud(
    clip_id: int, settings: Settings | None = None, *, only_if_missing: bool = False
) -> dict | None:
    """The HUD stage: read the clip's source capture (or its rendition, see
    `build_timeline`) and store `hud_events_json`. Never raises. Inert (returns None,
    writes nothing) unless `hud_enabled` and the clip's game has a registry entry;
    `only_if_missing` also skips a clip that already has a record. A failure is a
    WARNING plus a record carrying `error`/`error_detail`, and detection proceeds
    without facts."""
    settings = settings or get_settings()
    if not settings.hud_enabled:
        return None
    try:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                return None
            if only_if_missing and clip.hud_events_json is not None:
                return None
            game_row = session.get(Game, clip.game_id) if clip.game_id else None
            game = hud_for_game(game_row.name if game_row else None)
            if game is None:
                return None
            # Source time: the untouched rendition, never an edited copy (auto-editor).
            rendition = analysis_rendition_path(clip, settings)
            # Read only (D17): it sits in the owner's Resilio tree.
            source = Path(clip.original_path) if clip.original_path else None
            tags = owner_gamertags(session, clip)
        if rendition is None or not rendition.is_file():
            record: dict[str, Any] = {"version": RECORD_VERSION, "game": game.slug,
                                      "events": [], "error": "no_rendition"}
        else:
            record = build_timeline(rendition, game, tags, settings, source=source,
                                    job_key=session_key("clip", clip_id))
    except Exception as exc:
        log.warning("hud: clip %s stage failed before reading", clip_id, exc_info=True)
        record = {"version": RECORD_VERSION, "events": [], "error": "hud_exception",
                  "error_detail": describe(exc)}

    if record.get("error"):
        # Budget and elapsed time on every error, because a `hud_timeout` from any trip
        # path (decode watchdog, frame loop, icon calls) is only diagnosable beside them.
        log.warning("hud: clip %s %s (%s) after %.1fs of a %.0fs budget; %d events kept, "
                    "stats %s", clip_id, record["error"], summarize(record.get("error_detail")),
                    record.get("reader_s") or 0.0, settings.hud_timeout_s,
                    len(record.get("events") or []), record.get("stats"))
    elif not record.get("events"):
        # One empty clip is expected (a non-English client); a run of them on a
        # registry game is a HUD update moving a region.
        log.warning("hud: clip %s read no HUD events; stats %s", clip_id, record.get("stats"))
    else:
        log.info("hud: clip %s %d events in %.1fs", clip_id, len(record["events"]),
                 record.get("reader_s") or 0.0)
    try:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                return None
            clip.hud_events_json = record
            session.add(clip)
            session.commit()
    except Exception:
        log.warning("hud: clip %s record could not be stored", clip_id, exc_info=True)
        return None
    return record


# --- the facts block ---------------------------------------------------------------


def _ts(t: float) -> str:
    return f"{t:.2f}".rstrip("0").rstrip(".") + "s"


def _span(e: Event) -> str:
    end = e.get("t_end")
    return f"{_ts(e['t'])}–{_ts(end)}" if end is not None and end != e["t"] else _ts(e["t"])


def _icon_summary(kills: list[Event]) -> str:
    counts = Counter(k["icon_class"] for k in kills if k.get("icon_class"))
    if not counts:
        return ""
    parts = ", ".join(f"{n} {cls}" for cls, n in counts.most_common())
    return f"; weapon icons (model-read): {parts}"


def facts_block(record: dict | None) -> str | None:
    """The record as a short timestamped text block for detection's prompt, or None
    when there is nothing to state. Lists only what the reader found, the owner's kill
    lines grouped into bursts, and ends with the absence line."""
    if not record:
        return None
    events = record.get("events") or []
    if not events:
        return None
    lines: list[str] = []
    banners: list[str] = []
    other_kills = 0
    i = 0
    ordered = sorted(events, key=lambda e: e["t"])
    while i < len(ordered):
        e = ordered[i]
        kind = e.get("kind")
        if kind == "kill" and e.get("pre_existing"):
            killer = e.get("owner_tag") if e.get("owner_killer") else e.get("killer")
            victim = e.get("owner_tag") if e.get("owner_victim") else e.get("victim")
            lines.append(f"- {_ts(e['t'])}: already on screen at the clip's start (a kill from "
                         f"before the clip): {killer or '?'} killed {victim}")
        elif kind == "kill" and e.get("owner_killer"):
            burst = [e]
            # Other events inside the window (the labels the same kills earn land between
            # a burst's lines) don't end it; the burst's lines leave `ordered`.
            j = i + 1
            while j < len(ordered) and ordered[j]["t"] - e["t"] <= BURST_S:
                nxt = ordered[j]
                if (nxt.get("kind") == "kill" and nxt.get("owner_killer")
                        and not nxt.get("pre_existing")):
                    burst.append(ordered.pop(j))
                else:
                    j += 1
            victims = ", ".join(str(k.get("victim")) for k in burst)
            count = f"{len(burst)}: " if len(burst) > 1 else ""
            lines.append(f"- {_ts(e['t'])}: kill feed, the owner ({e.get('owner_tag')}) killed "
                         f"{count}{victims}{_icon_summary(burst)}")
        elif kind == "kill" and e.get("owner_victim"):
            lines.append(f"- {_ts(e['t'])}: kill feed, {e.get('killer') or 'the environment'} "
                         f"killed the owner ({e.get('owner_tag')})")
        elif kind == "kill":
            other_kills += 1
        elif kind == "down":
            card = ", ".join(str(e[k]) for k in ("weapon", "weapon_class") if e.get(k))
            killer = e.get("killer")
            detail = ""
            if killer:
                detail = f" (killer card at {_ts(e['card_t'])}: {killer}"
                detail += f", {card})" if card else ")"
            lines.append(f"- {_span(e)}: the owner is down{detail}")
        elif kind == "deploy":
            lines.append(f"- {_span(e)}: deploy screen (the owner is between lives)")
        elif kind == "black":
            lines.append(f"- {_span(e)}: black screen")
        elif kind in ("label", "ribbon"):
            lines.append(f"- {_ts(e['t'])}: {kind} {e.get('text')}")
        elif kind == "banner":
            banners.append(f"{_span(e)} {e.get('text')}")
        i += 1
    if banners:
        # One line, worded as stakes, because a banner offered as a story boundary made
        # story cuts worse (7bc1166): it says what is at stake, not where a moment starts.
        lines.append(f"- on-screen banners (the stakes, not where a moment starts): "
                     f"{'; '.join(banners)}")
    if other_kills:
        lines.append(f"- {other_kills} other kill-feed line(s) not involving the owner (omitted)")
    if not lines:
        return None
    if record.get("error") == "hud_timeout":
        lines.append("- (the reader ran out of time; events after the last one listed were not read)")
    return "\n".join([FACTS_HEADER, *lines, FACTS_ABSENCE])
