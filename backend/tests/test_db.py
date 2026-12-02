"""Additive schema mechanism tests (C5).

Covers: `_apply_additive_schema` adds a model column missing from an existing
table, is idempotent (a second pass logs and changes nothing), and refuses (via
`ValueError`) a NOT-NULL column with no default rather than silently skipping
it. Also a vacuity guard per the plan: `init_db` run end-to-end against a copy
of the real pre-overnight backup (never a fresh `create_all` DB) must leave
`PRAGMA integrity_check` clean, flip `journal_mode` to `wal`, and raise nothing.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine

from squadcam_backend import db, models

PRE_OVERNIGHT_BACKUP = Path("$SQUADCAM_DATA_ROOT/app_data/killfeed.db.pre-overnight")


def _old_users_metadata() -> MetaData:
    """A stand-in for the `users` table as it existed before a model gained a
    column — `slack_user_id` (present on the real `User` model) is omitted on
    purpose, so it's the column the mechanism must add.
    """
    metadata = MetaData()
    Table(
        "users",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("gamertag", String, nullable=False, unique=True),
        Column("real_name", String, nullable=False),
        Column("tz", String, nullable=False),
        Column("resilio_folder", String, nullable=False),
        Column("login", String),
    )
    return metadata


def _table_columns(engine, table_name: str) -> set[str]:
    with engine.connect() as conn:
        return {row[1] for row in conn.exec_driver_sql(f'PRAGMA table_info("{table_name}")')}


def _integrity_check(engine) -> str:
    with engine.connect() as conn:
        return conn.exec_driver_sql("PRAGMA integrity_check").scalar()


# Importing `models` (above) is what registers User/Game/Clip/Export on
# SQLModel.metadata as a side effect of the class bodies executing — unlike
# production, where app.py always imports models before calling init_db, this
# file otherwise only touches `db`. Everything below relies on that
# registration having happened via `_apply_additive_schema`'s default
# `metadata=SQLModel.metadata`; this test pins the assumption so a refactor
# that drops the import fails loudly here instead of as a confusing failure
# three tests down.
def test_importing_models_registers_tables_on_shared_metadata():
    assert models.User.__tablename__ in db.SQLModel.metadata.tables
    assert {"users", "games", "clips", "exports"} <= set(db.SQLModel.metadata.tables)


# --- upgrade: adds a missing column to an existing table ---------------------


def test_adds_missing_column_to_existing_table(tmp_path):
    db_path = tmp_path / "old.db"
    old_engine = create_engine(f"sqlite:///{db_path}")
    _old_users_metadata().create_all(old_engine)
    old_engine.dispose()

    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    db._apply_additive_schema(engine)  # runs against the REAL current model metadata

    assert "slack_user_id" in _table_columns(engine, "users")
    assert _integrity_check(engine) == "ok"


def test_partial_apply_completes_remaining_columns(tmp_path):
    """Mimics a mid-batch crash (or a NOT-NULL-without-default raise) leaving
    one of two missing columns already applied: the mechanism must add only
    the still-missing one, without erroring on the one that's already there.
    """
    db_path = tmp_path / "partial.db"
    old_metadata = MetaData()
    Table(
        "widgets",
        old_metadata,
        Column("id", Integer, primary_key=True),
        Column("already_added", String),  # simulates a column a prior partial run added
    )
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    old_metadata.create_all(engine)

    new_metadata = MetaData()
    Table(
        "widgets",
        new_metadata,
        Column("id", Integer, primary_key=True),
        Column("already_added", String),
        Column("still_missing", String),
    )

    db._apply_additive_schema(engine, metadata=new_metadata)  # must not raise

    assert {"already_added", "still_missing"} <= _table_columns(engine, "widgets")


def test_column_name_comparison_is_case_insensitive(tmp_path):
    # SQLite identifiers are case-insensitive; a column that already exists
    # under a different case than the model's column name must be recognized
    # as present — not re-added, and not a "duplicate column" error.
    db_path = tmp_path / "case.db"
    old_metadata = MetaData()
    Table("widgets", old_metadata, Column("id", Integer, primary_key=True), Column("Login", String))
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    old_metadata.create_all(engine)

    new_metadata = MetaData()
    Table("widgets", new_metadata, Column("id", Integer, primary_key=True), Column("login", String))

    db._apply_additive_schema(engine, metadata=new_metadata)  # must not raise

    assert _table_columns(engine, "widgets") == {"id", "Login"}


def test_missing_table_is_skipped_not_created(tmp_path):
    # A table absent entirely from the file is create_all's job, not the
    # additive mechanism's — it must not raise or try to touch it via ALTER.
    db_path = tmp_path / "empty.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})

    db._apply_additive_schema(engine)  # no tables at all yet — must no-op cleanly


# --- idempotency ---------------------------------------------------------------


def test_second_pass_adds_nothing(tmp_path, caplog):
    db_path = tmp_path / "old.db"
    old_engine = create_engine(f"sqlite:///{db_path}")
    _old_users_metadata().create_all(old_engine)
    old_engine.dispose()

    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    db._apply_additive_schema(engine)
    columns_after_first_pass = _table_columns(engine, "users")

    with caplog.at_level(logging.INFO, logger=db.log.name):
        db._apply_additive_schema(engine)

    assert _table_columns(engine, "users") == columns_after_first_pass
    assert "added" not in caplog.text  # no-op pass logs nothing


# --- NOT NULL without a default is refused, not silently skipped -------------


def test_notnull_column_without_default_raises(tmp_path):
    db_path = tmp_path / "widgets.db"
    old_metadata = MetaData()
    Table("widgets", old_metadata, Column("id", Integer, primary_key=True))
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    old_metadata.create_all(engine)

    new_metadata = MetaData()
    Table(
        "widgets",
        new_metadata,
        Column("id", Integer, primary_key=True),
        Column("required_field", String, nullable=False),  # no default: illegal ALTER
    )

    with pytest.raises(ValueError, match="NOT NULL"):
        db._apply_additive_schema(engine, metadata=new_metadata)

    # And it must not have partially applied — the column was never added.
    assert "required_field" not in _table_columns(engine, "widgets")


# --- vacuity guard: run init_db against the real pre-overnight backup --------


@pytest.mark.skipif(not PRE_OVERNIGHT_BACKUP.exists(), reason="pre-overnight backup not present")
def test_init_db_against_pre_overnight_backup(tmp_path, monkeypatch):
    db_path = tmp_path / "squadcam.db"
    shutil.copyfile(PRE_OVERNIGHT_BACKUP, db_path)

    test_engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(db._settings, "db_path", db_path)
    monkeypatch.setattr(db._settings, "media_root", tmp_path / "media")
    monkeypatch.setattr(db._settings, "resilio_root", tmp_path / "drop")

    db.init_db()  # must not raise, even against real production-shaped data

    assert _integrity_check(test_engine) == "ok"
    with test_engine.connect() as conn:
        mode = conn.exec_driver_sql("PRAGMA journal_mode").scalar()
    assert mode == "wal"

    # Full schema parity, model-agnostic: for every table the models declare,
    # every model column must now exist on disk. This stays meaningful as later
    # chunks add columns (e.g. Export.slack_file_id/channel_message_ts, added
    # after this test was written) — it doesn't hardcode
    # a column list, so it can't go vacuous just because init_db had nothing to do.
    for table in db.SQLModel.metadata.tables.values():
        on_disk = {c.casefold() for c in _table_columns(test_engine, table.name)}
        model_columns = {c.name.casefold() for c in table.columns}
        missing = model_columns - on_disk
        assert not missing, f"{table.name} missing columns after init_db: {missing}"


# --- clip-reanalyze schema (2.1) ---------------------------------------------


def test_additive_pass_adds_the_reanalyze_columns_to_an_existing_clips_table(tmp_path):
    # A clips table as it stood before clip-reanalyze: today's schema with the two
    # new columns dropped again.
    from sqlmodel import SQLModel

    db_path = tmp_path / "old.db"
    old_engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(old_engine)
    with old_engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE clips DROP COLUMN detection_history")
        conn.exec_driver_sql("ALTER TABLE clips DROP COLUMN edited_at")
    assert "edited_at" not in _table_columns(old_engine, "clips")
    old_engine.dispose()

    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    db._apply_additive_schema(engine)

    assert {"detection_history", "edited_at"} <= _table_columns(engine, "clips")
    assert _integrity_check(engine) == "ok"


def test_only_one_active_edit_request_per_clip(tmp_path):
    from sqlalchemy.exc import IntegrityError
    from sqlmodel import Session, SQLModel

    engine = create_engine(f"sqlite:///{tmp_path / 'edit.db'}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(models.User(gamertag="a", real_name="A", tz="UTC", resilio_folder="a"))
        s.commit()
        s.add(models.Clip(owner_user_id=1, original_filename="c.mp4", original_path="/c.mp4"))
        s.commit()
        s.add(models.ClipEditRequest(
            clip_id=1, original_filename="c.mp4", source="web", status=models.EditStatus.FAILED,
        ))
        s.add(models.ClipEditRequest(clip_id=1, original_filename="c.mp4", source="web"))
        s.commit()  # a FAILED sibling doesn't count against the active slot
        s.add(models.ClipEditRequest(
            clip_id=1, original_filename="c.mp4", source="slack", status=models.EditStatus.RUNNING,
        ))
        with pytest.raises(IntegrityError):
            s.commit()


# --- publish gate (auto-editor 8.1) ------------------------------------------


def _init_db_on(tmp_path, monkeypatch, engine) -> None:
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(db._settings, "db_path", tmp_path / "old.db")
    monkeypatch.setattr(db._settings, "media_root", tmp_path / "media")
    monkeypatch.setattr(db._settings, "resilio_root", tmp_path / "drop")
    db.init_db()


def _published_at(engine) -> dict[str, str | None]:
    with engine.connect() as conn:
        return dict(conn.exec_driver_sql("SELECT status, published_at FROM clips").all())


def test_init_db_publishes_ready_clips_only_on_the_boot_that_adds_published_at(
    tmp_path, monkeypatch
):
    from sqlmodel import SQLModel

    db_path = tmp_path / "old.db"
    old_engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(old_engine)
    with old_engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE clips DROP COLUMN published_at")
        conn.exec_driver_sql(
            "INSERT INTO users (gamertag, real_name, tz, resilio_folder) VALUES ('a','A','UTC','a')"
        )
        for status in ("READY", "QUEUED"):
            conn.exec_driver_sql(
                "INSERT INTO clips (owner_user_id, original_filename, original_path, "
                f"source_tool, status, tags, ai_tags, created_at) VALUES (1, '{status}.mp4', "
                f"'/{status}.mp4', 'UNKNOWN', '{status}', '[]', '[]', '2026-10-01 12:00:00')"
            )
    old_engine.dispose()

    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    _init_db_on(tmp_path, monkeypatch, engine)
    rows = _published_at(engine)
    assert rows["READY"] == "2026-10-01 12:00:00"
    assert rows["QUEUED"] is None

    # A clip that turns READY after the column exists is mid-analysis: a later boot
    # must never publish it.
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE clips SET status = 'READY' WHERE original_filename = 'QUEUED.mp4'")
    _init_db_on(tmp_path, monkeypatch, engine)
    with engine.connect() as conn:
        late = conn.exec_driver_sql(
            "SELECT published_at FROM clips WHERE original_filename = 'QUEUED.mp4'"
        ).scalar()
    assert late is None


def test_is_published_needs_ready_and_published_at():
    clip = models.Clip(owner_user_id=1, original_filename="c.mp4", original_path="/c.mp4")
    clip.status = models.ClipStatus.READY
    assert not models.is_published(clip)
    clip.published_at = models.utcnow()
    assert models.is_published(clip)
    clip.status = models.ClipStatus.FAILED
    assert not models.is_published(clip)


def test_a_column_and_its_backfill_land_together_or_not_at_all(tmp_path):
    # A crash between the ALTER and the backfill must not leave the column added but
    # unfilled, because the next boot would see it and never fill it. Simulated with a
    # backfill that fails: the ALTER rolls back with it.
    from sqlalchemy import DateTime

    engine = create_engine(f"sqlite:///{tmp_path / 'x.db'}")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE clips (id INTEGER PRIMARY KEY, status VARCHAR)")
        conn.exec_driver_sql("INSERT INTO clips (status) VALUES ('READY')")
    metadata = MetaData()
    Table("clips", metadata, Column("id", Integer, primary_key=True), Column("status", String),
          Column("published_at", DateTime, nullable=True))
    broken = {("clips", "published_at"): "UPDATE clips SET published_at = no_such_column"}
    with pytest.raises(Exception, match="no_such_column"):
        db._apply_additive_schema(engine, metadata, backfills=broken)
    assert "published_at" not in _table_columns(engine, "clips")

    fill = {("clips", "published_at"): "UPDATE clips SET published_at = '2026-01-01'"}
    assert db._apply_additive_schema(engine, metadata, backfills=fill) == {
        ("clips", "published_at")}
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT published_at FROM clips").scalar() == "2026-01-01"
