"""Backfill-rendition-audio tests (rendition-audio-loudness) — the candidate
predicate, which is the whole idempotence story, plus `main()`'s write path.

`audio_mix_json IS NULL` is the only signal that separates a new loudness-matched
mix from an old fixed-weight one (an ffprobe track count cannot tell them apart),
so a clip that has been re-encoded — degraded modes included — must never come
back on a second run. Covers: the predicate selects only un-mixed READY clips;
a processed clip drops out; non-READY clips are never selected; --days filters by
capture time; --repair-thumbnails selects only the posters a re-encode actually
reverted; --clip-ids overrides every scope filter but not READY; and `main()`
records the mix per clip while a clip that raises is skipped without taking the
rest of the run with it.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import not_none
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from squadcam_backend import backfill_rendition_audio
from squadcam_backend.backfill_rendition_audio import candidate_clips
from squadcam_backend.config import Settings
from squadcam_backend.models import Clip, ClipStatus, User
from squadcam_backend.process import ProcessResult


def _make_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine


def _add_clip(session: Session, owner: User, **kwargs) -> Clip:
    clip = Clip(
        owner_user_id=not_none(owner.id),
        original_filename="Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4",
        original_path=kwargs.pop("original_path", "/drop/Devon/clip.mp4"),
        status=kwargs.pop("status", ClipStatus.READY),
        duration_s=kwargs.pop("duration_s", 45.0),
        **kwargs,
    )
    session.add(clip)
    session.commit()
    session.refresh(clip)
    return clip


def _session_with_owner():
    session = Session(_make_engine())
    owner = User(
        gamertag="WolfRunner", real_name="Devon",
        tz="America/Los_Angeles", resilio_folder="Devon",
    )
    session.add(owner)
    session.commit()
    session.refresh(owner)
    return session, owner


def test_only_ready_clips_without_a_recorded_mix_are_candidates():
    session, owner = _session_with_owner()
    todo = _add_clip(session, owner)
    _add_clip(session, owner, audio_mix_json={"version": 1, "mode": "matched"})
    _add_clip(session, owner, status=ClipStatus.QUEUED)
    _add_clip(session, owner, status=ClipStatus.FAILED)

    assert [row[0] for row in candidate_clips(session, cutoff=None)] == [todo.id]


def test_a_degraded_mix_still_counts_as_done_so_a_rerun_selects_nothing():
    # `no_audio`/`fallback` clips get a non-null record precisely so the run
    # terminates instead of re-encoding them forever.
    session, owner = _session_with_owner()
    _add_clip(session, owner, audio_mix_json={"version": 1, "mode": "no_audio"})
    _add_clip(session, owner, audio_mix_json={"version": 1, "mode": "fallback"})

    assert candidate_clips(session, cutoff=None) == []


def test_the_days_window_filters_by_capture_time():
    session, owner = _session_with_owner()
    now = datetime.now(UTC).replace(tzinfo=None)
    recent = _add_clip(session, owner, capture_time_utc=now - timedelta(days=2))
    _add_clip(session, owner, capture_time_utc=now - timedelta(days=30))

    cutoff = now - timedelta(days=14)
    assert [row[0] for row in candidate_clips(session, cutoff=cutoff)] == [recent.id]


def _write_thumbnail(settings: Settings, clip_id: int, written: datetime) -> Path:
    """A thumbnail on disk with a chosen mtime (naive UTC) — the file's timestamp
    is the only evidence repair mode has that a poster was re-cut after detection."""
    path = settings.thumbnails_dir / f"{clip_id}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"jpg")
    stamp = written.replace(tzinfo=UTC).timestamp()
    os.utime(path, (stamp, stamp))
    return path


def test_repair_mode_selects_only_the_posters_a_re_encode_reverted(tmp_path, monkeypatch):
    # detect re-cuts the refined poster and only THEN stamps detection_attempted_at,
    # so an intact refined poster is older than that stamp and a reverted one is
    # newer. Repairing every refined poster instead would re-cut all 63 of them and
    # destroy the mtime signal that identifies the next regression.
    settings = Settings(media_root=tmp_path / "media", db_path=tmp_path / "kf.db")
    monkeypatch.setattr(backfill_rendition_audio, "get_settings", lambda: settings)
    session, owner = _session_with_owner()
    detected = datetime(2026, 8, 29, 12, 0)

    reverted = _add_clip(
        session, owner,
        audio_mix_json={"version": 1, "mode": "matched"},  # audio already done
        detection_json={"thumbnail_refined_ts": 19.0},
        detection_attempted_at=detected,
    )
    _write_thumbnail(settings, not_none(reverted.id), detected + timedelta(hours=6))
    intact = _add_clip(
        session, owner,
        detection_json={"thumbnail_refined_ts": 12.0},
        detection_attempted_at=detected,
    )
    _write_thumbnail(settings, not_none(intact.id), detected - timedelta(seconds=3))
    never_refined = _add_clip(
        session, owner, detection_json={"score": 8}, detection_attempted_at=detected,
    )
    _write_thumbnail(settings, not_none(never_refined.id), detected + timedelta(hours=6))
    _add_clip(session, owner)  # no detection at all

    rows = candidate_clips(session, cutoff=None, repair_only=True)

    assert [(row[0], row[2]) for row in rows] == [(reverted.id, 19.0)]


def _run_main(monkeypatch, session: Session, process_clip) -> None:
    """Drive `main()` against this test's in-memory DB with a stubbed encode."""
    monkeypatch.setattr(backfill_rendition_audio, "engine", session.get_bind())
    monkeypatch.setattr(backfill_rendition_audio, "init_db", lambda: None)
    monkeypatch.setattr(backfill_rendition_audio, "_probe_audio_streams", lambda src: 2)
    monkeypatch.setattr(backfill_rendition_audio, "process_clip", process_clip)
    monkeypatch.setattr("sys.argv", ["backfill_rendition_audio", "--all"])
    backfill_rendition_audio.main()


def _result(clip_id: int, mode: str = "matched") -> ProcessResult:
    return ProcessResult(
        Path(f"/media/renditions/{clip_id}.mp4"), Path(f"/media/thumbnails/{clip_id}.jpg"),
        45.0, False, {"version": 1, "mode": mode, "mic_weight": 2.2},
    )


def test_main_records_the_mix_it_applied_so_a_rerun_skips_the_clip(tmp_path, monkeypatch):
    session, owner = _session_with_owner()
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"video")
    clip = _add_clip(session, owner, original_path=str(src))

    _run_main(monkeypatch, session, lambda src, clip_id: _result(clip_id))

    session.expire_all()
    assert session.get(Clip, clip.id).audio_mix_json["mode"] == "matched"
    assert candidate_clips(session, cutoff=None) == []


def test_main_skips_a_clip_whose_encode_raises_and_keeps_going(tmp_path, monkeypatch):
    # A failed clip stays NULL and is retried next run; letting the exception out
    # would abort every rerun on the same clip, since candidates are id-ordered.
    session, owner = _session_with_owner()
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"video")
    doomed = _add_clip(session, owner, original_path=str(src))
    good = _add_clip(session, owner, original_path=str(src))

    def process_clip(src: Path, clip_id: int) -> ProcessResult:
        if clip_id == doomed.id:
            raise RuntimeError("ffmpeg exploded")
        return _result(clip_id)

    _run_main(monkeypatch, session, process_clip)

    session.expire_all()
    assert session.get(Clip, doomed.id).audio_mix_json is None
    assert session.get(Clip, good.id).audio_mix_json["mode"] == "matched"
    assert [row[0] for row in candidate_clips(session, cutoff=None)] == [doomed.id]


def test_clip_ids_override_the_recorded_mix_and_the_days_window():
    # Naming a clip IS the intent: a re-listen after changing the gap has to be
    # able to re-encode a clip that already has a mix, and an old one at that.
    session, owner = _session_with_owner()
    now = datetime.now(UTC).replace(tzinfo=None)
    done_and_old = _add_clip(
        session, owner,
        audio_mix_json={"version": 1, "mode": "matched"},
        capture_time_utc=now - timedelta(days=300),
    )
    _add_clip(session, owner)  # a normal candidate, NOT named

    rows = candidate_clips(
        session, cutoff=now - timedelta(days=14), clip_ids=[not_none(done_and_old.id)],
    )

    assert [row[0] for row in rows] == [done_and_old.id]


def test_clip_ids_still_refuse_a_clip_the_worker_may_be_holding(caplog):
    # READY is the one filter --clip-ids does not override: re-encoding a QUEUED
    # clip would race the worker. An id that resolves to nothing is warned about,
    # so a typo doesn't read as "nothing to do".
    session, owner = _session_with_owner()
    queued = _add_clip(session, owner, status=ClipStatus.QUEUED)

    with caplog.at_level("WARNING"):
        rows = candidate_clips(session, cutoff=None, clip_ids=[not_none(queued.id), 9999])

    assert rows == []
    assert f"{queued.id}, 9999" in caplog.text


def test_named_repair_recuts_a_poster_the_mtime_evidence_calls_intact(tmp_path, monkeypatch):
    # The mtime-vs-detection signal is how the DEFAULT scope FINDS reverted
    # posters; a named clip is repaired on the operator's say-so. A refined
    # timestamp is still required — there is nowhere else to cut.
    settings = Settings(media_root=tmp_path / "media", db_path=tmp_path / "kf.db")
    monkeypatch.setattr(backfill_rendition_audio, "get_settings", lambda: settings)
    session, owner = _session_with_owner()
    detected = datetime(2026, 8, 29, 12, 0)
    intact = _add_clip(
        session, owner,
        detection_json={"thumbnail_refined_ts": 12.0},
        detection_attempted_at=detected,
    )
    _write_thumbnail(settings, not_none(intact.id), detected - timedelta(seconds=3))
    never_refined = _add_clip(session, owner, detection_attempted_at=detected)

    rows = candidate_clips(
        session, cutoff=None, repair_only=True, clip_ids=[not_none(intact.id), not_none(never_refined.id)],
    )

    assert [(row[0], row[2]) for row in rows] == [(intact.id, 12.0)]


def test_main_with_clip_ids_re_encodes_a_single_track_source(tmp_path, monkeypatch):
    # The >=2-track scope filter keeps the default run off 84% of the feed; a
    # named clip bypasses it, or "--clip-ids 265" on a 1-track clip would no-op.
    session, owner = _session_with_owner()
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"video")
    clip = _add_clip(session, owner, original_path=str(src))

    monkeypatch.setattr(backfill_rendition_audio, "_probe_audio_streams", lambda src: 1)
    monkeypatch.setattr(backfill_rendition_audio, "engine", session.get_bind())
    monkeypatch.setattr(backfill_rendition_audio, "init_db", lambda: None)
    monkeypatch.setattr(
        backfill_rendition_audio, "process_clip", lambda src, clip_id: _result(clip_id, "single"),
    )
    monkeypatch.setattr("sys.argv", ["backfill_rendition_audio", "--clip-ids", str(clip.id)])
    backfill_rendition_audio.main()

    session.expire_all()
    assert session.get(Clip, clip.id).audio_mix_json["mode"] == "single"


def test_clip_id_list_rejects_junk_before_anything_is_encoded():
    assert backfill_rendition_audio._clip_id_list("265, 246,270") == [265, 246, 270]
    with pytest.raises(ValueError):
        backfill_rendition_audio._clip_id_list("265,two-hundred")


def test_force_reselects_clips_that_already_have_a_recorded_mix():
    # The IS NULL predicate makes reruns terminate, but it also makes a clip
    # unreachable the moment it is processed. When a constant changes, the clips
    # encoded under the old value need a way back in — six were stranded exactly
    # this way on 2026-09-08, two of them audibly wrong.
    session, owner = _session_with_owner()
    done = _add_clip(session, owner, audio_mix_json={"version": 2, "mode": "matched"})
    todo = _add_clip(session, owner)

    assert [r[0] for r in candidate_clips(session, cutoff=None)] == [todo.id]
    assert [r[0] for r in candidate_clips(session, cutoff=None, force=True)] == [done.id, todo.id]


def test_force_still_respects_the_days_window():
    # --force widens WHICH clips qualify, not the time scope; --all is still the
    # way to reach the whole feed.
    session, owner = _session_with_owner()
    now = datetime.now(UTC).replace(tzinfo=None)
    recent = _add_clip(session, owner, audio_mix_json={"version": 2, "mode": "matched"},
                       capture_time_utc=now - timedelta(days=2))
    _add_clip(session, owner, audio_mix_json={"version": 2, "mode": "matched"},
              capture_time_utc=now - timedelta(days=300))

    rows = candidate_clips(session, cutoff=now - timedelta(days=14), force=True)

    assert [r[0] for r in rows] == [recent.id]


def test_a_clip_served_from_an_auto_edit_copy_is_skipped_with_a_log_line(caplog):
    # auto-editor: re-encoding the rendition (or re-cutting the poster from it)
    # under a live copy would leave the copy and its poster stale.
    session, owner = _session_with_owner()
    plain = _add_clip(session, owner)
    copy = "/media/edited/2.mp4"
    edited = _add_clip(session, owner, web_rendition_path=copy,
                       edit_json={"version": 1, "mode": "auto", "keep_start": 11.0,
                                  "copy_path": copy})
    undone = _add_clip(session, owner, web_rendition_path="/media/renditions/3.mp4",
                       edit_json={"version": 1, "mode": None, "keep_start": 11.0,
                                  "copy_path": None})

    with caplog.at_level("INFO"):
        rows = candidate_clips(session, cutoff=None)
        named = candidate_clips(session, cutoff=None, clip_ids=[not_none(edited.id)])

    assert [r[0] for r in rows] == [plain.id, undone.id]
    assert named == []
    assert f"clip(s) {edited.id}: served from an auto-edit copy" in caplog.text
