"""SQLite data model (SQLModel).

Users, gamertags (platform tag -> person roster, R10), games, clips, exports (R6),
coop_groups (co-op Slack post copy + membership), clip_edit_requests
(clip-reanalyze owner instructions).
`share_links` stays deferred (ARCHITECTURE.md) until R12 public links land.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import NaiveDatetime
from sqlalchemy import Index, String, UniqueConstraint, and_, text
from sqlmodel import JSON, Column, Field, SQLModel

# Table datetime columns are annotated `NaiveDatetime` because the DB stores
# naive UTC (see `naive_utc`), and SQLModel >=0.0.45 maps a plain
# `datetime` field to an aware `UTCDateTime` that rejects naive binds and
# returns aware values. `NaiveDatetime` keeps the pre-0.0.45 `DateTime` column.


def utcnow() -> datetime:
    return datetime.now(UTC)


def naive_utc(dt: datetime) -> datetime:
    """`dt` as naive UTC, the form SQLite reads every datetime back in, while
    fresh in-memory values (`utcnow`, a tz-aware query param) are aware. An
    already-naive value is assumed to be UTC, the assumption every writer makes."""
    return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo is not None else dt


class ClipStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class ExportStatus(StrEnum):
    # The DM-first ladder (D6/D10): the owner is DM'd a card, then their button
    # click posts it to the channel. No auto-post.
    DM_SENT = "dm_sent"
    POSTED = "posted"
    # A "slack:bros" send whose video upload failed: the row keeps the cause
    # (error_detail) and reads as unsent, so the next click retries it. The game
    # channel's "slack" row never takes this state — Post falls back to a text card.
    FAILED = "failed"


class SourceTool(StrEnum):
    NVIDIA = "nvidia"
    STEAM = "steam"
    XBOX = "xbox"
    UNKNOWN = "unknown"


# How capture_time_utc was derived — kept for debugging co-op correlation (R8),
# because a mis-resolved DST fold or an mtime fallback is exactly the "off by an
# hour / wildly wrong" tell the spike warned about.
class TimeSource(StrEnum):
    FILENAME = "filename"
    CONTAINER = "container"
    MTIME = "mtime"


class User(SQLModel, table=True):
    __tablename__ = "users"

    id: int | None = Field(default=None, primary_key=True)
    gamertag: str = Field(index=True, unique=True)
    real_name: str
    tz: str  # IANA zone, e.g. "America/Los_Angeles"
    resilio_folder: str  # subdir of SQUADCAM_RESILIO_ROOT this user's clips land in
    # Tailnet login claim Caddy injects as X-Webauth-User (caddy-tailscale's
    # {tailscale_user}, e.g. "dpeet@github") — R11 identity. Person-level, distinct
    # from the platform gamertag (R10). NOCASE collation so both the lookup and the
    # unique constraint are case-insensitive (tailnet logins carry mixed case, and a
    # case-sensitive unique index would let "x@h"/"X@h" coexist and resolve arbitrarily).
    login: str | None = Field(
        default=None,
        sa_column=Column(String(collation="NOCASE"), index=True, unique=True),
    )
    slack_user_id: str | None = None


class Gamertag(SQLModel, table=True):
    """One platform-scoped gamertag belonging to a person (R10 roster, P3/D10).

    A person has many tags across platforms (Sam is `redfox13` on PC and
    `stormiercoast` on Xbox); detection feeds the full tag→person map to the VLM
    so a teammate's kills aren't miscredited to the clip owner. `User.gamertag`
    stays the single *display* tag; this table is the credit-resolution map.

    UNIQUE (platform, tag) with `tag` NOCASE — a tag maps to exactly one person
    per platform regardless of case, so the roster can never resolve a scoreboard
    name to two people (peer-review C3). New table, so create_all builds the
    constraint directly; the additive ALTER pass (which never adds indexes) isn't
    involved.
    """

    __tablename__ = "gamertags"
    __table_args__ = (UniqueConstraint("platform", "tag", name="uq_gamertag_platform_tag"),)

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    # Platform the tag is used on, stored lowercase (e.g. "pc", "xbox").
    platform: str
    # The gamertag as it appears in captures/scoreboards. NOCASE so both the
    # unique constraint and roster lookups fold case (ASCII-only, fine for tags).
    tag: str = Field(sa_column=Column(String(collation="NOCASE"), index=True, nullable=False))


class Game(SQLModel, table=True):
    __tablename__ = "games"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    # Filename game-tokens that map to this game (the literal `<game>` NVIDIA
    # writes into the filename). Includes the canonical name.
    aliases: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    # Slack channel this game's clips post to (per-game routing, R6). Prefer the
    # channel *id* (e.g. "C0GAME0001") over "#name" — ids survive channel renames.
    # Falls back to SQUADCAM_SLACK_CHANNEL when unset (or when a clip has no game).
    slack_channel: str | None = None
    # Steam app id, when known. covers.py looks the cover up by it before trying a
    # name search, because a filename token like "Chainedvehicles" finds nothing
    # on SteamGridDB by name. Nullable, so the additive schema step adds it.
    steam_appid: int | None = None


class CoopGroup(SQLModel, table=True):
    """Persisted same-moment group (R9) — cache for group Slack copy + export.

    Query-time `coop.group_of` stays the correlation source of truth; this table
    holds the synthesized group title/caption and the FK members share so a Post
    click can fan out every angle. New table → create_all; `clips.coop_group_id`
    is the additive column (C5).
    """

    __tablename__ = "coop_groups"

    id: int | None = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="games.id", index=True)
    title: str | None = None
    caption: str | None = None
    member_clip_ids: list[int] = Field(default_factory=list, sa_column=Column(JSON))
    synthesized_at: NaiveDatetime | None = None
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Clip(SQLModel, table=True):
    __tablename__ = "clips"

    id: int | None = Field(default=None, primary_key=True)
    owner_user_id: int = Field(foreign_key="users.id", index=True)
    game_id: int | None = Field(default=None, foreign_key="games.id", index=True)
    # FK to coop_groups when this clip is in a same-moment group of 2+. Nullable
    # additive column (C5) — historical pairs with no FK still group at post-time
    # via live group_of.
    coop_group_id: int | None = Field(default=None, foreign_key="coop_groups.id", index=True)

    original_filename: str = Field(index=True)
    original_path: str
    source_tool: SourceTool = SourceTool.UNKNOWN

    capture_time_utc: NaiveDatetime | None = Field(default=None, index=True)
    time_source: TimeSource | None = None
    duration_s: float | None = None

    status: ClipStatus = Field(default=ClipStatus.QUEUED, index=True)
    web_rendition_path: str | None = None
    thumbnail_path: str | None = None
    error: str | None = None

    # C6a: stored title (worker seeds it at the READY flip via export_slack.clip_title;
    # backfill_titles.py does the same for pre-existing READY clips). Nullable so an
    # un-backfilled row still reads correctly — app._clip_dict falls back to the
    # computed title when this is None, same formula the worker would have used.
    title: str | None = None
    caption: str | None = None
    # User-owned free-form tags (C6a, PATCH /api/clips/{id}) — distinct from ai_tags
    # below, which only detection (P3) ever writes. sa_column=Column(JSON) (no
    # nullable=False) keeps this ADD COLUMN-able by C5's additive schema mechanism;
    # existing rows read back None until edited, so callers treat None as [].
    tags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    # Detection-owned tags, written by detect._persist on a valid verdict. Never
    # touched by the user-edit endpoint, and vice versa — keeping the two lists
    # separate is the point.
    ai_tags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    detection_json: dict | None = Field(default=None, sa_column=Column(JSON))
    # What the rendition's audio mix actually applied (process.MixPlan.as_json):
    # the measured loudness, the mic weight, the gain. Both the "why does this
    # sound off" surface and the audio backfill's completion signal — a
    # re-encoded clip always gets a non-null value, degraded modes included
    # (rendition-audio-loudness). Additive nullable JSON column, like detection_json,
    # but `none_as_null` so an unset value is SQL NULL rather than a JSON `null`
    # literal — the backfill's `audio_mix_json IS NULL` predicate has to match both
    # ORM-inserted rows and the rows the additive ALTER TABLE created.
    audio_mix_json: dict | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    # What the process stage ran with and any fallbacks it took (process.process_clip):
    # `{version, encoder, selected, tonemapped, color_transfer, hw_rejected?, fallbacks}`.
    # Additive nullable JSON column, like audio_mix_json.
    process_json: dict | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    # Set whenever detection runs on this clip — on a successful verdict AND on a
    # degrade (DGX down, bad JSON). This, not `detection_json IS NULL`, is the
    # "was detection attempted" predicate: it separates never-tried from
    # tried-and-degraded, so the worker's idle reconcile loop
    # (worker._detect_one_pending) re-runs only genuinely un-attempted READY clips
    # (plus retriable degrades due per detection_next_retry_at) and backfill skips
    # the rest (peer-review C1).
    detection_attempted_at: NaiveDatetime | None = None
    # Detection retry (detection-fallback-resilience): a degraded-but-*retriable*
    # clip (transient DGX/Gemini failure) is re-attempted by the reconcile loop at
    # detection_next_retry_at, up to a bounded backoff budget. Both nullable so
    # db._apply_additive_schema can ADD them live; None next_retry_at means "no
    # retry pending" — never-degraded, permanent failure, or budget exhausted.
    # Written by detect._persist; selected by worker._detect_one_pending.
    detection_retry_count: int | None = None
    detection_next_retry_at: NaiveDatetime | None = None

    # Co-op synced player (coop-synced-player, Phase 3/4) — this clip's start
    # position on its co-op group's shared timeline, group-relative seconds
    # (anchor member = 0). Precedence read at serve-time (app._timeline_offset_s):
    # stored MANUAL (PATCH nudge) > stored AUDIO (coop.link_coop_group's
    # cross-correlation hook) > a computed filename fallback that is never
    # persisted. Additive nullable columns (db.py's _apply_additive_schema) —
    # a clip with none of these still resolves via the fallback.
    sync_offset_s: float | None = None
    sync_offset_source: str | None = None  # "MANUAL" | "AUDIO" | None
    sync_offset_at: NaiveDatetime | None = None
    # What the co-op audio sync attempt recorded (coop._apply_audio_sync_offsets):
    # `{version: 1, at, anchor_clip_id, outcome, sharpness?, min_xcorr?, max_lag_s?, failed_tracks?, detail?}`
    # with outcome one of `audio`, `source_missing`, `probe_failed`, `no_tracks`, `extract_failed`,
    # `below_gate`, `error`, `unavailable`. Additive nullable JSON column, like audio_mix_json.
    sync_json: dict | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))

    # clip-reanalyze: every verdict a reanalysis replaced, oldest first — each
    # entry {replaced_at, request_id, detection_json, title, caption} (detect._persist
    # with history_request_id). The owner's note lives on the clip_edit_requests
    # row, the prior verdict here: one home each. JSON columns carry no mutation
    # tracking, so writers assign a new list, never append in place.
    detection_history: list | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    # HUD event timeline (hud.timeline.read_clip_hud): {version, game, hud_version, fps,
    # reader_s, stats, events, error?}. Nullable additive column; NULL = never read
    # (or nulled by a trim/undo, whose rebuilt rendition starts on a new time origin).
    hud_events_json: dict | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    # Auto editor (auto_edit.run_auto_edit): {version, mode, keep_start, keep_end,
    # head_cut_s, tail_cut_s, reasons, copy_path, copy_duration_s, applied_at, ...} for a
    # live edited copy at media_root/edited/{id}.mp4, or the tombstone {version, skipped}
    # when the stage ran and cut nothing. Boundaries are source time. NULL = the stage
    # never ran. Nullable additive column like hud_events_json.
    edit_json: dict | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    # The poster uploaded as a private Slack file (export_slack.ensure_poster_file) for a
    # Work Object's `preview`, its only reader, because a bot-private file showed as a
    # broken image in a Block Kit card hero: `{file_id, mtime_ns, size}`, the stat of
    # `thumbnail_path` it was uploaded from, so a recut poster re-uploads. On clips, not
    # exports, because every Work Object of the clip (unfurls, channel posts) reuses it.
    # Nullable additive column like edit_json.
    slack_poster_json: dict | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    # Last owner edit (a reanalysis or trim landing). An export posted before it is
    # stale, so the clip can be posted again (export_slack._posted_current).
    edited_at: NaiveDatetime | None = None
    # Publish gate (auto-editor Phase 8, D1): set by worker._publish once the analysis
    # stages (HUD, detection, auto edit) have run, and only then is the clip shown on
    # the web or sent to Slack. NULL on a READY clip = still being analyzed, visible to
    # nobody, the owner included. Not a ClipStatus, because READY keeps meaning
    # "servable" and the pipeline's co-op grouping runs over READY clips. Published
    # implies READY (is_published / PUBLISHED). Nullable additive column; db.init_db
    # backfills the READY rows only on the boot that adds it.
    published_at: NaiveDatetime | None = None

    created_at: NaiveDatetime = Field(default_factory=utcnow)


def is_published(clip: Clip) -> bool:
    """Whether the web and Slack may show this clip (see Clip.published_at)."""
    return clip.status == ClipStatus.READY and clip.published_at is not None


# The SQL form of is_published, for .where(PUBLISHED).
PUBLISHED = and_(
    Clip.status == ClipStatus.READY,  # ty: ignore[invalid-argument-type]
    Clip.published_at.is_not(None),  # ty: ignore[missing-attribute]
)


class EditStatus(StrEnum):
    # The DB stores the NAMES ('QUEUED', …) like every enum column here (AGENTS.md).
    # No CANCELLED: delete refuses while a request is active, and a vanished clip
    # maps to FAILED.
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class ClipEditRequest(SQLModel, table=True):
    """One owner instruction for a clip (clip-reanalyze): a note the worker drains
    into a steered reanalysis, a trim, or both. `clip_edit.run_one_edit_request`
    is the only runner; `status` is what the web box and the DM card render.

    The partial unique index allows one active (QUEUED/RUNNING) request per clip,
    because the web and Slack threads both create requests and a check-then-insert
    alone would let a near-simultaneous pair queue two analyses. New table, so
    create_all builds the index (the additive pass never adds indexes).

    `intent`/`result` are plain JSON columns with no mutation tracking: always
    assign a new dict (`req.result = {**(req.result or {}), "k": v}`), because an
    in-place edit followed by commit() writes nothing.
    """

    __tablename__ = "clip_edit_requests"
    __table_args__ = (
        Index(
            "uq_clip_edit_requests_active",
            "clip_id",
            unique=True,
            sqlite_where=text("status IN ('QUEUED', 'RUNNING')"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    clip_id: int = Field(foreign_key="clips.id", index=True)
    # Rowid-reuse guard, same reason as delete: a request that outlives its clip
    # must never act on whatever row inherits the id.
    original_filename: str
    note: str = ""  # stripped; "" is the plain re-run
    # None: a note (reanalyze and/or trim). "undo_trim": restore the latest trim's
    # pre-trim original (clip_edit.create_undo_request). "auto_edit" / "undo_auto_edit":
    # apply the auto editor's proposed story cut as an edited copy, or serve the
    # untouched rendition again (clip_edit.create_auto_edit_request). Nullable, not defaulted,
    # because the additive schema pass can't add a NOT NULL column to a live table.
    kind: str | None = None
    source: str  # "web" | "slack"
    requested_by_user_id: int | None = Field(default=None, foreign_key="users.id")
    status: EditStatus = Field(default=EditStatus.QUEUED, index=True)
    # Claims since the last create/retry — a request that kills the process twice
    # fails instead of looping (clip_edit.requeue_interrupted).
    attempts: int = 0
    intent: dict | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    result: dict | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    error: str | None = None  # human copy, shown on both surfaces
    # The runner's current step (a clip_edit._STAGE_LABELS key) and its label
    # ("Pulling 40 frames…"), rewritten at each step boundary and rendered by both
    # surfaces while the request is active. Plain columns, not a `result` key,
    # because `result` holds resume markers a Retry keeps while the stage must reset,
    # and a separate column can't clobber (or be clobbered by) the runner's
    # read-merge-write of `result`. Additive nullable columns.
    stage: str | None = None
    stage_label: str | None = None
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    started_at: NaiveDatetime | None = None
    finished_at: NaiveDatetime | None = None


class Export(SQLModel, table=True):
    """A Slack export per clip and target (R6). `target="slack"` is the DM card +
    game-channel Post row, `dm_sent` → `posted` (D6 ladder); `target="slack:bros"`
    is the shared-channel send row, `posted` or `failed` (export_slack.BROS_TARGET).

    `dm_message_ts` is Slack's message timestamp-id for the owner's DM (the handle
    to update that message after the post); `channel` is filled on the post, since
    the target isn't known until the button fires (`export_slack._target_channel`).

    `slack_file_id` / `channel_message_ts` are the video upload's columns: the
    `files_upload_v2` file id and the ts of the share message that upload created
    in the channel (`export_slack._share_ts_from_upload`; a bare upload may return
    none). Both nullable. In the card-alone degraded mode (upload failed, or no
    rendition yet) `slack_file_id` is null and `channel_message_ts` is the card's.
    Additive columns applied live by C5's schema mechanism, not `create_all` alone.
    """

    __tablename__ = "exports"

    id: int | None = Field(default=None, primary_key=True)
    clip_id: int = Field(foreign_key="clips.id", index=True)
    target: str = "slack"  # the export module; "discord" is a future duplicate (D4)
    channel: str | None = None
    dm_message_ts: str | None = None
    slack_file_id: str | None = None
    channel_message_ts: str | None = None
    posted_at: NaiveDatetime | None = None
    # Why the latest DM/channel video upload failed (errors.describe: Slack's error
    # code and message), None once a video went. The card-alone degrade leaves
    # slack_file_id null either way; this keeps the cause the logs would lose.
    # Additive nullable JSON column, like detection_json.
    error_detail: dict | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    status: ExportStatus = Field(default=ExportStatus.DM_SENT, index=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
