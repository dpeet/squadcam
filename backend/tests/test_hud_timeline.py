"""HUD timeline (hud-event-timeline Phase 2): event derivation, the VLM icon class, the
stored record, the stage, and the facts block.

`derive_events` is fed per-frame reads, because the spike's `logs/*_4fps_events.jsonl`
hold derived events, not reads. The 307 and 309 fixtures in `fixtures/hud/` are the
spike's raw 4 fps reads (`bench-results/hud-timeline-spike-2026-10-13/logs/frames/`),
with luma, every template NCC and the killer card re-read by the ported readers (the
spike's 307 run had no CUSTOMIZE column and stored the card as unpositioned text);
every second frame is the 2 fps case. `309_2fps_reads.jsonl` is a live 2 fps read of
the current 309 rendition by the ported readers (it holds the 18.5 s re-read that
opened a phantom owner kill), and `294_2fps_banner_reads.jsonl` a live 2 fps read of
294's 36.0-43.5 s with the centre banner row. Synthetic reads cover the rule cases. No model, ffmpeg or
network: `call_vlm` is faked and row crops are blank arrays.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from conftest import not_none
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from squadcam_backend import detect
from squadcam_backend.config import Settings
from squadcam_backend.hud import games, readers, timeline
from squadcam_backend.hud.readers import FeedLine, FrameRead
from squadcam_backend.models import Clip, ClipStatus, Game, Gamertag, User

FIXTURES = Path(__file__).parent / "fixtures" / "hud"
BF6 = games.hud_for_game("Battlefield 6")
assert BF6 is not None
HUD_ON = Settings(hud_enabled=True, detect_enabled=True, dgx_base_url="http://dgx.test")


def _reads(clip: int, step: int = 1, name: str = "4fps") -> list[FrameRead]:
    with open(FIXTURES / f"{clip}_{name}_reads.jsonl") as fh:
        rows = [FrameRead.from_dict(json.loads(line)) for line in fh]
    return rows[::step]


def _events(clip: int, owners: list[str], step: int = 1) -> list[dict]:
    assert BF6 is not None
    return timeline.derive_events(_reads(clip, step), BF6, owners, fps=4.0 / step)


def _kind(events, kind):
    return [e for e in events if e["kind"] == kind]


def _owner_kills(events):
    return [e for e in events if e["kind"] == "kill" and e["owner_killer"]]


# --- 307: Sam's death, killer card, black and deploy -----------------------


def test_307_reads_the_down_the_killer_card_black_and_deploy():
    ev = _events(307, ["redfox13"])
    (down,) = _kind(ev, "down")
    assert (down["t"], down["t_end"]) == (3.75, 7.75)
    assert down["card_t"] == 5.25
    assert (down["killer"], down["weapon"], down["weapon_class"]) == (
        "SHADOWRANGER807", "USG-90", "SUBMACHINE GUN",
    )
    assert [(e["t"], e["t_end"]) for e in _kind(ev, "black")] == [(9.5, 10.5), (16.0, 16.25)]
    assert [(e["t"], e["t_end"]) for e in _kind(ev, "deploy")] == [(10.75, 15.75)]
    death = [e for e in ev if e["kind"] == "kill" and e["owner_victim"]]
    assert [(e["t"], e["owner_tag"]) for e in death] == [(3.75, "redfox13")]


def test_307_at_2_fps_stays_within_the_editor_margin():
    ev = _events(307, ["redfox13"], step=2)
    (down,) = _kind(ev, "down")
    assert abs(down["t"] - 3.7) <= 0.5
    assert down["killer"] == "SHADOWRANGER807"
    (deploy,) = _kind(ev, "deploy")
    assert abs(deploy["t"] - 10.8) <= 0.5 and abs(deploy["t_end"] - 15.9) <= 0.5


def test_lines_on_screen_at_the_first_frame_are_pre_existing():
    ev = _events(307, ["redfox13"])
    first = [e for e in _kind(ev, "kill") if e["t"] == 0.0]
    assert first and all(e["pre_existing"] for e in first)
    # The owner's own pre-clip kill (OCR'd `redfoxl3`) is matched but tagged as before the clip.
    assert any(e["owner_killer"] and e["owner_tag"] == "redfox13" for e in first)
    assert not any(e["pre_existing"] for e in _kind(ev, "kill") if e["t"] > 0.25)


# --- 309: Devon's six-kill burst ---------------------------------------------------


def test_309_reads_six_owner_lines_and_the_labels():
    ev = _events(309, ["WolfRunner"])
    kills = _owner_kills(ev)
    assert len(kills) == 6
    assert all(16.5 <= e["t"] <= 16.75 for e in kills)
    assert {e["owner_tag"] for e in kills} == {"WolfRunner"}
    assert "Wildwoods04" in {e["victim"] for e in kills}
    assert {"t": 17.0, "kind": "label", "reader": "ocr", "text": "HEADSHOT x2"} in ev
    assert {"t": 18.0, "kind": "ribbon", "reader": "ocr", "text": "MARAUDER 6"} in ev


def test_309_fade_out_frames_produce_no_phantom_owner_kills():
    # Without the icon + confidence rule the spike read eight phantom owner kills
    # from 309's fade-out frames; the burst is the only owner event in the clip.
    for step in (1, 2):
        kills = _owner_kills(_events(309, ["WolfRunner"], step=step))
        assert len(kills) == 6, step
        assert all(16.5 <= e["t"] <= 17.5 for e in kills), step


def test_309_live_2_fps_reread_of_a_live_line_opens_no_track():
    # 18.5 s re-reads neighXTOE as `haigbXT08` (conf 0.83, icon found) on its own row;
    # the name alone is too far from the live track to match it.
    assert BF6 is not None
    reads = _reads(309, name="2fps")
    assert any(ln.victim == "haigbXT08" for r in reads if r.t == 18.5 for ln in r.feed)
    kills = _owner_kills(timeline.derive_events(reads, BF6, ["WolfRunner"], fps=2.0))
    assert [e["t"] for e in kills] == [16.5] * 5


def test_a_garbled_reread_on_the_tracks_row_is_the_same_line():
    ev = _derive([
        _frame(18.0, [_line("WolfRunner", "neighXTOE", y=79)]),
        _frame(18.5, [_line("WolfRlnner", "haigbXT08", conf=0.83, y=78)]),
    ])
    assert [e["victim"] for e in _kind(ev, "kill")] == ["neighXTOE"]


def test_a_new_victim_of_the_same_killer_still_counts():
    # spatial_tub57/greatgait8 are two real kills whose folded names reach ratio 0.55:
    # on another row, or on the row of a line already read in this frame, both count.
    ev = _derive([
        _frame(16.5, [_line("WolfRunner", "spatial_tub57", y=39)]),
        _frame(17.0, [_line("WolfRunner", "spatial_tub57", y=39),
                      _line("WolfRunner", "greatgait8", y=59)]),
        _frame(17.5, [_line("WolfRunner", "spatial_tub57", y=19),
                      _line("WolfRunner", "greatgait8", y=39)]),
    ])
    assert [e["victim"] for e in _kind(ev, "kill")] == ["spatial_tub57", "greatgait8"]


def test_two_simultaneous_lines_with_similar_victims_are_two_kills():
    # ClanMate01/ClanMate02 fold within one edit; a track already matched by a row in
    # this frame must not absorb the other row.
    ev = _derive([
        _frame(1.0, [_line("WolfRunner", "ClanMate01", y=40),
                     _line("WolfRunner", "ClanMate02", y=60)]),
        _frame(1.5, [_line("WolfRunner", "ClanMate01", y=40),
                     _line("WolfRunner", "ClanMate02", y=60)]),
    ])
    assert [e["victim"] for e in _kind(ev, "kill")] == ["ClanMate01", "ClanMate02"]


def test_309_at_2_fps_keeps_at_least_five_lines_at_the_burst():
    kills = _owner_kills(_events(309, ["WolfRunner"], step=2))
    assert min(e["t"] for e in kills) == 16.5
    assert sum(1 for e in kills if abs(e["t"] - 16.5) <= 1.0) >= 5


@pytest.mark.parametrize("step", [1, 2])
def test_309_feed_scrolls_up_and_each_entering_line_is_one_new_kill(step):
    # BF6 adds a line at the bottom (y~119) and scrolls the older rows up ~20 px. Over
    # 9.25-11.0 s two lines enter: Pandora47Alpha -> Fergie912815 at 9.5 s and
    # DIRTBABY_2 -> Nofudge812 at 11.0 s. The matcher walks rows top to bottom, so it
    # meets the older lines first and the entering line never takes an older line's
    # track; the older rows (Fergie912815 killed LiMarksmanl, the new line's victim is
    # Fergie912815) re-read their own tracks at their new y and open no event.
    assert BF6 is not None
    reads = [r for r in _reads(309) if r.t <= 11.0][::step]
    by_t = {r.t: r for r in reads}
    if step == 1:
        old = next(ln.y for ln in by_t[9.0].feed if ln.victim == "LIMarksmanl")
        new = next(ln.y for ln in by_t[9.75].feed if ln.victim == "LIMarksmanl")
        assert old - new >= 15  # the row scrolled up, it did not stay put
    ev = timeline.derive_events(reads, BF6, ["WolfRunner"], fps=4.0 / step)
    entered = [(e["t"], e["killer"], e["victim"], e["y"]) for e in _kind(ev, "kill")
               if 9.25 <= e["t"] <= 11.0]
    assert entered == [(9.5, "Pandora47Alpha#", "Forgie912815", 121),
                       (11.0, "DIRTBABY_2", "Nofudge812", 118)]
    assert not any(e["owner_killer"] or e["owner_victim"] or e["pre_existing"]
                   for e in _kind(ev, "kill") if 9.25 <= e["t"] <= 11.0)


# --- 294: the centre banner row -------------------------------------------------------


def test_294_reads_the_last_squad_member_alive_banner_as_stakes():
    # A live 2 fps read of 294's rendition (36.0-43.5 s) by the ported readers; the
    # inventory saw the banner over 39.5-41.5 s at 1 fps bin centres.
    assert BF6 is not None
    reads = _reads(294, name="2fps_banner")
    ev = timeline.derive_events(reads, BF6, ["redfox13"], fps=2.0)
    (banner,) = _kind(ev, "banner")
    assert (banner["t"], banner["t_end"], banner["text"]) == (39.0, 41.0, "LAST SQUAD MEMBER ALIVE")
    text = not_none(timeline.facts_block({"events": ev}))
    assert ("- on-screen banners (the stakes, not where a moment starts): "
            "39s–41s LAST SQUAD MEMBER ALIVE") in text.splitlines()


def test_build_timeline_records_ocr_time_per_region(monkeypatch, tmp_path):
    assert BF6 is not None
    _fake_vlm(monkeypatch, {"icon": "gun"})
    reads = _reads(294, name="2fps_banner")
    frames, read = _replay(reads)
    record = timeline.build_timeline(tmp_path / "294.mp4", BF6, ["redfox13"], HUD_ON,
                                     frames=frames, read=read)
    stats = record["stats"]
    assert set(stats["ocr_region_s"]) == {"feed", "label", "banner"}
    assert stats["ocr_region_s"]["banner"] == round(
        sum(r.ocr_region_s["banner"] for r in reads), 1) > 0
    assert stats["banners"] == sum(len(r.banners) for r in reads) > 0
    # Every fixture frame was OCR'd (recorded before the gate); a gated frame has no time.
    assert stats["banner_ocr_frames"] == len(reads) == 16
    gated = [readers.FrameRead.from_dict({**r.to_dict(), "ocr_region_s": {"feed": 0.4}})
             if r.t < 38 else r for r in reads]
    frames, read = _replay(gated)
    record = timeline.build_timeline(tmp_path / "294.mp4", BF6, ["redfox13"], HUD_ON,
                                     frames=frames, read=read)
    assert record["stats"]["banner_ocr_frames"] == sum(1 for r in reads if r.t >= 38) == 12


# --- rule cases on synthetic reads --------------------------------------------------


def _frame(t, feed=(), labels=(), luma=50.0, **ncc):
    return FrameRead(t=t, luma=luma, ncc=dict(ncc), feed=list(feed), labels=list(labels))


def _line(killer, victim, conf=0.95, icon=(20, 12), y=40):
    return FeedLine(y=y, killer=killer, victim=victim, conf=conf, icon=icon)


def _derive(reads, owners=("WolfRunner",)):
    assert BF6 is not None
    return timeline.derive_events(reads, BF6, owners, fps=2.0)


def test_a_new_line_needs_an_icon_and_a_clean_read():
    ev = _derive([
        _frame(1.0, [_line("WolfRunner", "Wildwoods04", conf=0.7)]),  # fading: too low
        _frame(1.5, [_line("redfox13", "Pinged an enemy soldier", icon=None)]),  # comms line
    ])
    assert _kind(ev, "kill") == []


def test_a_comms_line_with_a_ping_marker_is_no_kill_and_absorbs_its_fragments():
    # The ping marker passes the icon test (312); `ger` is a fire-garbled re-read on the
    # line's own row with a garbled killer.
    ev = _derive([
        _frame(1.0, [_line("OneTeaSpoon", "Pinged danger", y=120),
                     _line("OneTeaSpoon", "Canceled ping", y=140)]),
        _frame(1.5, [_line("OneTesSpDon", "Ringed denger", y=120),
                     _line("OneTeaSpoon", "Lancele", y=140)]),
        _frame(2.0, [_line("OmeTeaSpcmm", "ger", y=121)]),
    ])
    assert _kind(ev, "kill") == []


def test_comms_words_match_through_ocr_noise_but_not_gamertags():
    assert BF6 is not None
    for text in ("Pinged danger", "Ringed denger", "inged danger", "Caneeled ping",
                 "CanGeted-ping", "Pingedidanger", "Pinged an enemy soldier",
                 "Requested ammo"):
        assert timeline.is_comms(text, BF6), text
    for text in ("Basilip", "OneTeaSpoon", "Wildwoods04", "LIMA OTK", "Zi", "Pingu99x"):
        assert not timeline.is_comms(text, BF6), text


def test_a_two_character_victim_counts():
    ev = _derive([_frame(2.0, [_line("WolfRunner", "Zi")])])
    (kill,) = _kind(ev, "kill")
    assert kill["victim"] == "Zi" and kill["owner_killer"]


def test_a_merged_owner_and_victim_box_splits_into_an_owner_kill():
    # OCR merges a short victim into the owner's name across the icon, so the line has
    # no killer box and no icon read (312's WolfRunner -> Zi).
    ev = _derive([_frame(2.0, [_line(None, "WolfRunnerZi", icon=None)]),
                  _frame(2.5, [_line(None, "WolfRlnner-Zi", icon=None)])])
    (kill,) = _kind(ev, "kill")
    assert (kill["killer"], kill["victim"], kill["owner_killer"]) == ("WolfRunner", "Zi", True)


def test_split_owner_prefix_needs_the_whole_gamertag_and_a_victim():
    assert timeline.split_owner_prefix("WolfRunnerZi", ["WolfRunner"]) == ("WolfRunner", "Zi")
    assert timeline.split_owner_prefix("WolfRunner Basilip", ["WolfRunner"]) == (
        "WolfRunner", "Basilip")
    assert timeline.split_owner_prefix("WolfRunner", ["WolfRunner"]) is None
    assert timeline.split_owner_prefix("WolfRunnerZ", ["WolfRunner"]) is None
    assert timeline.split_owner_prefix("OneTeaSpoon", ["WolfRunner"]) is None


def test_the_owner_matches_with_an_icon_glyph_or_distance_fused_on():
    assert timeline.name_match("WlfRunnerX", "WolfRunner")  # the kill-confirm X read as a letter
    assert timeline.name_match("6 m  WolfRunner", "WolfRunner")
    assert not timeline.name_match("Basilip", "WolfRunner")
    assert not timeline.name_match("WolfRunnerFanClub", "WolfRunner")  # too many extras
    assert not timeline.name_match("Zi", "WolfRunner")


def test_a_fragment_of_a_live_lines_names_is_the_same_line():
    # Fire hides part of the line: `Wol`/`Bsilij` and `W0l`/`asilic` re-read 312's
    # WolfRunner -> Basilip; on 309 the track first seen as `soast55` keeps its fuller
    # `Ormier0oast55` read, which `Stormie` then overlaps.
    ev = _derive([
        _frame(7.0, [_line("WolfRlnner", "Basilip", y=166)]),
        _frame(7.5, [_line("Wol", "Bsilij", y=166)]),
        _frame(8.0, [_line("W0l", "asilic", y=146)]),
    ])
    assert [e["t"] for e in _kind(ev, "kill")] == [7.0]
    ev = _derive([
        _frame(7.0, [_line("soast55", "LimeWirev2", y=59)]),
        _frame(8.0, [_line("Ormier0oast55", "LimeWirev2", y=59)]),
        _frame(8.5, [_line("Stormie", "LimaWirevz", y=59)]),
    ])
    assert [e["t"] for e in _kind(ev, "kill")] == [7.0]


def test_a_read_goes_to_the_track_on_its_own_row():
    # Two identical comms lines: each re-read must stay on its row, or a later fragment
    # finds no live track on its row and becomes a kill.
    ping = "Pinged danger"
    ev = _derive([
        _frame(1.0, [_line("OneTeaSpoon", ping, y=106), _line("OneTeaSpoon", ping, y=146)]),
        _frame(1.5, [_line("OneTeaSpoon", ping, y=146)]),
        _frame(2.0, [_line("OneTeaSpoon", ping, y=106), _line("OmeTeaSpcmm", "ger", y=147)]),
    ])
    assert _kind(ev, "kill") == []


def test_312_reads_three_owner_kills_and_no_comms_lines():
    # 2 fps reads of 312's source: Zi downs a squadmate (~1 s), WolfRunner downs Basilip
    # (7 s), kills Zi and finishes Basilip (~13.5 s); OneTeaSpoon's three pings in
    # between are no kills.
    assert BF6 is not None
    ev = timeline.derive_events(_reads(312, name="2fps"), BF6, ["WolfRunner"], fps=2.0)
    kills = _kind(ev, "kill")
    assert [(e["victim"], e["owner_killer"]) for e in kills if not e["pre_existing"]] == [
        ("OneTeaSpoon", False), ("Basilip", True), ("Zi", True), ("Basilip", True)]
    assert not any(timeline.is_comms(e["victim"], BF6) for e in kills)


def test_a_track_stays_alive_for_three_seconds_and_then_counts_again():
    line = _line("WolfRunner", "Wildwoods04")
    garbled = _line("WolfRlnner", "Wi1dwoods04", conf=0.6, icon=None)
    ev = _derive([_frame(1.0, [line]), _frame(3.5, [garbled]), _frame(6.0, [line]),
                  _frame(9.5, [line])])
    # 3.5 and 6.0 re-read the live track (each within 3 s of the last sighting);
    # 9.5 is 3.5 s after 6.0, so it is a new line.
    assert [e["t"] for e in _kind(ev, "kill")] == [1.0, 9.5]


def test_the_owner_matches_through_ocr_noise_on_any_of_their_tags():
    ev = _derive([_frame(2.0, [_line("Stor1ierCoast", "someone")])],
                 owners=("redfox13", "stormiercoast"))
    (kill,) = _kind(ev, "kill")
    assert kill["owner_killer"] and kill["owner_tag"] == "stormiercoast"
    assert not kill["pre_existing"]


def test_labels_are_mapped_to_the_vocabulary_and_deduped_within_four_seconds():
    ev = _derive([
        _frame(1.0, labels=["KILLX2", "WOLFRUNNER", "MARAUDER6"]),
        _frame(2.0, labels=["KILL x2"]),
        _frame(6.5, labels=["KILL X2"]),
    ])
    assert [(e["t"], e["kind"], e["text"]) for e in ev] == [
        (1.0, "label", "KILL x2"), (1.0, "ribbon", "MARAUDER 6"), (6.5, "label", "KILL x2"),
    ]


# Every string of the inventory's label-box table (bench-results/hud-inventory-2026-10-14/
# catalog.md) plus the OCR slips the raw boxes show for them, with the expected text and
# row. The label row sits at y~470-522, the ribbon row at y~433.
_CATALOG_LABELS = [
    ("KILL", "KILL", "label"), ("KILL X2", "KILL x2", "label"),
    ("ENEMY SPOT", "ENEMY SPOT", "label"), ("ENEMY SPUT", "ENEMY SPOT", "label"),
    ("ENEMY SPOT X4", "ENEMY SPOT x4", "label"),
    ("KILL CONFIRMED", "KILL CONFIRMED", "label"),
    ("KILLS CONFIRMED", "KILL CONFIRMED", "label"),
    ("KILLCONFIRMED", "KILL CONFIRMED", "label"),
    ("KILL CONFIRMEO", "KILL CONFIRMED", "label"),
    ("HEADSHOT", "HEADSHOT", "label"), ("EADSHOT", "HEADSHOT", "label"),
    ("VEHICLE DAMAGE", "VEHICLE DAMAGE", "label"), ("VEHICLE BAMAGE", "VEHICLE DAMAGE", "label"),
    ("ENEMY SUPPRESSION", "ENEMY SUPPRESSION", "label"),
    ("ENEMYSUPPRESSION", "ENEMY SUPPRESSION", "label"),
    ("DOUBLE KILL", "DOUBLE KILL", "ribbon"), ("DOUBLEKILL", "DOUBLE KILL", "ribbon"),
    ("DEFENSIVE", "DEFENSIVE", "label"), ("OFFENSIVE", "OFFENSIVE", "label"),
    ("FFENSIVE X3", "OFFENSIVE x3", "label"),
    ("SPEARHEAD", "SPEARHEAD", "ribbon"), ("SPEARHBAD", "SPEARHEAD", "ribbon"),
    ("SQUAD WIPE", "SQUAD WIPE", "label"), ("SOUAD WIPE", "SQUAD WIPE", "label"),
    ("SDUAD WIPE", "SQUAD WIPE", "label"),
    ("LONG SHOT", "LONG SHOT", "label"), ("LONG SHOT 117M", "LONG SHOT", "label"),
    ("REVIVE", "REVIVE", "label"), ("ERASER", "ERASER", "ribbon"),
    ("VEHICLE DESTROYED", "VEHICLE DESTROYED", "label"),
    ("VEHICLE DESTROVED", "VEHICLE DESTROYED", "label"),
    ("SQUAD DAMAGE ASSIST", "SQUAD DAMAGE ASSIST", "label"),
    ("SOUAD DAMAGE ASSIST", "SQUAD DAMAGE ASSIST", "label"),
    ("DEFENDING", "DEFENDING", "label"), ("CAPTURING", "CAPTURING", "label"),
    ("NEUTRALIZING", "NEUTRALIZING", "label"), ("NELTRALIZING", "NEUTRALIZING", "label"),
    ("ASSIST CONFIRMED", "ASSIST CONFIRMED", "label"),
    ("ASSISTS CONFIRMED", "ASSIST CONFIRMED", "label"),
    ("ASSIST CONFIRMED X2", "ASSIST CONFIRMED x2", "label"),
    ("SURVIVAL", "SURVIVAL", "label"), ("SURUIVAL", "SURVIVAL", "label"),
    ("SPAWNED ON", "SPAWNED ON", "label"), ("SUPPLY", "SUPPLY", "label"),
    ("EQUIPMENT DESTROYED", "EQUIPMENT DESTROYED", "label"),
    ("QUAD KILL", "QUAD KILL", "ribbon"), ("QUAO KILL", "QUAD KILL", "ribbon"),
    ("CHEST LOOTED", "CHEST LOOTED", "label"), ("CHESTLOOTED", "CHEST LOOTED", "label"),
    ("EXECUTIONER", "EXECUTIONER", "ribbon"), ("TRIPLE KILL", "TRIPLE KILL", "ribbon"),
    ("PAYBACK", "PAYBACK", "ribbon"), ("PAYBACH", "PAYBACK", "ribbon"),
    ("HEADHUNTER 3", "HEADHUNTER 3", "ribbon"), ("CALLED IN", "CALLED IN", "label"),
    ("SAVIOR", "SAVIOR", "label"), ("BALLISTIC", "BALLISTIC", "ribbon"),
    ("RECON EXPERT", "RECON EXPERT", "ribbon"), ("RECONEXPERT", "RECON EXPERT", "ribbon"),
    ("ASSAULT EXPERT", "ASSAULT EXPERT", "ribbon"),
    ("ENGINEER EXPERT", "ENGINEER EXPERT", "ribbon"),
    ("SUPPORT EXPERT", "SUPPORT EXPERT", "ribbon"),
    ("SQUAD SPOT ASSIST", "SQUAD SPOT ASSIST", "label"),
    ("SOUAD SPOT ASSIST", "SQUAD SPOT ASSIST", "label"),
    ("SQUAD PILOT ASSIST", "SQUAD PILOT ASSIST", "label"),
    ("SPOT ASSIST", "SPOT ASSIST", "label"), ("SPUT ASSIST", "SPOT ASSIST", "label"),
    ("TANK BUSTER", "TANK BUSTER", "ribbon"), ("AVENGER", "AVENGER", "label"),
    ("ROADMASTER", "ROADMASTER", "ribbon"), ("FLYING ACE", "FLYING ACE", "ribbon"),
    ("FIRE SUPPORT", "FIRE SUPPORT", "ribbon"), ("CRITICAL ASSIST", "CRITICAL ASSIST", "label"),
    ("SQUAD VEHICLE SPAWN", "SQUAD VEHICLE SPAWN", "label"),
    ("SQUAD VEHICLESPAWN", "SQUAD VEHICLE SPAWN", "label"),
    ("TROOPER", "TROOPER", "ribbon"),
    ("SQUAD REVIVE", "SQUAD REVIVE", "label"), ("SOUAD REVIVE", "SQUAD REVIVE", "label"),
    ("SURVIVALIST", "SURVIVALIST", "ribbon"), ("SENTINEL", "SENTINEL", "ribbon"),
    ("NEUTRALIZED", "NEUTRALIZED", "label"), ("BLINDSIDE", "BLINDSIDE", "ribbon"),
    ("SQUAD DRIVER ASSIST", "SQUAD DRIVER ASSIST", "label"),
    ("SQUAD ORIVER ASSIST", "SQUAD DRIVER ASSIST", "label"),
    ("CODEBREAKER", "CODEBREAKER", "ribbon"), ("SABOTEUR", "SABOTEUR", "ribbon"),
    ("MOTORHEAD", "MOTORHEAD", "ribbon"), ("WAYFINDER", "WAYFINDER", "ribbon"),
    ("SCAVENGER", "SCAVENGER", "ribbon"), ("INTERCEPTOR", "INTERCEPTOR", "ribbon"),
    ("FORCED CRASH", "FORCED CRASH", "label"), ("MARAUDER 5", "MARAUDER 5", "ribbon"),
    ("SQUAD LEADER", "SQUAD LEADER", "label"),
    # Raw-box strings outside the 2+ clip table, and the Unicode multiplier sign.
    ("SQUAD SAVIOR", "SQUAD SAVIOR", "label"), ("SQUAD SUPPLY", "SQUAD SUPPLY", "label"),
    ("SQUAD PASSENGER ASSIST", "SQUAD PASSENGER ASSIST", "label"),
    ("SUUAD PASSENGER ASSIST", "SQUAD PASSENGER ASSIST", "label"),
    ("DAMAGE ASSIST", "DAMAGE ASSIST", "label"), ("DAMAGE ASSIST 50", "DAMAGE ASSIST", "label"),
    ("GADGET SPAWN", "GADGET SPAWN", "label"), ("GADGET SPAWN x2", "GADGET SPAWN x2", "label"),
    ("VEHICLE DAMAGE ×2", "VEHICLE DAMAGE x2", "label"), ("KILL×3", "KILL x3", "label"),
]


@pytest.mark.parametrize(("token", "text", "kind"), _CATALOG_LABELS)
def test_catalog_label_strings_normalize_to_their_own_entry(token, text, kind):
    assert BF6 is not None
    assert timeline.norm_label(token, BF6) == (text, kind)


@pytest.mark.parametrize("token", ["WOLFRUNNER", "CAPTURE", "PING", "+100"])
def test_non_vocabulary_label_box_strings_are_dropped(token):
    # Squadmate names and world prompts also land in the label box.
    assert BF6 is not None
    assert timeline.norm_label(token, BF6) is None


@pytest.mark.parametrize(("token", "text"), [
    ("SQUAD WIPE", "SQUAD WIPE"), ("SOUAD WIPE", "SQUAD WIPE"),
    ("LAST SQUAD MEMBER ALIVE", "LAST SQUAD MEMBER ALIVE"),
    ("LAST SQUAD MEMBER ALIVE 150", "LAST SQUAD MEMBER ALIVE"),  # a fused marker distance
    ("REDFOX13 DOWNED", "REDFOX13 DOWNED"), ("ZIMM DEAD", "ZIMM DEAD"),
    ("BEEFY CURTAINS DEAD", "BEEFY CURTAINS DEAD"),
    ("BDEFEAT IS IMMINENT", "DEFEAT IS IMMINENT"), ("VICTORY IS IMMINENT", "VICTORY IS IMMINENT"),
    ("RETURN TO COMBAT AREA", "RETURN TO COMBAT AREA"), ("60 SECONDS LEFT", "60 SECONDS LEFT"),
    # World prompts, other banners and look-alikes are not stakes banners.
    ("PING", None), ("CAPTURE", None), ("DEFEND", None), ("PICK UP", None),
    ("MISSION IS HALF OVER", None), ("KNIGHT SQUAD WIPED", None), ("DOWNED", None),
    ("I SEE YOU DOWNED", None), ("SEE YOU DEAD", None),
    ("ISEEYOU DOWNED", None), ("I SEE Y0U DOWNED", None),
    # One edit from DEAD or DOWNED is an everyday word, never a squadmate's state.
    ("WE HAVE TAKEN THE LEAD", None), ("WE HAVE LOST THE LEAD", None),
    ("SQUAD LEAD", None), ("AIM FOR THE HEAD", None), ("ENEMY DEAL", None),
    ("Real Proud Dad", None),
    ("SOUADWIPE", "SQUAD WIPE"),
    ("LAST SOUAD MEMBER ALIVE", "LAST SQUAD MEMBER ALIVE"),
    ("WOLFRUNNER DOWNED", "WOLFRUNNER DOWNED"), ("HIGHFLIGHTS DEAD", "HIGHFLIGHTS DEAD"),
    ("60 SECOND LEFT", "60 SECONDS LEFT"),  # the long suffix keeps its one-edit fuzz
    # Whole banners take at most BANNER_MAX_EDITS: SQUAD WIPE's real 2-edit reads stay,
    # a 3-edit RETURN TO COMBAT AREA (4 under len // 5) no longer matches.
    ("SOUAL WIPE", "SQUAD WIPE"), ("RETURN T0 C0MBAI AREA", None), ("ENTER COMBAT AREA", None),
    # A generic or fragment head is not a squadmate.
    ("ENEMY DOWNED", None), ("TARGET DEAD", None), ("ENEMY PILOT DOWNED", None),
    ("m  |Downed", None), ("X Dead", None),
])
def test_banner_strings_normalize_to_the_stakes_vocabulary(token, text):
    assert BF6 is not None
    assert timeline.norm_banner(token, BF6) == text


def test_banner_spans_merge_across_a_one_second_gap_and_prompts_are_dropped():
    def banner(t, *texts):
        return FrameRead(t=t, luma=50.0, banners=list(texts))

    ev = _derive([banner(1.0, "PING"), banner(1.5, "SOUAD WIPE"), banner(2.0, "SQUAD WIPE"),
                  banner(3.0, "SQUAD WIPE", "CAPTURE"), banner(3.5), banner(6.0, "SQUAD WIPE")])
    assert [(e["t"], e["t_end"], e["kind"], e["text"]) for e in ev] == [
        (1.5, 3.0, "banner", "SQUAD WIPE"), (6.0, 6.0, "banner", "SQUAD WIPE"),
    ]


def test_down_spans_merge_across_a_one_second_flicker():
    reads = [_frame(t, player_card=0.9 if t in (1.0, 1.5, 2.5) else 0.2) for t in
             (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 5.0, 5.5)]
    reads[-1].ncc["damage_log"] = 0.9
    assert [(e["t"], e["t_end"]) for e in _kind(_derive(reads), "down")] == [(1.0, 2.5), (5.5, 5.5)]


# --- the VLM icon class ----------------------------------------------------------------


class _Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def _owner_burst(n=6):
    return [{"t": 16.5, "kind": "kill", "owner_killer": True, "pre_existing": False,
             "icon_class": None, "y": 25 + 20 * i, "victim": f"v{i}"} for i in range(n)]


def _fake_vlm(monkeypatch, answer=None, clock=None, cost=0.0):
    calls: list[dict] = []

    def _call(messages, settings, diag=None, *, retry=True, timeout_s=None, component="detect",
              session_key=None):
        calls.append({"timeout_s": timeout_s, "retry": retry, "messages": messages,
                      "component": component, "session_key": session_key})
        if clock is not None:
            clock.t += cost
        return answer

    monkeypatch.setattr(detect, "call_vlm", _call)
    return calls


def _crops(events):
    """One blank row crop per event, where the read loop would have cut it."""
    return [timeline.RowCrop(e["t"], e["y"], timeline.fold(str(e.get("victim") or "")),
                             np.zeros((22, 330, 3), np.uint8)) for e in events]


def test_icon_calls_are_capped_per_clip(monkeypatch, tmp_path):
    assert BF6 is not None
    calls = _fake_vlm(monkeypatch, {"icon": "gadget"})
    events = _owner_burst()
    settings = HUD_ON.model_copy(update={"hud_icon_calls": 4})
    stats = timeline.classify_owner_icons(events, _crops(events), settings,
                                          deadline=1e9, clock=_Clock())
    assert stats == {"calls": 4, "classified": 4}
    assert [e["icon_class"] for e in events] == ["gadget"] * 4 + [None, None]
    assert all(e["icon_reader"] == "vlm" for e in events[:4])
    assert all(c["retry"] is False and c["component"] == "hud-icon" for c in calls)
    # One image, the class-only prompt.
    content = calls[0]["messages"][0]["content"]
    assert content[0]["type"] == "image_url" and '"icon"' in content[1]["text"]


def test_each_icon_call_waits_at_most_the_remaining_budget_or_sixty_seconds(monkeypatch, tmp_path):
    assert BF6 is not None
    clock = _Clock(0.0)
    calls = _fake_vlm(monkeypatch, {"icon": "sniper"}, clock=clock, cost=40.0)
    events = _owner_burst(4)
    timeline.classify_owner_icons(events, _crops(events), HUD_ON, deadline=100.0,
                                  clock=clock)
    # 100 s left -> 60; then 60 -> 60; then 20 -> 20; then the budget is spent.
    assert [c["timeout_s"] for c in calls] == [60.0, 60.0, 20.0]
    assert [e["icon_class"] for e in events] == ["sniper", "sniper", "sniper", None]


def test_no_icon_call_once_the_budget_is_spent(monkeypatch, tmp_path):
    assert BF6 is not None
    calls = _fake_vlm(monkeypatch, {"icon": "sniper"})
    events = _owner_burst(2)
    stats = timeline.classify_owner_icons(events, _crops(events), HUD_ON, deadline=5.0,
                                          clock=_Clock(10.0))
    assert calls == [] and stats["calls"] == 0


def test_a_failed_or_odd_icon_answer_is_null_or_unknown(monkeypatch, tmp_path):
    assert BF6 is not None
    _fake_vlm(monkeypatch, None)
    events = _owner_burst(1)
    timeline.classify_owner_icons(events, _crops(events), HUD_ON, deadline=1e9,
                                  clock=_Clock())
    assert events[0]["icon_class"] is None and "icon_reader" not in events[0]
    _fake_vlm(monkeypatch, {"icon": "railgun"})
    timeline.classify_owner_icons(events, _crops(events), HUD_ON, deadline=1e9,
                                  clock=_Clock())
    assert events[0]["icon_class"] == "unknown"


def test_only_new_owner_kill_lines_get_an_icon_call(monkeypatch, tmp_path):
    assert BF6 is not None
    calls = _fake_vlm(monkeypatch, {"icon": "gun"})
    events = [
        {"t": 0.0, "kind": "kill", "owner_killer": True, "pre_existing": True, "y": 30},
        {"t": 3.0, "kind": "kill", "owner_killer": False, "pre_existing": False, "y": 30},
        {"t": 4.0, "kind": "kill", "owner_killer": True, "pre_existing": False, "y": 30},
    ]
    timeline.classify_owner_icons(events, _crops(events), HUD_ON, deadline=1e9,
                                  clock=_Clock())
    assert len(calls) == 1 and events[2]["icon_class"] == "gun"


def test_the_icon_crop_is_the_lines_next_sighting_else_its_first():
    ev = {"t": 16.5, "y": 105, "victim": "SettleVagabond81"}
    first = timeline.RowCrop(16.5, 105, timeline.fold("SettleVagabond81"), None)
    settled = timeline.RowCrop(17.0, 99, timeline.fold("SettleVagabond81"), None)
    other = timeline.RowCrop(17.0, 79, timeline.fold("neighXTOE"), None)
    late = timeline.RowCrop(18.0, 99, timeline.fold("SettleVagabond81"), None)
    assert timeline._pick_crop(ev, [late, other, settled, first]) is settled
    assert timeline._pick_crop(ev, [late, other, first]) is first
    assert timeline._pick_crop(ev, [late, other]) is None


def test_build_timeline_cuts_owner_rows_from_the_frame_it_read():
    assert BF6 is not None
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[50:70, 940:1270] = 7
    read = _frame(2.0, [_line("WolfRlnner", "x1", y=60), _line("someone", "x2", y=80),
                        _line("WolfRunner", "x3", icon=None, y=100)])
    (crop,) = timeline.owner_row_crops(read, frame, BF6, ["WolfRunner"])
    assert (crop.t, crop.y, crop.img.shape) == (2.0, 60, (22, 330, 3))
    assert crop.img[1:21].min() == 7 and crop.img[0].max() == 0
    frame[:] = 0  # a copy, not a view of the decoder's buffer
    assert crop.img[5, 5, 0] == 7


# --- build_timeline: the record, the budget, failures -----------------------------------


def _replay(reads):
    """frames/read fakes that replay recorded reads instead of decoding."""
    by_t = {r.t: r for r in reads}

    def frames(_rendition, _fps, **_k):
        for r in reads:
            yield r.t, np.zeros((720, 1280, 3), np.uint8)

    def read(t, _img, _game, **_k):
        return by_t[t]

    return frames, read


def test_build_timeline_records_events_and_stats(monkeypatch, tmp_path):
    assert BF6 is not None
    _fake_vlm(monkeypatch, {"icon": "gadget"})
    frames, read = _replay(_reads(309, 2))
    record = timeline.build_timeline(tmp_path / "309.mp4", BF6, ["WolfRunner"], HUD_ON,
                                     frames=frames, read=read)
    assert record["version"] == timeline.RECORD_VERSION
    assert (record["game"], record["hud_version"], record["fps"]) == ("battlefield-6", 4, 2.0)
    assert "error" not in record
    stats = record["stats"]
    assert stats["frames"] == 41 and stats["feed_lines"] > 0 and stats["labels"] > 0
    assert set(stats["templates"]) == {"player_card", "damage_log", "deploy", "customize"}
    assert stats["icon_calls"] == 6 and stats["icons_classified"] == 6
    assert len(_owner_kills(record["events"])) == 6
    json.dumps(record)  # it must store as JSON


@pytest.mark.parametrize("workers", [1, 3])
def test_a_timeout_keeps_the_partial_events(monkeypatch, tmp_path, workers):
    assert BF6 is not None
    calls = _fake_vlm(monkeypatch, {"icon": "gun"})
    reads = _reads(307)
    clock = _Clock(0.0)
    frames, replay = _replay(reads)

    def read(t, img, game, **k):
        clock.t += 1.0  # one second per frame against a 30 s budget
        return replay(t, img, game)

    settings = HUD_ON.model_copy(update={"hud_timeout_s": 30.0, "hud_ocr_workers": workers})
    record = timeline.build_timeline(tmp_path / "307.mp4", BF6, ["redfox13"], settings,
                                     frames=frames, read=read, clock=clock)
    assert record["error"] == "hud_timeout"
    # A pool also keeps the frames it was handed before the deadline: at most 2 per
    # worker past a serial read's 31.
    extra = 0 if workers == 1 else 2 * workers
    assert 31 <= record["stats"]["frames"] <= 31 + extra
    assert _kind(record["events"], "down")  # 3.75 s is inside the frames read
    assert not _kind(record["events"], "deploy")  # 10.75 s is not
    assert calls == []  # the budget is spent, so no icon call


def test_icon_calls_that_overrun_the_budget_record_a_timeout(monkeypatch, tmp_path):
    assert BF6 is not None
    clock = _Clock(0.0)
    calls = _fake_vlm(monkeypatch, {"icon": "gun"}, clock=clock, cost=25.0)
    reads = [_frame(1.0, [_line("WolfRunner", "victim01", y=40)])]
    frames, read = _replay(reads)
    settings = HUD_ON.model_copy(update={"hud_timeout_s": 20.0})
    record = timeline.build_timeline(tmp_path / "x.mp4", BF6, ["WolfRunner"], settings,
                                     frames=frames, read=read, clock=clock)
    assert len(calls) == 1
    assert record["error"] == "hud_timeout"
    assert _owner_kills(record["events"])[0]["icon_class"] == "gun"  # the answer is kept


def test_a_missing_ocr_wheel_is_a_recorded_error_not_a_crash(tmp_path):
    assert BF6 is not None

    def frames(_r, _f, **_k):
        yield 0.0, None

    def read(*_a, **_k):
        raise ImportError("No module named 'rapidocr'")

    record = timeline.build_timeline(tmp_path / "x.mp4", BF6, [], HUD_ON, frames=frames, read=read)
    assert record["error"] == "hud_unavailable"
    assert "rapidocr" in record["error_detail"]["message"]
    assert record["events"] == []


def test_a_decode_failure_is_recorded(tmp_path):
    assert BF6 is not None

    def frames(_r, _f, **_k):
        raise readers.HudDecodeError("ffmpeg exited 1: moov atom not found")
        yield  # pragma: no cover - makes this a generator

    record = timeline.build_timeline(tmp_path / "x.mp4", BF6, [], HUD_ON, frames=frames)
    assert record["error"] == "hud_decode_failed"


def _source_then_rendition(monkeypatch, tmp_path, fail_after: int, clock=None):
    """A source `choose_input` accepts whose decode fails after `fail_after` frames, and
    a rendition that decodes 3; returns (the record, the paths decoded, src, rend)."""
    assert BF6 is not None
    src, rend = tmp_path / "src.mp4", tmp_path / "rend.mp4"
    monkeypatch.setattr(readers, "choose_input", lambda s, r: readers.HudInput(
        s, {"read": "source", "height": 2160, "tonemapped": False},
        retime_vf="settb=1/60", source_vf="scale=2560:1440"))
    decoded = []

    def frames(path, fps, **_k):
        decoded.append(path)
        for i in range(fail_after if path == src else 3):
            yield i / fps, None
        if path == src:
            if clock is not None:
                clock.t += 300.0  # the failing decode spends the whole 240 s budget
            raise readers.HudDecodeError("ffmpeg exited 69: Invalid NAL unit size")

    def read(t, _img, _game, **_k):
        return FrameRead(t=t, luma=50.0)

    record = timeline.build_timeline(rend, BF6, [], HUD_ON, source=src, frames=frames,
                                     read=read, **({"clock": clock} if clock else {}))
    return record, decoded, src, rend


@pytest.mark.parametrize("fail_after", [0, 2], ids=["before-any-frame", "mid-way"])
def test_a_source_decode_failure_is_read_again_from_the_rendition(monkeypatch, tmp_path,
                                                                   fail_after):
    record, decoded, src, rend = _source_then_rendition(monkeypatch, tmp_path, fail_after)
    assert decoded == [src, rend]
    assert record["input"]["read"] == "rendition"
    assert record["input"]["fallback"] == "source_decode_failed"
    assert "69" in record["input"]["source_error"]["message"]
    # From scratch: only the rendition's frames, no error.
    assert "error" not in record and record["stats"]["frames"] == 3


def test_a_source_decode_failure_past_the_budget_keeps_the_error(monkeypatch, tmp_path):
    record, decoded, src, _ = _source_then_rendition(monkeypatch, tmp_path, 2,
                                                     clock=_Clock(0.0))
    assert decoded == [src]
    assert record["input"]["read"] == "source"
    assert record["error"] == "hud_decode_failed" and record["stats"]["frames"] == 2


# --- read_clip_hud: the stage ------------------------------------------------------------


@pytest.fixture
def db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(User(gamertag="stormiercoast", real_name="Sam", tz="America/Denver",
                   resilio_folder="orion"))
        s.add(Game(name="Battlefield 6"))
        s.add(Game(name="Ghost of Tsushima"))
        s.commit()
        s.add(Gamertag(user_id=1, platform="pc", tag="redfox13"))
        s.commit()
    monkeypatch.setattr(timeline, "engine", engine)
    return engine


def _add_clip(engine, tmp_path, *, game_id=1, **kw) -> int:
    rendition = tmp_path / "r.mp4"
    rendition.write_bytes(b"\0")
    with Session(engine) as s:
        clip = Clip(owner_user_id=1, game_id=game_id, original_filename="c.mp4",
                    original_path="/c.mp4", status=ClipStatus.READY,
                    web_rendition_path=str(rendition), **kw)
        s.add(clip)
        s.commit()
        return not_none(clip.id)


def _stored(engine, clip_id):
    with Session(engine) as s:
        return not_none(s.get(Clip, clip_id)).hud_events_json


def test_the_owner_is_their_users_tag_plus_every_gamertags_row(db, tmp_path):
    cid = _add_clip(db, tmp_path)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        assert timeline.owner_gamertags(s, clip) == ["stormiercoast", "redfox13"]


def test_the_stage_reads_and_stores_the_record(db, monkeypatch, tmp_path):
    seen = {}

    def _build(rendition, game, owners, settings, *, source=None, job_key=None):
        seen["owners"], seen["source"], seen["key"] = owners, source, job_key
        return {"version": 1, "events": [{"t": 1.0, "kind": "black"}], "stats": {}}

    monkeypatch.setattr(timeline, "build_timeline", _build)
    cid = _add_clip(db, tmp_path)
    record = timeline.read_clip_hud(cid, HUD_ON)
    assert record is not None and _stored(db, cid) == record
    assert seen["owners"] == ["stormiercoast", "redfox13"]
    # The source capture is offered to the reader (D17), which falls back on its own.
    assert seen["source"] == Path("/c.mp4")
    assert seen["key"] == f"squadcam:clip:{cid}"  # icon calls share the clip's detection session


def test_the_stage_is_inert_when_disabled_or_for_a_game_with_no_entry(db, monkeypatch, tmp_path):
    monkeypatch.setattr(timeline, "build_timeline", lambda *a, **k: pytest.fail("must not read"))
    cid = _add_clip(db, tmp_path)
    assert timeline.read_clip_hud(cid, HUD_ON.model_copy(update={"hud_enabled": False})) is None
    other = _add_clip(db, tmp_path, game_id=2)
    nogame = _add_clip(db, tmp_path, game_id=None)
    assert timeline.read_clip_hud(other, HUD_ON) is None
    assert timeline.read_clip_hud(nogame, HUD_ON) is None
    assert _stored(db, cid) is None and _stored(db, other) is None


def test_only_if_missing_reuses_a_stored_record(db, monkeypatch, tmp_path):
    monkeypatch.setattr(timeline, "build_timeline", lambda *a, **k: pytest.fail("must not read"))
    cid = _add_clip(db, tmp_path, hud_events_json={"version": 1, "events": []})
    assert timeline.read_clip_hud(cid, HUD_ON, only_if_missing=True) is None


def test_a_stage_failure_is_a_warning_and_an_error_record(db, monkeypatch, tmp_path, caplog):
    def _boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(timeline, "owner_gamertags", _boom)
    cid = _add_clip(db, tmp_path)
    record = timeline.read_clip_hud(cid, HUD_ON)
    assert record is not None and record["error"] == "hud_exception"
    assert _stored(db, cid)["error"] == "hud_exception"
    assert any(r.levelname == "WARNING" for r in caplog.records)


def test_an_empty_log_on_a_registry_game_warns_with_its_stats(db, monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(timeline, "build_timeline",
                        lambda *a, **k: {"version": 1, "events": [], "stats": {"frames": 40}})
    cid = _add_clip(db, tmp_path)
    timeline.read_clip_hud(cid, HUD_ON)
    assert any("no HUD events" in r.getMessage() and "'frames': 40" in r.getMessage()
               for r in caplog.records if r.levelname == "WARNING")


# --- the facts block ------------------------------------------------------------------------


def test_the_facts_block_states_the_burst_the_card_and_the_absence_line():
    ev = _events(309, ["WolfRunner"]) + _kind(_events(307, ["WolfRunner"]), "down")
    for k, cls in zip(_owner_kills(ev), ["sniper", "sniper", "gadget", "gadget", "gadget", "gadget"],
                      strict=True):
        k["icon_class"] = cls
    text = timeline.facts_block({"events": ev})
    assert text is not None
    lines = text.splitlines()
    assert lines[0] == timeline.FACTS_HEADER and lines[-1] == timeline.FACTS_ABSENCE
    assert "an event missing here may still have happened" in lines[0]
    assert ("- 16.5s: kill feed, the owner (WolfRunner) killed 6: Wildwoods04, spatial_tub57, "
            "greatgaif8, neighXTOE, SettleVagabond81, freecitiez05; weapon icons (model-read): "
            "4 gadget, 2 sniper") in lines
    assert "- 18s: ribbon MARAUDER 6" in lines
    assert "- 17s: label HEADSHOT x2" in lines
    assert ("- 3.75s–7.75s: the owner is down (killer card at 5.25s: SHADOWRANGER807, USG-90, "
            "SUBMACHINE GUN)") in lines
    assert "- 10 other kill-feed line(s) not involving the owner (omitted)" in lines


def test_the_facts_block_marks_pre_clip_kills_and_a_timeout():
    ev = _events(307, ["redfox13"])
    text = timeline.facts_block({"events": ev, "error": "hud_timeout"})
    assert text is not None
    assert ("- 0s: already on screen at the clip's start (a kill from before the clip): "
            "redfox13 killed nelghXTOE") in text
    assert "- 3.75s: kill feed, SHAD0WRANGER807 killed the owner (redfox13)" in text
    assert "ran out of time" in text


def test_no_record_or_no_events_means_no_facts_block():
    assert timeline.facts_block(None) is None
    assert timeline.facts_block({"version": 1, "events": [], "error": "hud_unavailable"}) is None


def test_a_watchdog_kill_mid_decode_is_a_timeout(tmp_path):
    assert BF6 is not None
    seen: dict = {}

    def frames(_r, _f, **k):
        seen.update(k)
        yield 0.0, np.zeros((720, 1280, 3), np.uint8)
        raise readers.HudDecodeTimeout("ffmpeg killed after 240s")

    reads = [_frame(0.0)]
    record = timeline.build_timeline(tmp_path / "x.mp4", BF6, [], HUD_ON, frames=frames,
                                     read=lambda *_a, **_k: reads[0], clock=_Clock(0.0))
    assert seen["timeout_s"] == HUD_ON.hud_timeout_s  # the whole budget, at the start
    assert record["error"] == "hud_timeout" and record["stats"]["frames"] == 1


def _watchdog_trip(monkeypatch, clock):
    def frames(_r, _f, **_k):
        yield 0.0, np.zeros((720, 1280, 3), np.uint8)
        clock.t = 20.5  # the watchdog kills ffmpeg once the budget is gone
        raise readers.HudDecodeTimeout("ffmpeg killed after 20s")

    reads = [_frame(0.0)]
    return {"frames": frames, "read": lambda *_a, **_k: reads[0]}


def _frame_loop_trip(monkeypatch, clock):
    frames, replay = _replay(_reads(307))

    def read(t, img, game, **_k):
        clock.t += 1.0  # one second per frame against the 20 s budget
        return replay(t, img, game)

    return {"frames": frames, "read": read}


def _icon_call_trip(monkeypatch, clock):
    _fake_vlm(monkeypatch, {"icon": "gun"}, clock=clock, cost=25.0)
    frames, read = _replay([_frame(1.0, [_line("stormiercoast", "victim01", y=40)])])
    return {"frames": frames, "read": read}


@pytest.mark.parametrize("trip", [_watchdog_trip, _frame_loop_trip, _icon_call_trip],
                         ids=["decode_watchdog", "frame_loop", "icon_calls"])
def test_every_timeout_trip_warns_with_the_budget_elapsed_and_events_kept(
    db, monkeypatch, tmp_path, caplog, trip
):
    clock = _Clock(0.0)
    fakes = trip(monkeypatch, clock)
    build = timeline.build_timeline
    monkeypatch.setattr(timeline, "build_timeline",
                        lambda *a, **k: build(*a, **k, clock=clock, **fakes))
    settings = HUD_ON.model_copy(update={"hud_timeout_s": 20.0})
    cid = _add_clip(db, tmp_path)
    record = not_none(timeline.read_clip_hud(cid, settings))
    assert record["error"] == "hud_timeout" and _stored(db, cid)["error"] == "hud_timeout"
    warning = next(r.getMessage() for r in caplog.records
                   if r.levelname == "WARNING" and f"clip {cid} hud_timeout" in r.getMessage())
    assert f"after {record['reader_s']:.1f}s of a 20s budget" in warning
    assert record["reader_s"] > 20.0
    assert f"{len(record['events'])} events kept" in warning


# --- build_timeline: the OCR pool and the QSV decode ----------------------------------


def test_pooled_reads_come_back_in_decode_order(monkeypatch, tmp_path):
    assert BF6 is not None
    import random
    import time as _time

    def frames(_r, fps, **_k):
        for i in range(20):
            yield i / fps, np.full((720, 1280, 3), i, np.uint8)

    def read(t, img, _game, **_k):
        _time.sleep(random.uniform(0, 0.01))  # finish out of order
        return FrameRead(t=t, luma=float(img[0, 0, 0]))

    random.seed(7)
    seen = []
    real_derive = timeline.derive_events

    def derive(reads, *a, **k):
        seen.extend(r.luma for r in reads)
        return real_derive(reads, *a, **k)

    monkeypatch.setattr(timeline, "derive_events", derive)
    settings = HUD_ON.model_copy(update={"hud_ocr_workers": 3})
    record = timeline.build_timeline(tmp_path / "x.mp4", BF6, [], settings,
                                     frames=frames, read=read)
    assert "error" not in record
    assert seen == [float(i) for i in range(20)]


def test_a_read_that_raises_on_the_pool_is_recorded(tmp_path):
    assert BF6 is not None

    def frames(_r, fps, **_k):
        for i in range(10):
            yield i / fps, None

    def read(t, _img, _game, **_k):
        if t >= 2.0:
            raise ValueError("bad crop")
        return FrameRead(t=t, luma=50.0)

    settings = HUD_ON.model_copy(update={"hud_ocr_workers": 3})
    record = timeline.build_timeline(tmp_path / "x.mp4", BF6, [], settings,
                                     frames=frames, read=read)
    assert record["error"] == "hud_exception"
    assert record["stats"]["frames"] == 4  # 0.0-1.5 s, read before the failing frame


def test_a_failed_qsv_decode_reads_the_source_again_on_the_cpu(monkeypatch, tmp_path):
    assert BF6 is not None
    src, rend = tmp_path / "src.mp4", tmp_path / "rend.mp4"
    monkeypatch.setattr(readers, "choose_input", lambda s, r: readers.HudInput(
        s, {"read": "source", "height": 2160, "tonemapped": False},
        retime_vf="settb=1/60", source_vf="scale=2560:1440", qsv_format="nv12"))
    monkeypatch.setattr(readers, "qsv_decode_available", lambda: True)
    calls = []

    def frames(path, fps, **k):
        calls.append((path, k.get("qsv_format")))
        for i in range(3):
            yield i / fps, None
        if k.get("qsv_format"):
            raise readers.HudDecodeError("ffmpeg exited 139: Segmentation fault")

    record = timeline.build_timeline(rend, BF6, [], HUD_ON, source=src, frames=frames,
                                     read=lambda t, *_a, **_k: FrameRead(t=t, luma=50.0))
    assert calls == [(src, "nv12"), (src, None)]
    assert record["input"]["read"] == "source" and record["input"]["decode"] == "cpu"
    assert record["input"]["decode_fallback_at_s"] >= 0
    assert record["input"]["decode_fallback"] == "qsv_failed"
    assert "139" in record["input"]["qsv_error"]["message"]
    assert "error" not in record and record["stats"]["frames"] == 3


def test_qsv_decode_is_skipped_when_switched_off(monkeypatch, tmp_path):
    assert BF6 is not None
    monkeypatch.setattr(readers, "choose_input", lambda s, r: readers.HudInput(
        s, {"read": "source", "height": 2160, "tonemapped": False},
        retime_vf="settb=1/60", source_vf="scale=2560:1440", qsv_format="nv12"))
    monkeypatch.setattr(readers, "qsv_decode_available", lambda: True)
    seen = []

    def frames(_p, fps, **k):
        seen.append(k.get("qsv_format"))
        yield 0.0, None

    settings = HUD_ON.model_copy(update={"hud_hw_decode": False})
    record = timeline.build_timeline(tmp_path / "r.mp4", BF6, [], settings,
                                     source=tmp_path / "s.mp4", frames=frames,
                                     read=lambda t, *_a, **_k: FrameRead(t=t, luma=50.0))
    assert seen == [None] and record["input"]["decode"] == "cpu"


def _qsv_source(monkeypatch):
    monkeypatch.setattr(readers, "choose_input", lambda s, r: readers.HudInput(
        s, {"read": "source", "height": 2160, "tonemapped": True},
        retime_vf="settb=1/60", source_vf="zscale", qsv_format="p010le"))
    monkeypatch.setattr(readers, "qsv_decode_available", lambda: True)


def test_a_reader_exception_does_not_blame_the_decoder(monkeypatch, tmp_path):
    assert BF6 is not None
    _qsv_source(monkeypatch)
    calls = []

    def frames(path, fps, **k):
        calls.append(k.get("qsv_format"))
        yield 0.0, None

    def read(*_a, **_k):
        raise ValueError("bad crop")

    record = timeline.build_timeline(tmp_path / "r.mp4", BF6, [], HUD_ON,
                                     source=tmp_path / "s.mp4", frames=frames, read=read)
    # The QSV read, then the rendition (source_failed); never a CPU re-read of the source.
    assert calls == ["p010le", None]
    assert "decode_fallback" not in record["input"]
    assert record["error"] == "hud_exception"


def test_no_qsv_device_reads_the_source_on_the_cpu_and_says_why(monkeypatch, tmp_path):
    assert BF6 is not None
    _qsv_source(monkeypatch)
    monkeypatch.setattr(readers, "qsv_decode_available", lambda: False)
    seen = []

    def frames(_p, fps, **k):
        seen.append(k.get("qsv_format"))
        yield 0.0, None

    record = timeline.build_timeline(tmp_path / "r.mp4", BF6, [], HUD_ON,
                                     source=tmp_path / "s.mp4", frames=frames,
                                     read=lambda t, *_a, **_k: FrameRead(t=t, luma=50.0))
    assert seen == [None]
    assert (record["input"]["decode"], record["input"]["decode_skip"]) == ("cpu", "no_device")


def test_both_source_decodes_failing_keeps_the_qsv_attempt_in_the_record(monkeypatch, tmp_path):
    assert BF6 is not None
    _qsv_source(monkeypatch)
    src = tmp_path / "s.mp4"

    def frames(path, fps, **_k):
        yield 0.0, None
        if path == src:
            raise readers.HudDecodeError("ffmpeg exited 1: broken")

    record = timeline.build_timeline(tmp_path / "r.mp4", BF6, [], HUD_ON, source=src,
                                     frames=frames,
                                     read=lambda t, *_a, **_k: FrameRead(t=t, luma=50.0))
    assert record["input"]["read"] == "rendition"
    assert record["input"]["decode_fallback"] == "qsv_failed"


def test_a_read_failing_after_the_deadline_stays_a_timeout(tmp_path):
    assert BF6 is not None
    clock = _Clock(0.0)

    def frames(_r, fps, **_k):
        for i in range(10):
            yield i / fps, None

    def read(t, *_a, **_k):
        clock.t += 10.0
        if t >= 1.0:
            raise ValueError("bad crop")
        return FrameRead(t=t, luma=50.0)

    settings = HUD_ON.model_copy(update={"hud_timeout_s": 5.0, "hud_ocr_workers": 3})
    record = timeline.build_timeline(tmp_path / "x.mp4", BF6, [], settings, frames=frames,
                                     read=read, clock=clock)
    assert record["error"] == "hud_timeout"
