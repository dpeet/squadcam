"""Co-op correlation tests (C8/R9) — coop.py's grouping/rail-query logic, plus
the app.py integration points that read it (feed's group_id/group_size, clip_
detail's coop list). Synthetic multi-user fixtures throughout (per the plan:
"only one user has real clips" on the live corpus, so these cases can only be
proven synthetically). Same no-TestClient style as test_app.py — route
functions called directly against an in-memory StaticPool engine.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from conftest import not_none
from fastapi import BackgroundTasks
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend import app as app_module
from squadcam_backend import audio_offset
from squadcam_backend.app import clip_detail, feed
from squadcam_backend.config import Settings
from squadcam_backend.coop import (
    link_coop_group,
    moment_groups,
    reconcile_coop_groups,
    relink_after_trim,
    same_moment_clips,
)
from squadcam_backend.models import (
    Clip,
    ClipStatus,
    CoopGroup,
    Game,
    TimeSource,
    User,
    utcnow,
)

BASE = datetime(2026, 8, 22, 20, 0, 0, tzinfo=UTC)


@pytest.fixture
def coop_db(monkeypatch):
    """Two games, three owners. Callers add clips via `make_clip` and must
    `s.commit()` themselves (kept as a raw Session, not pre-populated) since
    every test wants a different constellation of clips.
    """
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        devon = User(gamertag="WolfRunner", real_name="Devon",
                     tz="America/Los_Angeles", resilio_folder="Devon")
        casey = User(gamertag="Atlas", real_name="Casey",
                     tz="America/Los_Angeles", resilio_folder="atlas")
        robin = User(gamertag="Robin", real_name="Robin",
                     tz="America/Los_Angeles", resilio_folder="robin")
        bf6 = Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"])
        peak = Game(name="PEAK", aliases=["PEAK"])
        s.add_all([devon, casey, robin, bf6, peak])
        s.commit()
        s.refresh(devon)
        s.refresh(casey)
        s.refresh(robin)
        s.refresh(bf6)
        s.refresh(peak)
        ids = {
            "devon": devon.id, "casey": casey.id, "robin": robin.id,
            "bf6": bf6.id, "peak": peak.id,
        }
    monkeypatch.setattr(app_module, "engine", engine)
    return engine, ids


def _clip(
    owner_id: int,
    game_id: int | None,
    offset_s: float,
    n: int,
    time_source: TimeSource | None = TimeSource.FILENAME,
    status: ClipStatus = ClipStatus.READY,
    duration_s: float | None = 60.0,
) -> Clip:
    """`offset_s` is the clip's capture (save/END) instant relative to BASE, so
    its real-world span is `[offset_s - duration_s, offset_s]`. The default
    60s duration is generous enough that the small-offset pairs most tests use
    (e.g. 0 and 50) genuinely overlap; tests that probe the overlap boundary
    itself pin `duration_s` explicitly so they don't ride on this default.
    """
    return Clip(
        owner_user_id=owner_id,
        game_id=game_id,
        original_filename=f"clip-{n}.mp4",
        original_path=f"/drop/x/clip-{n}.mp4",
        status=status,
        published_at=utcnow() if status == ClipStatus.READY else None,
        time_source=time_source,
        duration_s=duration_s,
        capture_time_utc=BASE + timedelta(seconds=offset_s),
    )


def _add(engine, *clips: Clip) -> list[int]:
    with Session(engine) as s:
        s.add_all(clips)
        s.commit()
        for c in clips:
            s.refresh(c)
        return [not_none(c.id) for c in clips]


# --- moment_groups ---------------------------------------------------------


def test_overlap_chain_forms_one_group_of_three(coop_db):
    # A continuous chain: spans A[-30,0], B[-5,25], C[20,50] (dur 30 each).
    # A–B overlap and B–C overlap, but A–C are 20s apart (> the 2s tolerance) —
    # transitive closure still makes all three one group.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=30)
    b = _clip(ids["casey"], ids["bf6"], 25, 2, duration_s=30)
    c = _clip(ids["robin"], ids["bf6"], 50, 3, duration_s=30)
    a_id, b_id, c_id = _add(engine, a, b, c)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    groups = moment_groups(clips)

    assert len(groups) == 1
    group_id, members = next(iter(groups.items()))
    assert group_id == min(a_id, b_id, c_id)
    assert [m.id for m in members] == [a_id, b_id, c_id]  # ordered by capture time


def test_chain_ends_that_do_not_overlap_are_only_joined_transitively(coop_db):
    # Same chain, but drop the middle clip: A[-30,0] and C[20,50] alone have a
    # 20s gap and must NOT group without the connecting B.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=30)
    c = _clip(ids["robin"], ids["bf6"], 50, 3, duration_s=30)
    _add(engine, a, c)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    assert moment_groups(clips) == {}


def test_overlapping_spans_group(coop_db):
    # A[-30,0] and B[-25,5] overlap by 5s — a plain, unambiguous match.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=30)
    b = _clip(ids["casey"], ids["bf6"], 5, 2, duration_s=30)
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    groups = moment_groups(clips)

    assert len(groups) == 1
    assert {m.id for m in next(iter(groups.values()))} == {a_id, b_id}


def test_containment_groups(coop_db):
    # One span fully inside the other — B[10,30] sits entirely within A[5,50].
    # This is the shape of the real live 240/241 pair (a 20s clip nested in a
    # 45s clip).
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 50, 1, duration_s=45)  # [5, 50]
    b = _clip(ids["casey"], ids["bf6"], 30, 2, duration_s=20)  # [10, 30], inside A
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    groups = moment_groups(clips)
    assert len(groups) == 1
    assert {m.id for m in next(iter(groups.values()))} == {a_id, b_id}


def test_gap_equal_to_tolerance_groups_boundary_is_inclusive(coop_db):
    # A[-30,0], B[2,32] — a 2s gap, exactly the default tolerance. This is the
    # only case that distinguishes an inclusive `<=` from a strict `<`.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=30)
    b = _clip(ids["casey"], ids["bf6"], 32, 2, duration_s=30)
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    groups = moment_groups(clips)
    assert len(groups) == 1
    assert {m.id for m in next(iter(groups.values()))} == {a_id, b_id}


def test_gap_just_beyond_tolerance_does_not_group(coop_db):
    # A[-30,0], B[3,33] — a 3s gap, just past the 2s tolerance.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=30)
    b = _clip(ids["casey"], ids["bf6"], 33, 2, duration_s=30)
    _add(engine, a, b)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    assert moment_groups(clips) == {}


def test_close_but_non_overlapping_pair_does_not_group(coop_db):
    # Regression for the reported clip=262 bug: two clips ~95s apart (261 ends,
    # 262 starts 95s later) were grouped by the old ±120s proximity rule but do
    # not overlap, so the sophisticated composed view had nothing to compose.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=45)
    b = _clip(ids["casey"], ids["bf6"], 116, 2, duration_s=20)  # span [96, 116]
    _add(engine, a, b)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    assert moment_groups(clips) == {}


def test_missing_duration_degrades_to_point_and_only_matches_a_covering_span(coop_db):
    # A clip with no duration_s is a zero-length point at its capture instant.
    # It groups only with a partner whose span actually covers that instant.
    engine, ids = coop_db
    point = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=None)  # point at t=0
    covers = _clip(ids["casey"], ids["bf6"], 20, 2, duration_s=30)  # span [-10, 20]
    misses = _clip(ids["robin"], ids["bf6"], 40, 3, duration_s=10)  # span [30, 40]
    p_id, cov_id, _miss_id = _add(engine, point, covers, misses)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    groups = moment_groups(clips)
    assert len(groups) == 1
    assert {m.id for m in next(iter(groups.values()))} == {p_id, cov_id}


def test_same_owner_overlapping_pair_is_not_grouped(coop_db):
    # The owner guard, not the interval test, is what excludes this — these two
    # spans (dur 60 at 0 and 20) clearly overlap.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["devon"], ids["bf6"], 20, 2)
    _add(engine, a, b)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    assert moment_groups(clips) == {}


def test_different_game_pair_is_not_grouped(coop_db):
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["peak"], 10, 2)
    _add(engine, a, b)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    assert moment_groups(clips) == {}


@pytest.mark.parametrize("time_source", [TimeSource.CONTAINER, TimeSource.MTIME, None])
def test_non_filename_time_source_is_excluded(coop_db, time_source):
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, time_source=time_source)
    b = _clip(ids["casey"], ids["bf6"], 10, 2)  # the other clip is a normal FILENAME match
    _add(engine, a, b)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    assert moment_groups(clips) == {}


def test_non_ready_clip_is_excluded(coop_db):
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, status=ClipStatus.PROCESSING)
    b = _clip(ids["casey"], ids["bf6"], 10, 2)
    _add(engine, a, b)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())
    assert moment_groups(clips) == {}


# --- same_moment_clips (detail rail query) ----------------------------------


def test_same_moment_clips_returns_matches_ordered_by_capture_time(coop_db):
    # Overlap chain b[-30,0] a[0,30] c[30,60] (dur 30) — b before a before c.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 30, 1, duration_s=30)
    b = _clip(ids["casey"], ids["bf6"], 0, 2, duration_s=30)
    c = _clip(ids["robin"], ids["bf6"], 60, 3, duration_s=30)
    a_id, b_id, c_id = _add(engine, a, b, c)

    with Session(engine) as s:
        clip = not_none(s.get(Clip, a_id))
        matches = same_moment_clips(s, clip)

    assert [m.id for m in matches] == [b_id, c_id]


def test_same_moment_clips_returns_the_full_transitive_chain_not_just_pairwise_matches(coop_db):
    # Peer review finding: a naive pairwise-only query from a(t=0) would find
    # only b and miss c, because a[-30,0] and c[20,50] don't themselves overlap
    # (a 20s gap) — but a-b-c is one transitive group (a-b and b-c each overlap),
    # so same_moment_clips(a) must surface c too, the same way moment_groups does.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=30)
    b = _clip(ids["casey"], ids["bf6"], 25, 2, duration_s=30)
    c = _clip(ids["robin"], ids["bf6"], 50, 3, duration_s=30)
    a_id, b_id, c_id = _add(engine, a, b, c)

    with Session(engine) as s:
        clip = not_none(s.get(Clip, a_id))
        matches = same_moment_clips(s, clip)

    assert [m.id for m in matches] == [b_id, c_id]


def test_clip_detail_coop_offsets_for_a_transitive_chain_member(coop_db):
    # Same chain as above, checked through the API-shaped coop list: the offset
    # for the far chain member (c) must still be correct even though a and c
    # don't themselves overlap. offset_s stays the raw capture-time delta.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=30)
    b = _clip(ids["casey"], ids["bf6"], 25, 2, duration_s=30)
    c = _clip(ids["robin"], ids["bf6"], 50, 3, duration_s=30)
    a_id, b_id, c_id = _add(engine, a, b, c)

    coop = clip_detail(a_id)["coop"]

    by_id = {x["id"]: x for x in coop}
    assert set(by_id) == {b_id, c_id}
    assert by_id[b_id]["offset_s"] == 25.0
    assert by_id[c_id]["offset_s"] == 50.0


def test_update_clip_response_carries_group_id_and_group_size(coop_db):
    # Peer review finding: applyClipUpdate (frontend) replaces the whole clip
    # wholesale from PATCH's response — if that response omitted group_id/
    # group_size, saving an edit would silently wipe the feed's angles badge.
    from squadcam_backend.app import ClipUpdate, update_clip

    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        owner = not_none(s.get(User, ids["devon"]))
        result = update_clip(a_id, ClipUpdate(title="Renamed"), BackgroundTasks(), user=owner)

    assert result["group_id"] == min(a_id, b_id)
    assert result["group_size"] == 2
    assert {c["id"] for c in result["coop"]} == {b_id}


# --- env-tunable window -----------------------------------------------------


def test_overlap_tolerance_is_env_tunable(coop_db):
    # A[-30,0] and B[5,35] — a 5s gap between spans. The default 2s tolerance
    # excludes them; a custom 6s tolerance bridges the gap.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=30)
    b = _clip(ids["casey"], ids["bf6"], 35, 2, duration_s=30)
    _add(engine, a, b)

    with Session(engine) as s:
        clips = list(s.exec(select(Clip)).all())

    assert moment_groups(clips) == {}  # default tolerance (2s) excludes the 5s gap
    wide = moment_groups(clips, settings=Settings(coop_overlap_tolerance_s=6))
    assert len(wide) == 1  # a custom 6s tolerance includes it


# --- app.py integration: feed group_id/group_size, clip_detail coop --------


def test_feed_reports_group_id_and_group_size_for_a_grouped_clip(coop_db):
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a_id, b_id = _add(engine, a, b)

    items = {c["id"]: c for c in feed()}
    assert items[a_id]["group_id"] == items[b_id]["group_id"] == min(a_id, b_id)
    assert items[a_id]["group_size"] == items[b_id]["group_size"] == 2


def test_feed_reports_null_group_and_size_one_for_an_ungrouped_clip(coop_db):
    engine, ids = coop_db
    (solo_id,) = _add(engine, _clip(ids["devon"], ids["bf6"], 0, 1))

    item = feed()[0]
    assert item["id"] == solo_id
    assert item["group_id"] is None
    assert item["group_size"] == 1


def test_clip_detail_coop_list_has_correctly_signed_offsets(coop_db):
    engine, ids = coop_db
    # x is the "center" clip at t=30; y (t=0) is 30s *before* it (negative
    # offset), z (t=60) is 30s *after* it (positive offset). Overlap chain
    # y[-30,0] x[0,30] z[30,60] (dur 30).
    x = _clip(ids["devon"], ids["bf6"], 30, 1, duration_s=30)
    y = _clip(ids["casey"], ids["bf6"], 0, 2, duration_s=30)
    z = _clip(ids["robin"], ids["bf6"], 60, 3, duration_s=30)
    x_id, y_id, z_id = _add(engine, x, y, z)

    coop = clip_detail(x_id)["coop"]

    assert [c["id"] for c in coop] == [y_id, z_id]  # ordered by capture time
    by_id = {c["id"]: c for c in coop}
    assert by_id[y_id]["offset_s"] == -30.0
    assert by_id[z_id]["offset_s"] == 30.0
    assert set(by_id[y_id]) == {
        "id",
        "title",
        "display_title",
        "user",
        "offset_s",
        "duration_s",
        "rendition_url",
        "sync_offset_s",
        "thumbnail_url",
    }
    # Untitled clips store no title, so the heading is the fallback's time only.
    assert "·" not in by_id[y_id]["display_title"]
    assert by_id[y_id]["title"].startswith("Battlefield 6 · ")


def test_clip_detail_coop_list_is_empty_when_no_same_moment_clip_exists(coop_db):
    engine, ids = coop_db
    (solo_id,) = _add(engine, _clip(ids["devon"], ids["bf6"], 0, 1))

    assert clip_detail(solo_id)["coop"] == []


# --- link_coop_group (persist membership) -----------------------------------


def test_link_coop_group_no_op_for_solo_clip(coop_db):
    engine, ids = coop_db
    (solo_id,) = _add(engine, _clip(ids["devon"], ids["bf6"], 0, 1))

    with Session(engine) as s:
        clip = not_none(s.get(Clip, solo_id))
        assert link_coop_group(s, clip) is None
        s.commit()
        assert not_none(s.get(Clip, solo_id)).coop_group_id is None
        assert s.exec(select(CoopGroup)).first() is None


def test_link_coop_group_persists_pair_and_sets_fk_on_both(coop_db):
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        clip = not_none(s.get(Clip, b_id))  # completing partner is when it's knowable
        group = not_none(link_coop_group(s, clip))
        s.commit()
        assert group is not None
        group_id = group.id
        assert set(group.member_clip_ids) == {a_id, b_id}
        assert not_none(s.get(Clip, a_id)).coop_group_id == group_id
        assert not_none(s.get(Clip, b_id)).coop_group_id == group_id


def test_link_coop_group_membership_change_clears_stale_copy(coop_db):
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        group = not_none(link_coop_group(s, not_none(s.get(Clip, a_id))))
        group.title = "Old duo title"
        group.caption = "Old caption"
        from squadcam_backend.models import utcnow
        group.synthesized_at = utcnow()
        s.add(group)
        s.commit()
        group_id = group.id

    c = _clip(ids["robin"], ids["bf6"], 100, 3)
    (c_id,) = _add(engine, c)

    with Session(engine) as s:
        group = not_none(link_coop_group(s, not_none(s.get(Clip, c_id))))
        s.commit()
        assert group.id == group_id
        assert group.title is None
        assert group.caption is None
        assert group.synthesized_at is None
        assert set(group.member_clip_ids) == {a_id, b_id, c_id}
        assert not_none(s.get(Clip, c_id)).coop_group_id == group_id


def test_link_coop_group_idempotent_when_membership_unchanged(coop_db):
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        group = not_none(link_coop_group(s, not_none(s.get(Clip, a_id))))
        group.title = "Keep me"
        group.caption = "Keep caption"
        s.add(group)
        s.commit()
        group_id = group.id

    with Session(engine) as s:
        group = not_none(link_coop_group(s, not_none(s.get(Clip, b_id))))
        s.commit()
        assert group.id == group_id
        assert group.title == "Keep me"
        assert group.caption == "Keep caption"
        assert set(group.member_clip_ids) == {a_id, b_id}


def test_link_coop_group_clears_fk_on_a_member_that_leaves_the_group(coop_db):
    # Regression (verify-plan C1): when the recomputed group drops a member, its
    # stale coop_group_id must be cleared and the group's copy re-run —
    # otherwise _synthesize_coop_copy, which gathers members by that FK, would
    # pull the dropped clip into a later group that reuses the same row.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)   # [-60, 0]
    b = _clip(ids["casey"], ids["bf6"], 50, 2)  # [-10, 50], overlaps a
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        group = not_none(link_coop_group(s, not_none(s.get(Clip, a_id))))
        group.title = "Old duo title"  # pretend synthesis ran for {a, b}
        group.caption = "Old caption"
        from squadcam_backend.models import utcnow
        group.synthesized_at = utcnow()
        s.add(group)
        s.commit()
        group_id = group.id
        assert set(group.member_clip_ids) == {a_id, b_id}

    with Session(engine) as s:  # b drifts far away so it no longer overlaps a
        b = not_none(s.get(Clip, b_id))
        b.capture_time_utc = BASE + timedelta(seconds=10_000)
        s.add(b)
        s.commit()
    c = _clip(ids["robin"], ids["bf6"], 20, 3)  # [-40, 20], overlaps a
    (c_id,) = _add(engine, c)

    with Session(engine) as s:
        group = not_none(link_coop_group(s, not_none(s.get(Clip, a_id))))
        s.commit()
        assert group.id == group_id  # same row reused via a's stale FK
        assert set(group.member_clip_ids) == {a_id, c_id}
        assert not_none(s.get(Clip, b_id)).coop_group_id is None  # dropped member cleared
        assert not_none(s.get(Clip, a_id)).coop_group_id == group_id
        assert not_none(s.get(Clip, c_id)).coop_group_id == group_id
        # Stale copy invalidated so synthesis re-runs for the new membership.
        assert group.title is None and group.synthesized_at is None
        # The FK-based member query _synthesize_coop_copy uses no longer sees b.
        fk_members = set(s.exec(select(Clip.id).where(Clip.coop_group_id == group_id)).all())
        assert fk_members == {a_id, c_id}


def test_link_coop_group_disbands_group_and_clears_copy_when_a_clip_goes_solo(coop_db):
    # Regression (verify-plan C1): a clip with no overlapping partner left must
    # lose its stored coop_group_id when re-linked (solo-detach), the group's
    # stale copy must be dropped, and a leftover lone member must be disbanded
    # too rather than stranded pointing at a size-1 row.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        group = not_none(link_coop_group(s, not_none(s.get(Clip, a_id))))
        group.title = "Duo title"
        from squadcam_backend.models import utcnow
        group.synthesized_at = utcnow()
        s.add(group)
        s.commit()
        group_id = group.id
        assert not_none(s.get(Clip, a_id)).coop_group_id is not None

    with Session(engine) as s:  # b drifts away → a is now solo
        b = not_none(s.get(Clip, b_id))
        b.capture_time_utc = BASE + timedelta(seconds=10_000)
        s.add(b)
        s.commit()

    with Session(engine) as s:
        assert link_coop_group(s, not_none(s.get(Clip, a_id))) is None
        s.commit()
        assert not_none(s.get(Clip, a_id)).coop_group_id is None  # solo-detach cleared it
        assert not_none(s.get(Clip, b_id)).coop_group_id is None  # lone survivor disbanded
        # The emptied row is deleted outright (nothing points at it any more),
        # which takes its stale copy with it.
        assert s.get(CoopGroup, group_id) is None


def test_detach_resets_audio_sync_offset_but_keeps_manual(coop_db):
    # A member leaving a group loses its AUDIO-derived (group-relative) offset,
    # but a MANUAL nudge is the user's and survives.
    engine, ids = coop_db
    from squadcam_backend.models import utcnow
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        link_coop_group(s, not_none(s.get(Clip, a_id)))
        a = not_none(s.get(Clip, a_id))
        a.sync_offset_s, a.sync_offset_source, a.sync_offset_at = 12.5, "AUDIO", utcnow()
        b = not_none(s.get(Clip, b_id))
        b.sync_offset_s, b.sync_offset_source, b.sync_offset_at = 7.0, "MANUAL", utcnow()
        s.add(a)
        s.add(b)
        s.commit()

    with Session(engine) as s:  # a drifts away → both go solo, group disbands
        a = not_none(s.get(Clip, a_id))
        a.capture_time_utc = BASE + timedelta(seconds=10_000)
        s.add(a)
        s.commit()

    with Session(engine) as s:
        link_coop_group(s, not_none(s.get(Clip, b_id)))  # b now solo → detach
        s.commit()
        b = not_none(s.get(Clip, b_id))
        assert b.sync_offset_source == "MANUAL" and b.sync_offset_s == 7.0  # kept


def _linked_trio(coop_db) -> tuple[int, int, int, int]:
    """Three overlapping angles — spans [-60,0], [-40,20], [-20,40] — linked
    into one group. The earliest start (a) is the group anchor, so a and its
    stored-offset-free state stand in for the "offset 0" member.
    Returns (a_id, b_id, c_id, group_id).
    """
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 20, 2)
    c = _clip(ids["robin"], ids["bf6"], 40, 3)
    a_id, b_id, c_id = _add(engine, a, b, c)
    with Session(engine) as s:
        group = not_none(link_coop_group(s, not_none(s.get(Clip, a_id))))
        s.commit()
        assert set(group.member_clip_ids) == {a_id, b_id, c_id}
        return a_id, b_id, c_id, not_none(group.id)


def _stamp_offset(engine, clip_id: int, offset_s: float, source: str) -> datetime:
    with Session(engine) as s:
        c = not_none(s.get(Clip, clip_id))
        c.sync_offset_s, c.sync_offset_source, c.sync_offset_at = offset_s, source, utcnow()
        s.add(c)
        s.commit()
        return c.sync_offset_at


def _drift_away(engine, clip_id: int) -> None:
    """Push a clip 10_000s out so it no longer overlaps anything in its group."""
    with Session(engine) as s:
        c = not_none(s.get(Clip, clip_id))
        c.capture_time_utc = BASE + timedelta(seconds=10_000)
        s.add(c)
        s.commit()


def test_detach_deletes_the_emptied_group_row(coop_db):
    # Gap: the <2-members branch cleared every FK but left the row behind, so an
    # empty group could still be re-found by id and re-adopted.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a_id, b_id = _add(engine, a, b)
    with Session(engine) as s:
        group_id = not_none(link_coop_group(s, not_none(s.get(Clip, a_id)))).id
        s.commit()

    _drift_away(engine, b_id)
    with Session(engine) as s:
        assert link_coop_group(s, not_none(s.get(Clip, b_id))) is None  # b solo -> detach
        s.commit()
        assert not_none(s.get(Clip, a_id)).coop_group_id is None  # lone survivor freed
        assert not_none(s.get(Clip, b_id)).coop_group_id is None
        assert s.get(CoopGroup, group_id) is None
        assert s.exec(select(CoopGroup)).all() == []


def test_detaching_the_anchor_rebases_surviving_audio_offsets(coop_db):
    # The departed member held the timeline's 0; without a re-base the survivors
    # (+1.5, +3.0, served verbatim by app._timeline_offset_s) would open the
    # synced player on 1.5s of dead space.
    engine, _ids = coop_db
    a_id, b_id, c_id, group_id = _linked_trio(coop_db)
    _stamp_offset(engine, b_id, 1.5, "AUDIO")
    _stamp_offset(engine, c_id, 3.0, "AUDIO")

    _drift_away(engine, a_id)
    with Session(engine) as s:
        assert link_coop_group(s, not_none(s.get(Clip, a_id))) is None
        s.commit()
        b, c = not_none(s.get(Clip, b_id)), not_none(s.get(Clip, c_id))
        assert (b.sync_offset_s, b.sync_offset_source) == (0.0, "AUDIO")  # new anchor
        assert (c.sync_offset_s, c.sync_offset_source) == (1.5, "AUDIO")  # gap preserved
        group = not_none(s.get(CoopGroup, group_id))
        assert group is not None and set(group.member_clip_ids) == {b_id, c_id}


def test_detaching_the_anchor_leaves_a_manual_survivor_and_its_siblings_alone(coop_db):
    # MANUAL wins: the user's nudge is never re-based, and shifting only its
    # AUDIO sibling would misalign the pair — so the whole group is left as is.
    engine, _ids = coop_db
    a_id, b_id, c_id, _group_id = _linked_trio(coop_db)
    b_at = _stamp_offset(engine, b_id, 2.0, "MANUAL")
    c_at = _stamp_offset(engine, c_id, 3.0, "AUDIO")

    _drift_away(engine, a_id)
    with Session(engine) as s:
        assert link_coop_group(s, not_none(s.get(Clip, a_id))) is None
        s.commit()
        b, c = not_none(s.get(Clip, b_id)), not_none(s.get(Clip, c_id))
        assert (b.sync_offset_s, b.sync_offset_source, b.sync_offset_at) == (2.0, "MANUAL", b_at)
        assert (c.sync_offset_s, c.sync_offset_source, c.sync_offset_at) == (3.0, "AUDIO", c_at)


def test_detaching_a_non_anchor_member_leaves_survivor_offsets_untouched(coop_db):
    # A healthy group must not be disturbed: the anchor stays, so the surviving
    # offsets already have their 0 and the re-base is a no-op.
    engine, _ids = coop_db
    a_id, b_id, c_id, group_id = _linked_trio(coop_db)
    b_at = _stamp_offset(engine, b_id, 1.5, "AUDIO")
    _stamp_offset(engine, c_id, 3.0, "AUDIO")

    _drift_away(engine, c_id)
    with Session(engine) as s:
        assert link_coop_group(s, not_none(s.get(Clip, c_id))) is None
        s.commit()
        a, b, c = not_none(s.get(Clip, a_id)), not_none(s.get(Clip, b_id)), not_none(s.get(Clip, c_id))
        assert a.sync_offset_s is None and a.sync_offset_source is None  # still the anchor
        assert (b.sync_offset_s, b.sync_offset_source, b.sync_offset_at) == (1.5, "AUDIO", b_at)
        assert c.sync_offset_source is None  # departing member's AUDIO value reset
        group = not_none(s.get(CoopGroup, group_id))
        assert group is not None and set(group.member_clip_ids) == {a_id, b_id}


# --- relink_after_trim (clip-reanalyze 5.7): re-measure, never shift ----------


@pytest.fixture
def measured(monkeypatch):
    """compute_sync_offset stand-in: records (anchor, member) filename pairs and
    answers a fixed 7.0s, so a stored 7.0 means "re-measured by the relink"."""
    calls: list[tuple[str, str]] = []

    def _fake(anchor_src, other_src, *, diag=None):
        calls.append((anchor_src.name, other_src.name))
        if diag is not None:
            diag["outcome"] = "audio"
            diag["sharpness"] = 12.0
        return 7.0, 12.0

    monkeypatch.setattr(audio_offset, "compute_sync_offset", _fake)
    return calls


def _row(s: Session, clip_id: int) -> Clip:
    clip = s.get(Clip, clip_id)
    assert clip is not None
    return clip


def _linked_pair(coop_db) -> tuple[int, int, int]:
    """a [-60,0] (the anchor) and b [-40,20], linked. Returns (a_id, b_id, group_id)."""
    engine, ids = coop_db
    a_id, b_id = _add(
        engine, _clip(ids["devon"], ids["bf6"], 0, 1), _clip(ids["casey"], ids["bf6"], 20, 2)
    )
    with Session(engine) as s:
        group = link_coop_group(s, _row(s, a_id))
        s.commit()
        assert group is not None and group.id is not None
        return a_id, b_id, group.id


def _trim(engine, clip_id: int, *, start_cut: float = 0.0, end_cut: float = 0.0) -> None:
    """What the trim's rebuild commit does to the row: a start cut shortens the
    clip (its END instant stays), an end cut also moves the END instant earlier."""
    with Session(engine) as s:
        c = _row(s, clip_id)
        assert c.duration_s is not None and c.capture_time_utc is not None
        c.duration_s -= start_cut + end_cut
        c.capture_time_utc -= timedelta(seconds=end_cut)
        s.add(c)
        s.commit()


def _relink(engine, clip_id: int, start_cut: float) -> None:
    with Session(engine) as s:
        relink_after_trim(s, _row(s, clip_id), start_cut)
        s.commit()


def test_relink_after_trimming_the_anchor_start_re_anchors_on_the_partner(coop_db, measured):
    # a's start moves from -60 to -30, so b (-40) becomes the anchor. b's stale
    # AUDIO value must not survive as the new anchor's offset.
    engine, _ids = coop_db
    a_id, b_id, group_id = _linked_pair(coop_db)
    _stamp_offset(engine, b_id, 20.0, "AUDIO")
    measured.clear()

    _trim(engine, a_id, start_cut=30.0)
    _relink(engine, a_id, 30.0)

    with Session(engine) as s:
        a, b = _row(s, a_id), _row(s, b_id)
        assert b.sync_offset_s is None and b.sync_offset_source is None  # the new anchor
        assert (a.sync_offset_s, a.sync_offset_source) == (7.0, "AUDIO")
        assert a.coop_group_id == b.coop_group_id == group_id
    assert measured == [("clip-2.mp4", "clip-1.mp4")]


def test_relink_after_trimming_a_non_anchor_start_re_measures_it(coop_db, measured):
    engine, _ids = coop_db
    a_id, b_id, _group_id = _linked_pair(coop_db)
    _stamp_offset(engine, b_id, 20.0, "AUDIO")
    measured.clear()

    _trim(engine, b_id, start_cut=10.0)
    _relink(engine, b_id, 10.0)

    with Session(engine) as s:
        a, b = _row(s, a_id), _row(s, b_id)
        assert a.sync_offset_s is None  # still the anchor
        assert (b.sync_offset_s, b.sync_offset_source) == (7.0, "AUDIO")
    assert measured == [("clip-1.mp4", "clip-2.mp4")]


def test_relink_when_the_partner_had_no_stored_offset(coop_db, measured):
    # b's earlier correlation failed (no stored offset, not the anchor); after the
    # anchor's start trim b is the anchor and a is measured against it.
    engine, _ids = coop_db
    a_id, b_id, _group_id = _linked_pair(coop_db)
    with Session(engine) as s:
        assert _row(s, b_id).sync_offset_source == "AUDIO"  # the link measured it
    with Session(engine) as s:
        b = _row(s, b_id)
        b.sync_offset_s, b.sync_offset_source, b.sync_offset_at = None, None, None
        s.add(b)
        s.commit()
    measured.clear()

    _trim(engine, a_id, start_cut=30.0)
    _relink(engine, a_id, 30.0)

    with Session(engine) as s:
        a, b = _row(s, a_id), _row(s, b_id)
        assert b.sync_offset_s is None and b.sync_offset_source is None
        assert (a.sync_offset_s, a.sync_offset_source) == (7.0, "AUDIO")


def test_relink_adds_the_start_cut_to_the_trimmed_clips_manual_offset(coop_db, measured):
    engine, _ids = coop_db
    _a_id, b_id, _group_id = _linked_pair(coop_db)
    _stamp_offset(engine, b_id, 20.0, "MANUAL")
    measured.clear()

    _trim(engine, b_id, start_cut=5.0)
    _relink(engine, b_id, 5.0)

    with Session(engine) as s:
        b = _row(s, b_id)
        assert (b.sync_offset_s, b.sync_offset_source) == (25.0, "MANUAL")
    assert measured == []  # MANUAL wins: never overwritten by a measurement


def test_relink_detaches_a_pair_that_stops_overlapping_and_disbands_the_group(coop_db, measured):
    engine, ids = coop_db
    a_id, b_id = _add(
        engine,
        _clip(ids["devon"], ids["bf6"], 0, 1),  # [-60, 0]
        _clip(ids["casey"], ids["bf6"], 50, 2, duration_s=55.0),  # [-5, 50]
    )
    with Session(engine) as s:
        group = link_coop_group(s, _row(s, a_id))
        assert group is not None
        group_id = group.id
        s.commit()

    _trim(engine, a_id, end_cut=30.0)  # a keeps [-60, -30]: a 25s gap
    _relink(engine, a_id, 0.0)

    with Session(engine) as s:
        a, b = _row(s, a_id), _row(s, b_id)
        assert a.coop_group_id is None and b.coop_group_id is None
        assert b.sync_offset_source is None  # its AUDIO value meant nothing solo
        assert s.get(CoopGroup, group_id) is None


def test_relink_re_measures_the_two_survivors_of_a_three_way_group(coop_db, measured):
    engine, _ids = coop_db
    a_id, b_id, c_id, group_id = _linked_trio(coop_db)  # [-60,0] [-40,20] [-20,40]
    _stamp_offset(engine, b_id, 20.0, "AUDIO")
    _stamp_offset(engine, c_id, 40.0, "AUDIO")
    measured.clear()

    _trim(engine, a_id, end_cut=45.0)  # a keeps [-60, -45]: 5s short of b
    _relink(engine, a_id, 0.0)

    with Session(engine) as s:
        a, b, c = _row(s, a_id), _row(s, b_id), _row(s, c_id)
        assert a.coop_group_id is None
        assert b.coop_group_id == c.coop_group_id == group_id
        assert b.sync_offset_s is None  # the survivors' new anchor
        assert (c.sync_offset_s, c.sync_offset_source) == (7.0, "AUDIO")
    assert ("clip-2.mp4", "clip-3.mp4") in measured


def test_relink_re_links_every_component_when_a_bridge_trim_splits_the_group(coop_db, measured):
    # A chain a–b–c–d–e (30s spans, each overlapping the next) is one group only
    # through c. Trimming both ends of c splits it into {a, b} and {d, e}; the
    # second pair must be re-linked too, or it keeps cleared offsets and no group.
    engine, ids = coop_db
    a_id, b_id, c_id, d_id, e_id = _add(
        engine,
        _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=30),  # [-30, 0]
        _clip(ids["casey"], ids["bf6"], 25, 2, duration_s=30),  # [-5, 25]
        _clip(ids["robin"], ids["bf6"], 50, 3, duration_s=30),  # [20, 50]
        _clip(ids["devon"], ids["bf6"], 75, 4, duration_s=30),  # [45, 75]
        _clip(ids["casey"], ids["bf6"], 100, 5, duration_s=30),  # [70, 100]
    )
    with Session(engine) as s:
        group = not_none(link_coop_group(s, _row(s, a_id)))
        s.commit()
        assert set(group.member_clip_ids) == {a_id, b_id, c_id, d_id, e_id}
    measured.clear()

    _trim(engine, c_id, start_cut=10.0, end_cut=10.0)  # c keeps [30, 40]: 5s from b and d
    _relink(engine, c_id, 10.0)

    with Session(engine) as s:
        a, b, c, d, e = (_row(s, i) for i in (a_id, b_id, c_id, d_id, e_id))
        assert c.coop_group_id is None
        assert a.coop_group_id == b.coop_group_id is not None
        assert d.coop_group_id == e.coop_group_id is not None
        assert d.coop_group_id != a.coop_group_id
        assert (b.sync_offset_s, b.sync_offset_source) == (7.0, "AUDIO")
        assert (e.sync_offset_s, e.sync_offset_source) == (7.0, "AUDIO")
    assert ("clip-4.mp4", "clip-5.mp4") in measured


def test_reconcile_coop_groups_drops_a_pair_that_no_longer_overlaps(coop_db):
    # The proximity→overlap migration: a stored pair linked under the old rule
    # whose spans don't overlap must be detached by the one-shot reconcile, since
    # nothing else re-links existing rows.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=45)  # [-45, 0]
    b = _clip(ids["casey"], ids["bf6"], 5, 2, duration_s=20)  # [-15, 5], overlaps a
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        group = not_none(link_coop_group(s, not_none(s.get(Clip, a_id))))
        s.commit()
        group_id = group.id
        assert set(group.member_clip_ids) == {a_id, b_id}

    # b drifts to a 105s gap (the clip=262 shape) — a stale row under the new rule.
    with Session(engine) as s:
        b = not_none(s.get(Clip, b_id))
        b.capture_time_utc = BASE + timedelta(seconds=125)  # span [105, 125], 105s gap
        s.add(b)
        s.commit()

    with Session(engine) as s:
        detached = reconcile_coop_groups(s)
        s.commit()
        assert detached >= 1
        assert not_none(s.get(Clip, a_id)).coop_group_id is None
        assert not_none(s.get(Clip, b_id)).coop_group_id is None
        assert s.get(CoopGroup, group_id) is None  # emptied row deleted

    with Session(engine) as s:  # idempotent — a second run detaches nothing
        assert reconcile_coop_groups(s) == 0


def test_reconcile_coop_groups_leaves_a_still_overlapping_group_intact(coop_db):
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1, duration_s=45)  # [-45, 0]
    b = _clip(ids["casey"], ids["bf6"], 5, 2, duration_s=45)  # [-40, 5], overlaps a
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        link_coop_group(s, not_none(s.get(Clip, a_id)))
        s.commit()

    with Session(engine) as s:
        assert reconcile_coop_groups(s) == 0
        s.commit()
        assert not_none(s.get(Clip, a_id)).coop_group_id is not None
        assert not_none(s.get(Clip, b_id)).coop_group_id is not None


# --- maybe_synthesize_coop_copy ---------------------------------------------


def test_maybe_synthesize_skips_until_every_member_is_detection_attempted(
    coop_db, monkeypatch, tmp_path
):
    from squadcam_backend import coop as coop_module
    from squadcam_backend import detect
    from squadcam_backend.coop import maybe_synthesize_coop_copy
    from squadcam_backend.models import utcnow

    engine, ids = coop_db
    monkeypatch.setattr(coop_module, "engine", engine)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: pytest.fail("should not call VLM"))

    rendition = tmp_path / "r.mp4"
    rendition.write_bytes(b"fake")
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a.web_rendition_path = str(rendition)
    b.web_rendition_path = str(rendition)
    a_id, _b_id = _add(engine, a, b)

    with Session(engine) as s:
        link_coop_group(s, not_none(s.get(Clip, a_id)))
        not_none(s.get(Clip, a_id)).detection_attempted_at = utcnow()  # only A
        s.add(not_none(s.get(Clip, a_id)))
        s.commit()

    settings = Settings(detect_enabled=True, dgx_base_url="http://dgx.test")
    maybe_synthesize_coop_copy(a_id, settings=settings)

    with Session(engine) as s:
        group = s.exec(select(CoopGroup)).one()
        assert group.title is None


def test_maybe_synthesize_writes_title_caption_via_call_vlm(
    coop_db, monkeypatch, tmp_path
):
    from squadcam_backend import coop as coop_module
    from squadcam_backend import detect
    from squadcam_backend.coop import maybe_synthesize_coop_copy
    from squadcam_backend.models import utcnow

    engine, ids = coop_db
    monkeypatch.setattr(coop_module, "engine", engine)
    seen: dict = {}

    def _vlm(*a, **k):
        seen["component"] = k.get("component")
        return {"title": "Two angles on the rooftop", "caption": "Devon and Casey trade."}

    monkeypatch.setattr(detect, "call_vlm", _vlm)
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [])

    rendition = tmp_path / "r.mp4"
    rendition.write_bytes(b"fake")
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a.web_rendition_path = str(rendition)
    b.web_rendition_path = str(rendition)
    a.detection_json = {"title": "Rooftop snipe", "caption": "108m", "reason": "headshot",
                        "tags": ["sniper", "multi-kill"]}
    b.detection_json = {"title": "Spotting the shot", "caption": "called it", "reason": "callout",
                        "tags": ["spot", "only-in-battlefield"]}
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        link_coop_group(s, not_none(s.get(Clip, a_id)))
        for cid in (a_id, b_id):
            c = not_none(s.get(Clip, cid))
            c.detection_attempted_at = utcnow()
            s.add(c)
        s.commit()

    settings = Settings(detect_enabled=True, dgx_base_url="http://dgx.test")
    maybe_synthesize_coop_copy(b_id, settings=settings)
    assert seen["component"] == "coop"

    with Session(engine) as s:
        group = s.exec(select(CoopGroup)).one()
        assert group.title == "Two angles on the rooftop"
        assert group.caption == "Devon and Casey trade."
        assert group.synthesized_at is not None


def test_maybe_synthesize_fires_rg_warmup_before_call_vlm(coop_db, monkeypatch, tmp_path):
    # Co-op synthesis is a vision call that can run with no detection before it
    # (the owner's Post click), so it signals RG bring-up itself.
    from squadcam_backend import coop as coop_module
    from squadcam_backend import detect, rg_bringup
    from squadcam_backend.coop import maybe_synthesize_coop_copy
    from squadcam_backend.models import utcnow

    engine, ids = coop_db
    monkeypatch.setattr(coop_module, "engine", engine)
    order: list[str] = []
    monkeypatch.setattr(rg_bringup, "warmup", lambda s: order.append("warmup"))
    def _vlm(*a, **k):
        order.append("call_vlm")
        return {"title": "Two angles", "caption": ""}
    monkeypatch.setattr(detect, "call_vlm", _vlm)
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [])

    rendition = tmp_path / "r.mp4"
    rendition.write_bytes(b"fake")
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a.web_rendition_path = str(rendition)
    b.web_rendition_path = str(rendition)
    a_id, b_id = _add(engine, a, b)
    with Session(engine) as s:
        link_coop_group(s, not_none(s.get(Clip, a_id)))
        for cid in (a_id, b_id):
            c = not_none(s.get(Clip, cid))
            c.detection_attempted_at = utcnow()
            s.add(c)
        s.commit()

    maybe_synthesize_coop_copy(b_id, settings=Settings(detect_enabled=True,
                                                       dgx_base_url="http://dgx.test"))
    assert order == ["warmup", "call_vlm"]


def test_maybe_synthesize_skips_when_copy_already_present(coop_db, monkeypatch):
    from squadcam_backend import coop as coop_module
    from squadcam_backend import detect
    from squadcam_backend.coop import maybe_synthesize_coop_copy
    from squadcam_backend.models import utcnow

    engine, ids = coop_db
    monkeypatch.setattr(coop_module, "engine", engine)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: pytest.fail("should not call VLM"))

    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        group = not_none(link_coop_group(s, not_none(s.get(Clip, a_id))))
        group.title = "Already done"
        group.caption = "Keep"
        s.add(group)
        for cid in (a_id, b_id):
            c = not_none(s.get(Clip, cid))
            c.detection_attempted_at = utcnow()
            s.add(c)
        s.commit()

    settings = Settings(detect_enabled=True, dgx_base_url="http://dgx.test")
    maybe_synthesize_coop_copy(a_id, settings=settings)

    with Session(engine) as s:
        assert s.exec(select(CoopGroup)).one().title == "Already done"


def test_maybe_synthesize_vlm_failure_leaves_copy_null(coop_db, monkeypatch, tmp_path):
    from squadcam_backend import coop as coop_module
    from squadcam_backend import detect
    from squadcam_backend.coop import maybe_synthesize_coop_copy
    from squadcam_backend.models import utcnow

    engine, ids = coop_db
    monkeypatch.setattr(coop_module, "engine", engine)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: None)
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [])

    rendition = tmp_path / "r.mp4"
    rendition.write_bytes(b"fake")
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 50, 2)
    a.web_rendition_path = str(rendition)
    b.web_rendition_path = str(rendition)
    a_id, b_id = _add(engine, a, b)

    with Session(engine) as s:
        link_coop_group(s, not_none(s.get(Clip, a_id)))
        for cid in (a_id, b_id):
            c = not_none(s.get(Clip, cid))
            c.detection_attempted_at = utcnow()
            s.add(c)
        s.commit()

    settings = Settings(detect_enabled=True, dgx_base_url="http://dgx.test")
    maybe_synthesize_coop_copy(a_id, settings=settings)

    with Session(engine) as s:
        group = s.exec(select(CoopGroup)).one()
        assert group.title is None
        assert group.synthesized_at is None


def test_member_signal_block_prefers_the_stored_title_and_caption():
    # A web-edited angle title must feed group synthesis, not the stale verdict's.
    from squadcam_backend.coop import _member_signal_block

    clip = Clip(
        id=5, owner_user_id=1, original_filename="a.mp4", original_path="/a.mp4",
        title="Owner's own title", caption="owner wrote this",
        detection_json={"title": "AI title", "caption": "AI caption", "reason": "r"},
    )
    block = _member_signal_block("WolfRunner", clip)
    assert "title: Owner's own title" in block
    assert "caption: owner wrote this" in block
    assert "AI title" not in block and "AI caption" not in block


def test_member_signal_block_carries_each_members_hud_facts():
    from squadcam_backend.coop import _member_signal_block
    from squadcam_backend.hud.timeline import FACTS_ABSENCE, FACTS_HEADER

    record = {"version": 1, "events": [
        {"t": 18.0, "kind": "ribbon", "reader": "ocr", "text": "MARAUDER 6"},
    ]}
    with_hud = Clip(id=5, owner_user_id=1, original_filename="a.mp4", original_path="/a.mp4",
                    hud_events_json=record)
    block = _member_signal_block("WolfRunner", with_hud)
    assert block.startswith("### WolfRunner's angle (clip 5)")
    assert FACTS_HEADER in block and "- 18s: ribbon MARAUDER 6" in block and FACTS_ABSENCE in block
    without = Clip(id=6, owner_user_id=1, original_filename="b.mp4", original_path="/b.mp4")
    assert "HUD events" not in _member_signal_block("redfox13", without)


# --- auto-editor serve-time mapping (auto-editor 1.6) ------------------------


def _edited(engine, clip_id: int, keep_start: float, copy_duration: float) -> None:
    """Give a clip a live auto-edit copy (source-time `keep_start`)."""
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        copy = f"/media/edited/{clip_id}.mp4"
        clip.edit_json = {"version": 1, "mode": "auto", "keep_start": keep_start,
                          "keep_end": clip.duration_s, "reasons": ["previous_life"],
                          "copy_path": copy, "copy_duration_s": copy_duration}
        clip.web_rendition_path = copy
        s.add(clip)
        s.commit()


def test_an_edited_angle_serves_its_copys_duration_and_a_shifted_tile_offset(coop_db):
    # a[-60,0] and b[-50,10]: b's fallback offset is 10 s after the anchor a. b's
    # copy starts 11 s into its source, so its tile starts 21 s into the timeline.
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 10, 2)
    a_id, b_id = _add(engine, a, b)
    _edited(engine, b_id, 11.0, 49.0)

    seen_from_a = {c["id"]: c for c in clip_detail(a_id)["coop"]}[b_id]
    assert seen_from_a["sync_offset_s"] == 21.0
    assert seen_from_a["duration_s"] == 49.0
    b_detail = clip_detail(b_id)
    assert b_detail["sync_offset_s"] == 21.0
    assert b_detail["duration_s"] == 49.0
    assert b_detail["edit"]["keep_start"] == 11.0
    assert clip_detail(a_id)["sync_offset_s"] == 0.0  # the unedited anchor is unchanged
    assert clip_detail(a_id)["edit"] is None
    with Session(engine) as s:
        assert not_none(s.get(Clip, b_id)).duration_s == 60.0  # source-based for grouping


def test_a_stored_offset_on_an_edited_angle_is_served_shifted(coop_db):
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 10, 2)
    _a_id, b_id = _add(engine, a, b)
    with Session(engine) as s:
        clip = not_none(s.get(Clip, b_id))
        clip.sync_offset_s, clip.sync_offset_source = 9.5, "AUDIO"
        s.add(clip)
        s.commit()
    _edited(engine, b_id, 11.0, 49.0)
    assert clip_detail(b_id)["sync_offset_s"] == 20.5


def test_patching_the_served_offset_of_an_edited_angle_round_trips(coop_db):
    from squadcam_backend.app import ClipUpdate, update_clip

    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 10, 2)
    _a_id, b_id = _add(engine, a, b)
    _edited(engine, b_id, 11.0, 49.0)
    with Session(engine) as s:
        owner = not_none(s.get(User, ids["casey"]))
    result = update_clip(b_id, ClipUpdate(sync_offset_s=22.5), BackgroundTasks(), user=owner)

    assert result["sync_offset_s"] == 22.5
    assert clip_detail(b_id)["sync_offset_s"] == 22.5
    with Session(engine) as s:
        stored = not_none(s.get(Clip, b_id))
        assert (stored.sync_offset_s, stored.sync_offset_source) == (11.5, "MANUAL")  # source time


# --- sync_json trace record (media-failure-trace Phase 4) ---------------------


def test_apply_audio_sync_offsets_records_audio_outcome_in_sync_json(coop_db, monkeypatch):
    engine, ids = coop_db
    a_id, b_id = _add(
        engine, _clip(ids["devon"], ids["bf6"], 0, 1), _clip(ids["casey"], ids["bf6"], 20, 2)
    )

    def _fake(anchor_src, other_src, *, diag=None):
        if diag is not None:
            diag.update(outcome="audio", sharpness=14.5, min_xcorr=8.0, max_lag_s=46.0)
        return 7.25, 14.5

    monkeypatch.setattr(audio_offset, "compute_sync_offset", _fake)
    with Session(engine) as s:
        link_coop_group(s, _row(s, a_id))
        s.commit()
        a, b = _row(s, a_id), _row(s, b_id)
        assert a.sync_json is None  # anchor is not measured against itself
        assert b.sync_json is not None
        assert b.sync_json["version"] == 1
        assert b.sync_json["anchor_clip_id"] == a_id
        assert b.sync_json["outcome"] == "audio"
        assert b.sync_json["sharpness"] == 14.5
        assert b.sync_json["min_xcorr"] == 8.0
        assert b.sync_json["max_lag_s"] == 46.0
        assert b.sync_json["at"]


def test_apply_audio_sync_offsets_records_below_gate_outcome_in_sync_json(
    coop_db, monkeypatch, tmp_path
):
    engine, ids = coop_db
    f1, f2 = tmp_path / "a.mp4", tmp_path / "b.mp4"
    f1.write_bytes(b"a")
    f2.write_bytes(b"b")
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 20, 2)
    a.original_path, b.original_path = str(f1), str(f2)
    a_id, b_id = _add(engine, a, b)

    rng = np.random.default_rng(42)
    tracks = {
        str(f1): [rng.standard_normal(16000, dtype=np.float32)],
        str(f2): [rng.standard_normal(16000, dtype=np.float32)],
    }
    monkeypatch.setattr(audio_offset, "_extract_audio_tracks", lambda p, *a, **k: (tracks[str(p)], []))

    with Session(engine) as s:
        link_coop_group(s, _row(s, a_id))
        s.commit()
        b_row = _row(s, b_id)
        assert b_row.sync_offset_source is None
        assert b_row.sync_json is not None
        assert b_row.sync_json["version"] == 1
        assert b_row.sync_json["anchor_clip_id"] == a_id
        assert b_row.sync_json["outcome"] == "below_gate"
        assert 0.0 < b_row.sync_json["sharpness"] < 8.0
        assert b_row.sync_json["min_xcorr"] == audio_offset.DEFAULT_MIN_XCORR
        assert b_row.sync_json["max_lag_s"] == audio_offset.DEFAULT_MAX_LAG_S


def test_apply_audio_sync_offsets_records_error_outcome_in_sync_json(coop_db, monkeypatch):
    engine, ids = coop_db
    a_id, b_id = _add(
        engine, _clip(ids["devon"], ids["bf6"], 0, 1), _clip(ids["casey"], ids["bf6"], 20, 2)
    )

    def _boom(anchor_src, other_src, *, diag=None):
        raise RuntimeError("fft exploded")

    monkeypatch.setattr(audio_offset, "compute_sync_offset", _boom)
    with Session(engine) as s:
        link_coop_group(s, _row(s, a_id))
        s.commit()
        b_row = _row(s, b_id)
        assert b_row.sync_offset_source is None
        assert b_row.sync_json is not None
        assert b_row.sync_json["outcome"] == "error"
        assert b_row.sync_json["anchor_clip_id"] == a_id
        assert b_row.sync_json["detail"]["type"] == "RuntimeError"
        assert "fft exploded" in b_row.sync_json["detail"]["message"]


def test_apply_audio_sync_offsets_defaults_missing_outcome_to_error_and_reset_clears_sync_json(
    coop_db, monkeypatch
):
    engine, ids = coop_db
    a_id, b_id = _add(
        engine, _clip(ids["devon"], ids["bf6"], 0, 1), _clip(ids["casey"], ids["bf6"], 20, 2)
    )
    # A stub or bug returning None without populating diag["outcome"] records "error",
    # not a misleading "below_gate".
    monkeypatch.setattr(audio_offset, "compute_sync_offset", lambda *a, **k: None)
    with Session(engine) as s:
        link_coop_group(s, _row(s, a_id))
        s.commit()
        b_row = _row(s, b_id)
        assert b_row.sync_json is not None
        assert b_row.sync_json["outcome"] == "error"
        assert b_row.sync_offset_source is None
        # Detaching a member whose sync attempt failed (source is None) still clears sync_json.
        b_row.capture_time_utc = BASE + timedelta(hours=3)
        s.add(b_row)
        s.commit()
        relink_after_trim(s, b_row, 0.0)
        s.commit()
        detached = _row(s, b_id)
        assert detached.sync_offset_source is None
        assert detached.sync_json is None

    # Reset b back to group window
    with Session(engine) as s:
        b_row = _row(s, b_id)
        b_row.capture_time_utc = BASE + timedelta(seconds=20)
        s.add(b_row)
        s.commit()

    # Once AUDIO-synced, detaching the member clears `sync_json` alongside `sync_offset_s`.
    monkeypatch.setattr(
        audio_offset,
        "compute_sync_offset",
        lambda *a, diag=None, **k: (
            diag.update(outcome="audio", sharpness=12.0) if diag is not None else None
        )
        or (5.0, 12.0),
    )
    with Session(engine) as s:
        link_coop_group(s, _row(s, a_id))
        s.commit()
        b_row = _row(s, b_id)
        assert b_row.sync_offset_source == "AUDIO"
        assert b_row.sync_json is not None
        # Move `b` far away in time so `relink_after_trim` detaches it from the group.
        b_row.capture_time_utc = BASE + timedelta(hours=3)
        s.add(b_row)
        s.commit()
        relink_after_trim(s, b_row, 0.0)
        s.commit()
        detached = _row(s, b_id)
        assert detached.sync_offset_source is None
        assert detached.sync_json is None


def test_apply_audio_sync_offsets_records_extract_failed_and_source_missing_outcomes(
    coop_db, monkeypatch, tmp_path
):
    engine, ids = coop_db
    f1, f2 = tmp_path / "a.mp4", tmp_path / "b.mp4"
    f1.write_bytes(b"a")
    f2.write_bytes(b"b")
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 20, 2)
    a.original_path, b.original_path = str(f1), str(f2)
    a_id, b_id = _add(engine, a, b)

    # 1) Extraction failed: streams exist but ffmpeg failed extraction
    monkeypatch.setattr(
        audio_offset,
        "_extract_audio_tracks",
        lambda p, *a, **k: ([], [{"type": "CalledProcessError", "returncode": 1, "stderr": "boom"}]),
    )
    with Session(engine) as s:
        link_coop_group(s, _row(s, a_id))
        s.commit()
        b_row = _row(s, b_id)
        assert b_row.sync_json is not None
        assert b_row.sync_json["outcome"] == "extract_failed"
        assert b_row.sync_json["detail"]["returncode"] == 1
        assert b_row.sync_json["failed_tracks"] == 1

    # 2) Source missing: one file doesn't exist on disk
    f2.unlink()
    with Session(engine) as s:
        link_coop_group(s, _row(s, a_id))
        s.commit()
        b_row = _row(s, b_id)
        assert b_row.sync_json is not None
        assert b_row.sync_json["outcome"] == "source_missing"


def test_apply_audio_sync_offsets_skips_manual_member_and_writes_no_sync_json(
    coop_db, monkeypatch
):
    engine, ids = coop_db
    a = _clip(ids["devon"], ids["bf6"], 0, 1)
    b = _clip(ids["casey"], ids["bf6"], 20, 2)
    b.sync_offset_s = 4.0
    b.sync_offset_source = "MANUAL"
    a_id, b_id = _add(engine, a, b)

    monkeypatch.setattr(
        audio_offset,
        "compute_sync_offset",
        lambda *a, **k: pytest.fail("MANUAL member must not call compute_sync_offset"),
    )
    with Session(engine) as s:
        link_coop_group(s, _row(s, a_id))
        s.commit()
        b_row = _row(s, b_id)
        assert b_row.sync_json is None
        assert b_row.sync_offset_source == "MANUAL" and b_row.sync_offset_s == 4.0


def test_extract_audio_tracks_failures_with_mocked_subprocess(monkeypatch, tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"data")

    monkeypatch.setattr(audio_offset, "_probe_audio_stream_count", lambda p, *a, **k: 3)

    call_count = 0

    def _mock_run(cmd, *a, **k):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=120)
        elif call_count == 2:
            return subprocess.CompletedProcess(
                args=cmd, returncode=1, stdout=b"", stderr=b"codec error\n"
            )
        else:
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", _mock_run)

    tracks, failures = audio_offset._extract_audio_tracks(clip)
    assert len(tracks) == 0
    assert len(failures) == 3
    assert failures[0]["type"] == "TimeoutExpired"
    assert failures[1]["returncode"] == 1
    assert "codec error" in failures[1]["stderr"]
    assert failures[2] == {"reason": "empty_output"}


def test_compute_sync_offset_per_side_classification(monkeypatch, tmp_path):
    f1 = tmp_path / "anchor.mp4"
    f2 = tmp_path / "other.mp4"
    f1.write_bytes(b"anchor")
    f2.write_bytes(b"other")

    good_track = np.ones(16000, dtype=np.float32)

    def _mock_extract(path, *a, **k):
        if path == f1:
            return [], []
        return [good_track], [{"type": "CalledProcessError", "returncode": 1, "stderr": "boom"}]

    monkeypatch.setattr(audio_offset, "_extract_audio_tracks", _mock_extract)

    diag: dict = {}
    res = audio_offset.compute_sync_offset(f1, f2, diag=diag)
    assert res is None
    assert diag["outcome"] == "no_tracks"
    assert "detail" not in diag
    assert "failed_tracks" not in diag


def test_compute_sync_offset_records_probe_failed(monkeypatch, tmp_path):
    f1 = tmp_path / "anchor.mp4"
    f2 = tmp_path / "other.mp4"
    f1.write_bytes(b"anchor")
    f2.write_bytes(b"other")

    def _mock_run(cmd, *a, **k):
        if "ffprobe" in cmd[0]:
            return subprocess.CompletedProcess(
                args=cmd, returncode=1, stdout="", stderr="ffprobe: invalid data\n"
            )
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"", stderr="")

    monkeypatch.setattr(subprocess, "run", _mock_run)

    diag: dict = {}
    res = audio_offset.compute_sync_offset(f1, f2, diag=diag)
    assert res is None
    assert diag["outcome"] == "probe_failed"
    assert diag["detail"]["returncode"] == 1
    assert "ffprobe: invalid data" in diag["detail"]["stderr"]


def test_compute_sync_offset_records_no_tracks_outcome(monkeypatch, tmp_path):
    f1 = tmp_path / "anchor.mp4"
    f2 = tmp_path / "other.mp4"
    f1.write_bytes(b"anchor")
    f2.write_bytes(b"other")

    def _mock_run(cmd, *a, **k):
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _mock_run)

    diag: dict = {}
    res = audio_offset.compute_sync_offset(f1, f2, diag=diag)
    assert res is None
    assert diag["outcome"] == "no_tracks"
    assert "detail" not in diag
    assert "failed_tracks" not in diag
