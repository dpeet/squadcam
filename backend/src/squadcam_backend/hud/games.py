"""Per-game HUD registry: where each game draws its HUD and how to read it.

A game is keyed by the same slug rule as `detect._game_prompt_path` ("Battlefield 6"
-> `battlefield-6`), so adding a game is one `GameHud` entry here plus its template
PNGs under `hud/templates/<dir>/`. A game with no entry produces no HUD log, no facts
and no edit. The reader core (`readers.py`) and the timeline (`timeline.py`) consume
event kinds (`down`, `deploy`, `black`, `kill`, `label`, `ribbon`, `banner`), never game
names.

The readers are English-HUD only: the templates are English words and the label and
ribbon vocabularies are English, so a client set to another language yields an empty
log, which is expected rather than a fault.

Boxes are (x, y, w, h) at 1280x720, the rendition size every clip is scaled to; the
BF6 numbers come from the HUD timeline spike's crop map
(`bench-results/hud-timeline-spike-2026-10-13/README.md`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

Box = tuple[int, int, int, int]

TEMPLATES_ROOT = Path(__file__).resolve().parent / "templates"


@dataclass(frozen=True)
class TemplateSpec:
    """One text template matched by NCC inside `search` on the grayscale frame.

    `state` is the event kind a match marks (`down` or `deploy`).
    """

    name: str
    file: str
    search: Box
    state: str


@dataclass(frozen=True)
class GameHud:
    slug: str
    # Bumped whenever a box, template or vocabulary changes, so a stored record says
    # which map read it (a game update that moves the HUD gets a new version).
    version: int
    template_dir: Path
    # OCR regions: the kill feed, the ribbon/skull/label rows, the killer card.
    feed_box: Box
    label_box: Box
    card_box: Box
    templates: tuple[TemplateSpec, ...]
    # The template whose match gates the (slow) killer-card OCR.
    card_gate: str
    # Killer-card fields by the vertical band (min, max) their OCR box centre falls
    # in, left of `card_max_x` (the killer's rank number sits right of the name).
    card_fields: tuple[tuple[str, tuple[int, int]], ...] = ()
    card_max_x: int = 1200
    # Whole-frame mean luma below this is a black/fade frame.
    black_luma: float = 4.0
    ncc_on: float = 0.6
    # A kill-feed row is right-aligned; a row whose rightmost text ends left of this x
    # is a scoreboard or objective line, not a feed line.
    feed_right_edge: int = 1215
    # Kill-card labels and ribbons worth surfacing; other upper-case tokens stay out.
    label_vocab: tuple[str, ...] = ()
    ribbon_vocab: tuple[str, ...] = ()
    # Vocabulary entries whose trailing number is a count ("MARAUDER 6"), not a
    # multiplier ("KILL x2").
    counted: frozenset[str] = field(default_factory=frozenset)
    # The centre banner row, which states a moment's stakes in words. None = no banner
    # reader. The row also carries world prompts (PING, CAPTURE), so only the
    # vocabulary below becomes a `banner` event, never "any text".
    banner_box: Box | None = None
    # Whole banners, matched against the whole OCR string.
    banner_vocab: tuple[str, ...] = ()
    # Banners that end in one of these after a variable part kept verbatim
    # ("<name> DOWNED", "60 SECONDS LEFT").
    banner_suffixes: tuple[str, ...] = ()
    # Variable parts that never make a banner ("I SEE YOU DOWNED" is not a squadmate),
    # matched as a suffix of the variable part with spaces dropped and 0 read as O.
    banner_not_prefixes: tuple[str, ...] = ()
    # Words that never name a squadmate before DOWNED/DEAD: a variable part made only of
    # these (ENEMY DOWNED, TARGET DEAD) is a world marker or kill-feed text, not a banner.
    banner_generic_heads: frozenset[str] = field(default_factory=frozenset)
    # Words of a kill-feed comms line's right-hand text ("OneTeaSpoon [pin] Pinged
    # danger"), matched fuzzily per word, because a ping marker passes the icon test
    # and the line would read as a kill (clip 312).
    feed_comms_words: tuple[str, ...] = ()


def game_slug(game_name: str | None) -> str | None:
    """A game's slug, lowercase alphanumerics joined by hyphens ("Battlefield 6" ->
    battlefield-6): the registry key here and `prompts/<slug>.md` in
    `detect._game_prompt_path`."""
    if not game_name:
        return None
    slug = "-".join(
        part for part in "".join(
            ch.lower() if ch.isalnum() else "-" for ch in game_name
        ).split("-") if part
    )
    return slug or None


_BF6 = GameHud(
    slug="battlefield-6",
    version=4,
    template_dir=TEMPLATES_ROOT / "bf6",
    # Tall because mode scoreboards (Gauntlet, clip 304) push the feed down to y~200-290.
    feed_box=(940, 18, 330, 280),
    # Ribbon row (y~418-442), skull row (~450-480) and label row (~485-522) in one
    # crop, because Segra's narrower label box cuts 308's row.
    label_box=(192, 410, 384, 135),
    card_box=(1011, 439, 256, 263),
    templates=(
        # PLAYER CARD shows from the instant of the down; DAMAGE LOG replaces it when
        # the killer card opens. Both mark the down span.
        TemplateSpec("player_card", "player_card.png", (1060, 655, 210, 55), "down"),
        TemplateSpec("damage_log", "damage_log.png", (1060, 655, 210, 55), "down"),
        # The DEPLOY button is a countdown for the first ~3 s, so CUSTOMIZE (bottom
        # left) is the one that marks the whole deploy screen.
        TemplateSpec("deploy", "deploy.png", (1005, 640, 230, 75), "deploy"),
        TemplateSpec("customize", "customize.png", (20, 645, 200, 60), "deploy"),
    ),
    card_gate="damage_log",
    # Measured on 294, 296 and 307's cards: name y~492-501, title ~510-517, weapon
    # ~627-635, weapon class ~642-650 (box tops and centres at 720p).
    card_fields=(
        ("killer", (488, 508)), ("title", (508, 526)),
        ("weapon", (620, 641)), ("weapon_class", (641, 662)),
    ),
    # 4, not 10: true blacks measure 0-3 and a dark vehicle-optics frame in 303 measured 7.4.
    black_luma=4.0,
    # The label row (y~470-522) and the ribbon row (y~433): every word string the
    # full-history inventory read in the label box in 2+ clips (catalog.md, "Label-box
    # vocabulary"), each filed by the row its median y sits in, plus SQUAD PILOT ASSIST
    # (read twice), which would otherwise land on SQUAD SPOT ASSIST. Multi-word entries
    # matter because `norm_label` files a string under the entry it starts with or is
    # closest to, so without them KILL CONFIRMED read as KILL and SQUAD REVIVE as SQUAD.
    label_vocab=(
        "KILL", "HEADSHOT", "VEHICLE DESTROYED", "ROADKILL", "REVIVE", "SQUAD WIPE",
        "AVENGER", "SAVIOR", "LONG SHOT", "MULTI KILL", "ASSIST", "DESTROYED", "SQUAD",
        "KILL CONFIRMED", "ASSIST CONFIRMED", "CRITICAL ASSIST", "SPOT ASSIST",
        "SQUAD REVIVE", "SQUAD DAMAGE ASSIST", "SQUAD SPOT ASSIST", "SQUAD DRIVER ASSIST",
        "SQUAD PILOT ASSIST", "SQUAD VEHICLE SPAWN", "SQUAD LEADER", "ENEMY SPOT",
        "ENEMY SUPPRESSION", "VEHICLE DAMAGE", "EQUIPMENT DESTROYED", "FORCED CRASH",
        "DEFENSIVE", "OFFENSIVE", "DEFENDING", "CAPTURING", "NEUTRALIZING", "NEUTRALIZED", "SURVIVAL", "SPAWNED ON",
        "SUPPLY", "CHEST LOOTED", "CALLED IN",
        # Read in the raw inventory boxes but not in 2+ clips' label rows (DAMAGE ASSIST
        # 27 clips, GADGET SPAWN 5, SQUAD PASSENGER ASSIST 2, SQUAD SUPPLY and SQUAD
        # SAVIOR 1), because each otherwise files under a shorter entry or drops.
        "SQUAD SAVIOR", "SQUAD SUPPLY", "SQUAD PASSENGER ASSIST", "DAMAGE ASSIST",
        "GADGET SPAWN",
    ),
    ribbon_vocab=(
        "DOUBLE KILL", "TRIPLE KILL", "QUAD KILL", "MARAUDER", "FLYING ACE", "TRAPPER",
        "TOP BRASS", "HEADHUNTER", "TROOPER",
        "SPEARHEAD", "ERASER", "EXECUTIONER", "PAYBACK", "BALLISTIC", "RECON EXPERT",
        "ASSAULT EXPERT", "ENGINEER EXPERT", "SUPPORT EXPERT", "TANK BUSTER", "ROADMASTER",
        "FIRE SUPPORT", "SURVIVALIST", "SENTINEL", "BLINDSIDE", "CODEBREAKER", "SABOTEUR",
        "MOTORHEAD", "WAYFINDER", "SCAVENGER", "INTERCEPTOR",
    ),
    counted=frozenset({"MARAUDER", "HEADHUNTER"}),
    # The inventory's banner row is (520, 197, 260, 30), the median of its OCR boxes;
    # the read box is wider and taller because the stakes strings overrun it:
    # DEFEAT IS IMMINENT starts at x 495 and RETURN TO COMBAT AREA sits at y 181-198
    # (raw boxes, bench-results/hud-inventory-2026-10-14).
    banner_box=(470, 176, 340, 54),
    # The stakes strings (catalog.md, row 1), not every banner: MISSION IS HALF OVER or
    # AIRDROPPING REWARDS state no stakes.
    banner_vocab=(
        "SQUAD WIPE", "LAST SQUAD MEMBER ALIVE", "DEFEAT IS IMMINENT", "VICTORY IS IMMINENT",
        "RETURN TO COMBAT AREA",
    ),
    banner_suffixes=("DOWNED", "DEAD", "SECONDS LEFT"),
    # Compared with spaces dropped and 0 read as O, so this one entry also covers
    # I SEE YOU, ISEEYOU and I SEE Y0U.
    banner_not_prefixes=("SEE YOU",),
    banner_generic_heads=frozenset({"ENEMY", "TARGET", "HOSTILE", "PILOT", "CONFIRMED"}),
    feed_comms_words=("pinged", "canceled", "ping", "requested"),
)

_REGISTRY: dict[str, GameHud] = {_BF6.slug: _BF6}


def hud_for_game(game_name: str | None) -> GameHud | None:
    """The registry entry for a game name, or None when the game has none."""
    slug = game_slug(game_name)
    return _REGISTRY.get(slug) if slug else None
