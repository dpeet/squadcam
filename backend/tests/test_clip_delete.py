"""Behavioral tests for the shared delete core (todo: slack-dm-delete-button, R2/R4/R5).

Mirrors the web-delete route tests in test_app.py (same `db`/`_staged`/`_filename`
fixtures shape) but calls `delete_clip_core` directly — the route and the Slack
Delete handler are both thin callers of this same function, so its own test file
covers the shared behavior once instead of twice.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend import clip_delete
from squadcam_backend.clip_delete import (
    ClipNotFound,
    ClipStatusConflict,
    FilenameMismatch,
    OwnerMismatch,
    delete_clip_core,
)
from squadcam_backend.config import Settings
from squadcam_backend.models import (
    Clip,
    ClipStatus,
    CoopGroup,
    Export,
    ExportStatus,
    Game,
    User,
    utcnow,
)


@pytest.fixture
def db(monkeypatch):
    """One owner (Slack-mapped) + one ready clip — same shape as test_app.py's `db`."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        owner = User(
            gamertag="WolfRunner",
            real_name="Devon",
            tz="America/Los_Angeles",
            resilio_folder="Devon",
            login="dpeet@github",
            slack_user_id="U0DEVON",
        )
        s.add(owner)
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"]))
        s.commit()
        s.refresh(owner)
        game = s.exec(select(Game)).first()
        assert game is not None and owner.id is not None
        clip = Clip(
            owner_user_id=owner.id,
            game_id=game.id,
            original_filename="Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4",
            original_path="/drop/Devon/clip.mp4",
            status=ClipStatus.READY, published_at=utcnow(),
        )
        s.add(clip)
        s.commit()
        s.refresh(clip)
        clip_id, owner_id = clip.id, owner.id
    # delete_clip_core opens its own Session(clip_delete.engine) — without this
    # patch these tests would hit the LIVE DB.
    monkeypatch.setattr(clip_delete, "engine", engine)
    return engine, clip_id, owner_id


def _staged(engine, clip_id: int, tmp_path: Path):
    """Point the fixture clip at real files: source inside a scratch drop,
    rendition + thumbnail inside a scratch media root. Returns the matching
    Settings plus the three paths (mirrors test_app.py's `_staged`)."""
    resilio, media = tmp_path / "resilio", tmp_path / "media"
    source = resilio / "Devon" / "Battlefield 6" / "clip.mp4"
    rendition = media / "renditions" / f"{clip_id}.mp4"
    thumbnail = media / "thumbnails" / f"{clip_id}.jpg"
    for path, data in ((source, b"source"), (rendition, b"rendition"), (thumbnail, b"thumb")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        clip.original_path = str(source)
        clip.web_rendition_path = str(rendition)
        clip.thumbnail_path = str(thumbnail)
        s.add(clip)
        s.commit()
    return Settings(resilio_root=resilio, media_root=media), source, rendition, thumbnail


def _filename(engine, clip_id: int) -> str:
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        return clip.original_filename


def test_deletes_clip_exports_and_source_and_dissolves_a_coop_group(db, tmp_path):
    # R5/core: one call clears the clip row, its exports, the source capture, and
    # (mirrors test_app.py's coop-detach test) a 2-member group.
    engine, clip_id, owner_id = db
    settings, source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.DM_SENT))
        clip = s.get(Clip, clip_id)
        assert clip is not None and clip.game_id is not None
        survivor = Clip(
            owner_user_id=owner_id,
            game_id=clip.game_id,
            original_filename="Battlefield 6 2026.08.21 - 21.22.06.01.DVR.mp4",
            original_path=str(tmp_path / "resilio" / "Devon" / "other.mp4"),
            status=ClipStatus.READY, published_at=utcnow(),
        )
        s.add(survivor)
        s.commit()
        s.refresh(survivor)
        assert survivor.id is not None
        group = CoopGroup(game_id=clip.game_id, member_clip_ids=[clip_id, survivor.id])
        s.add(group)
        s.commit()
        s.refresh(group)
        assert group.id is not None
        clip.coop_group_id = group.id
        survivor.coop_group_id = group.id
        s.add(clip)
        s.add(survivor)
        s.commit()
        survivor_id, group_id = survivor.id, group.id

    freed = delete_clip_core(clip_id, _filename(engine, clip_id), settings=settings)

    assert freed > 0
    assert not source.exists()
    assert not rendition.exists()
    assert not thumbnail.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is None
        assert s.exec(select(Export).where(Export.clip_id == clip_id)).first() is None
        reloaded_survivor = s.get(Clip, survivor_id)
        assert reloaded_survivor is not None and reloaded_survivor.coop_group_id is None
        assert s.get(CoopGroup, group_id) is None  # a group left with one member is deleted, not emptied


def test_filename_mismatch_leaves_clip_and_source_untouched(db, tmp_path):
    # R2: SQLite reuses rowids — a stale filename must refuse, not delete whatever
    # clip now holds this id.
    engine, clip_id, _owner_id = db
    settings, source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)

    with pytest.raises(FilenameMismatch) as exc:
        delete_clip_core(clip_id, "Battlefield 6 2026.01.01 - 00.00.00.00.DVR.mp4", settings=settings)

    assert exc.value.status == 409
    assert exc.value.detail == "clip changed, refresh"
    assert source.exists() and rendition.exists() and thumbnail.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_owner_mismatch_refuses_before_any_unlink(db, tmp_path):
    # R4: the clicking Slack user must match the clip owner's slack_user_id.
    engine, clip_id, _owner_id = db
    settings, source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)

    with pytest.raises(OwnerMismatch) as exc:
        delete_clip_core(
            clip_id,
            _filename(engine, clip_id),
            settings=settings,
            require_owner_slack_user_id="U0IMPOSTER",
        )

    assert exc.value.status == 403
    assert exc.value.detail == "not the clip owner"
    assert source.exists() and rendition.exists() and thumbnail.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_owner_match_deletes(db, tmp_path):
    engine, clip_id, _owner_id = db
    settings, source, _rendition, _thumbnail = _staged(engine, clip_id, tmp_path)

    delete_clip_core(
        clip_id,
        _filename(engine, clip_id),
        settings=settings,
        require_owner_slack_user_id="U0DEVON",
    )

    assert not source.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is None


def test_not_found_raises_with_status_and_detail(db):
    _engine, _clip_id, _owner_id = db
    settings = Settings()

    with pytest.raises(ClipNotFound) as exc:
        delete_clip_core(999999, "whatever.mp4", settings=settings)

    assert exc.value.status == 404
    assert exc.value.detail == "clip not found"


@pytest.mark.parametrize("status", [ClipStatus.QUEUED, ClipStatus.PROCESSING])
def test_status_conflict_raises_with_status_and_detail(db, tmp_path, status):
    # process_clip would write the rendition back on top of the unlink.
    engine, clip_id, _owner_id = db
    settings, source, _rendition, _thumbnail = _staged(engine, clip_id, tmp_path)
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        clip.status = status
        s.add(clip)
        s.commit()

    with pytest.raises(ClipStatusConflict) as exc:
        delete_clip_core(clip_id, _filename(engine, clip_id), settings=settings)

    assert exc.value.status == 409
    assert exc.value.detail == "clip is still processing"
    assert source.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


# --- edit-request guard (clip-reanalyze 2.9) ----------------------------------


def _add_edit_request(engine, clip_id: int, status) -> int:
    from squadcam_backend.models import ClipEditRequest

    with Session(engine) as s:
        req = ClipEditRequest(
            clip_id=clip_id, original_filename=_filename(engine, clip_id), source="web",
            status=status,
        )
        s.add(req)
        s.commit()
        assert req.id is not None
        return req.id


@pytest.mark.parametrize("status_name", ["QUEUED", "RUNNING"])
def test_an_active_edit_request_refuses_the_delete_before_any_unlink(db, tmp_path, status_name):
    from squadcam_backend.models import EditStatus

    engine, clip_id, _ = db
    settings, source, rendition, _thumb = _staged(engine, clip_id, tmp_path)
    _add_edit_request(engine, clip_id, EditStatus[status_name])

    with pytest.raises(ClipStatusConflict) as exc:
        delete_clip_core(clip_id, _filename(engine, clip_id), settings=settings)

    assert exc.value.status == 409 and exc.value.detail == "clip is being edited"
    assert source.exists() and rendition.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_the_delete_removes_the_clips_edit_requests(db, tmp_path):
    from squadcam_backend.models import ClipEditRequest, EditStatus

    engine, clip_id, _ = db
    settings, source, _rendition, _thumb = _staged(engine, clip_id, tmp_path)
    _add_edit_request(engine, clip_id, EditStatus.DONE)
    _add_edit_request(engine, clip_id, EditStatus.FAILED)

    delete_clip_core(clip_id, _filename(engine, clip_id), settings=settings)

    assert not source.exists()
    with Session(engine) as s:
        assert s.exec(select(ClipEditRequest)).all() == []


def test_delete_removes_the_clips_pre_trim_links_and_no_others(db, tmp_path):
    # A trim keeps its pre-trim source under trim_originals/{clip}-{request}.mp4;
    # deleting the clip deletes its undo too, and only its own.
    engine, clip_id, _owner_id = db
    settings, _source, _rendition, _thumbnail = _staged(engine, clip_id, tmp_path)
    originals = settings.trim_originals_dir
    originals.mkdir(parents=True)
    mine = originals / f"{clip_id}-3.mp4"
    other = originals / f"{clip_id}0-3.mp4"  # a different clip whose id starts the same
    mine.write_bytes(b"pre-trim")
    other.write_bytes(b"someone else's")

    delete_clip_core(clip_id, _filename(engine, clip_id), settings=settings)

    assert not mine.exists()
    assert other.exists()


def test_delete_removes_a_trims_leftover_temp_file_beside_the_source(db, tmp_path):
    # A trim killed mid-ffmpeg leaves `<source>.kftrim.part`; Resilio ignores it,
    # so nothing else would ever remove it from the owner's drop.
    engine, clip_id, _owner_id = db
    settings, source, _rendition, _thumbnail = _staged(engine, clip_id, tmp_path)
    part = source.with_name(source.name + clip_delete.TRIM_PART_SUFFIX)
    part.write_bytes(b"half a cut")
    neighbor = source.with_name("other.mp4" + clip_delete.TRIM_PART_SUFFIX)
    neighbor.write_bytes(b"another clip's cut")

    delete_clip_core(clip_id, _filename(engine, clip_id), settings=settings)

    assert not source.exists() and not part.exists()
    assert neighbor.exists()


def test_delete_removes_the_auto_edit_copy_live_or_not(db, tmp_path):
    # auto-editor: a live copy is web_rendition_path; an undone one only sits in
    # edited/. Both go with the clip, along with the untouched rendition.
    engine, clip_id, _owner_id = db
    settings, _source, rendition, _thumbnail = _staged(engine, clip_id, tmp_path)
    edited = settings.edited_dir
    edited.mkdir(parents=True)
    copy = edited / f"{clip_id}.mp4"
    part = edited / f"{clip_id}.mp4.part"
    other = edited / f"{clip_id}0.mp4"
    for path in (copy, part, other):
        path.write_bytes(b"copy")
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        clip.web_rendition_path = str(copy)
        s.add(clip)
        s.commit()

    delete_clip_core(clip_id, _filename(engine, clip_id), settings=settings)

    assert not copy.exists() and not part.exists() and not rendition.exists()
    assert other.exists()
