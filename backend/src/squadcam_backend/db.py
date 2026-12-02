"""SQLite engine + schema creation, including an additive-only migration step.

`init_db` creates any missing tables via `create_all`, then walks every mapped
table's columns and ALTERs in whichever ones the on-disk file is missing — the
additive schema mechanism. This is NOT a
general migration system: it only ever ADDS nullable-or-defaulted columns to
tables that already exist. It never renames, drops, retypes, or widens a column,
and it refuses (raises) a model column that would need to be NOT NULL with no
default, because SQLite's `ALTER TABLE ... ADD COLUMN` can't backfill existing
rows with a value in that case — silently skipping such a column would leave the
Python model and the on-disk table disagreeing, which is worse than a loud
failure at startup.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

from sqlalchemy import Engine, MetaData, event
from sqlalchemy.schema import CreateColumn
from sqlmodel import Session, SQLModel, create_engine

from .config import get_settings

log = logging.getLogger(__name__)

# check_same_thread=False: the async worker and request handlers touch the engine
# from different threads (FastAPI runs sync sessions in a threadpool).
_settings = get_settings()
engine = create_engine(
    f"sqlite:///{_settings.db_path}",
    connect_args={"check_same_thread": False},
)


# busy_timeout is per-connection state (unlike journal_mode, which is stored in
# the database file itself), so it has to be reissued on every new DBAPI
# connection the pool opens — setting it once in init_db would only cover that
# one connection. 5s: long enough to ride out a WAL writer's commit, short
# enough that a genuinely stuck lock still surfaces instead of hanging forever.
@event.listens_for(engine, "connect")
def _set_busy_timeout(dbapi_connection, connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


# A column that needs existing rows filled the moment it appears: the UPDATE runs in
# the same SQLite transaction as its ALTER (`_apply_additive_schema`), so a crash can
# never leave the column added and the rows unfilled; the next boot sees the column
# and would never fill them.
#
# clips.published_at (the publish gate, D1): every clip READY before the gate existed
# was already shown and DMed, so it is published as of its creation. Only when the
# column is added, because afterwards a READY clip with no published_at is one still
# mid-analysis, and publishing it would skip its stages.
BACKFILL_ON_ADD: dict[tuple[str, str], str] = {
    ("clips", "published_at"): (
        "UPDATE clips SET published_at = coalesce(created_at, CURRENT_TIMESTAMP) "
        "WHERE status = 'READY'"
    ),
}


def _apply_additive_schema(
    engine: Engine,
    metadata: MetaData = SQLModel.metadata,
    backfills: dict[tuple[str, str], str] = BACKFILL_ON_ADD,
) -> set[tuple[str, str]]:
    """Add model columns missing from the on-disk file (see module docstring).

    Idempotent — a column already present is skipped, compared case-insensitively
    since SQLite identifiers are (`Login` and `login` are the same column).

    NOT atomic as a batch: under pysqlite's sqlite3 driver, `ALTER TABLE ADD
    COLUMN` is DDL and is not undone by a later statement's failure inside the
    same `engine.begin()` block (verified empirically — a column added earlier
    in a batch survives even when a subsequent column in the same call raises).
    This is fine only because the mechanism is idempotent and self-healing: a
    mid-batch crash (or the NOT-NULL-without-default raise below) leaves the
    columns applied so far in place, and the next call — e.g. the next process
    start — sees them as already-present and adds only what's still missing.
    The per-column INFO log is what makes a partial apply visible, since there's
    no DB-level signal for it.

    This only ever adds COLUMNS — it never creates an index or unique
    constraint for one. A new column that needs either is a real migration,
    deferred until the first destructive schema change needs proper migration
    tooling.

    `metadata` defaults to the real model metadata; tests pass a scratch
    `MetaData` to exercise the mechanism without mutating the live models.

    A column in `backfills` is added together with its backfill UPDATE in one
    explicit SQLite transaction (BEGIN … COMMIT through the driver, which pysqlite's
    implicit transactions don't give DDL), so the pair is atomic.

    Returns the (table, column) pairs this call added.
    """
    added: set[tuple[str, str]] = set()
    with engine.begin() as conn:
        preparer = conn.dialect.identifier_preparer
        for table in metadata.tables.values():
            quoted_table = preparer.quote(table.name)
            existing_columns = {
                row[1].casefold()  # PRAGMA table_info row: cid, name, type, notnull, dflt_value, pk
                for row in conn.exec_driver_sql(f"PRAGMA table_info({quoted_table})")
            }
            if not existing_columns:
                continue  # table doesn't exist on disk yet — create_all's job, not ours
            for column in table.columns:
                if column.name.casefold() in existing_columns:
                    continue
                if not column.nullable and column.server_default is None:
                    log.error(
                        "additive schema: %s.%s is NOT NULL with no server-side "
                        "default — SQLite can't ADD COLUMN this against existing "
                        "rows; add a default or make the column nullable",
                        table.name,
                        column.name,
                    )
                    raise ValueError(
                        f"{table.name}.{column.name} is NOT NULL with no default; "
                        "SQLite cannot ADD COLUMN this against existing rows"
                    )
                ddl = CreateColumn(column).compile(dialect=conn.dialect)
                alter = f"ALTER TABLE {quoted_table} ADD COLUMN {ddl}"
                backfill = backfills.get((table.name, column.name))
                if backfill is None:
                    conn.exec_driver_sql(alter)
                else:
                    raw = conn.connection.driver_connection
                    assert raw is not None
                    try:
                        raw.executescript(f"BEGIN; {alter}; {backfill}; COMMIT;")
                    except Exception:
                        if raw.in_transaction:
                            raw.rollback()
                        raise
                    log.info("additive schema: backfilled %s.%s", table.name, column.name)
                log.info("additive schema: added %s.%s", table.name, column.name)
                added.add((table.name, column.name))
    if added:
        log.info("additive schema: %d column(s) added", len(added))
    return added


def init_db() -> None:
    _settings.ensure_dirs()
    # Set once — WAL, unlike busy_timeout, is recorded in the database file and
    # sticks across connections/restarts once switched. Readers can then proceed
    # while a writer holds the WAL, instead of blocking behind SQLite's default
    # rollback-journal exclusive write lock.
    with engine.connect() as conn:
        mode = conn.exec_driver_sql("PRAGMA journal_mode=WAL").scalar()
        conn.commit()
    if mode != "wal":
        # A real file-backed engine that doesn't land on 'wal' is worth knowing
        # about; an in-memory engine (tests) legitimately reports 'memory' —
        # SQLite has no WAL concept without a file, so that's not a bug.
        log.warning("PRAGMA journal_mode=WAL did not report 'wal' (got %r)", mode)
    SQLModel.metadata.create_all(engine)
    _apply_additive_schema(engine)


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
