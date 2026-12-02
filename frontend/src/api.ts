export interface Clip {
  id: number;
  title: string;
  // Heading text. Always set by the current API; equals `title` when the
  // stored title is not a generated "{game} · {time}" fallback. Optional so
  // a payload from before the field existed still type-checks. Edit, share,
  // and download keep `title`.
  display_title?: string;
  user: string;
  // Owner's id (C6b) — not shown, but it's what the "User" filter chips send back
  // as /api/feed's `user` param; the frontend has no other source for it.
  // Nullable defensively — a null id must never become a filter chip (it would
  // collide with "no filter selected", which is also represented as null).
  user_id: number | null;
  game: string | null;
  capture_time_utc: string | null;
  duration_s: number | null;
  status: string;
  thumbnail_url: string | null;
  rendition_url: string | null;
  // Authenticated capture-file download (often HEVC/HDR). Optional so payloads
  // written before the original endpoint landed still type-check.
  original_url?: string | null;
  original_filename?: string | null;
  caption: string | null;
  tags: string[];
  // Detection-owned — written by detect.py on a valid verdict; [] when none.
  ai_tags: string[];
  // Slack export state (R6). Optional because payloads written before the export
  // endpoint landed omit it — absent reads as "not posted".
  posted?: boolean;
  // Posted, but edited since (clip-reanalyze): `posted` is then false and the
  // Post button reads "Post again", matching the Slack card. Optional for the
  // same back-compat reason as `posted`.
  posted_stale?: boolean;
  // Shared-channel send state, tracked apart from `posted` (a send there never
  // counts as posted to the game channel). Optional for the same reason.
  bros_sent?: boolean;
  bros_sent_stale?: boolean;
  // Same-moment group (C8/R9). null when ungrouped; group_size is 1 for an
  // ungrouped clip (a "group of one"), so `group_size > 1` is the one check
  // a caller needs to decide whether to show the angles badge.
  group_id: number | null;
  group_size: number;
  // Other same-moment clips (C8/R9) — only populated on the single-clip detail
  // response (getClip / patchClip), never on feed rows (feed() computes group_
  // id/size in memory but skips the coop query per row for cost reasons).
  // Optional so a feed-sourced Clip (no coop fetched) type-checks the same way.
  coop?: CoopClip[];
  // Co-op synced player (coop-synced-player-build-brief.md) — this clip's own
  // position on the group's shared timeline, seconds relative to the group
  // anchor (0 = anchor). Only emitted on the detail response alongside `coop`
  // (same reasoning as that field); optional so feed-sourced/pre-Phase-1
  // payloads still type-check. SyncedPlayer treats it as 0 (anchor) when
  // absent — a solo/ungrouped clip has no shared timeline to be offset from.
  sync_offset_s?: number;
  // The auto editor's cut or story proposal (auto-editor), null when nothing was
  // cut or proposed. Optional so payloads from before the field still type-check.
  edit?: ClipAutoEdit | null;
}

/** `Clip.edit` — the backend's `auto_edit.edit_view`. Boundaries are SOURCE time;
 * the two display strings come formatted from the backend (the DM card shows the
 * same ones), with `proposal_span` already on the served copy's clock. */
export interface ClipAutoEdit {
  keep_start: number | null;
  keep_end: number | null;
  reasons: string[] | null;
  /** "auto" (junk cut) or "proposal" (an applied story cut) while a copy was made;
   * null once undone or when only a proposal exists. */
  mode: "auto" | "proposal" | null;
  proposal: {
    keep_start: number;
    keep_end: number;
    story: string;
    story_type: string | null;
    decision: "pending" | "accepted" | "rejected";
    decided_at?: string;
    source?: "slack" | "web";
  } | null;
  /** An edited copy is being served: Undo trim is on offer. */
  live: boolean;
  /** "Trimmed 0:00–0:11: previous life, deploy screen" while `live`, else null. */
  trimmed_text: string | null;
  /** "0:24–0:34" for a pending proposal, else null. */
  proposal_span: string | null;
  /** Where Undo of the live copy goes: "junk" back to the automatic trim (an applied
   * story cut replaced it), "whole" to the untrimmed clip; null with no live copy. */
  undo_to: "junk" | "whole" | null;
}

/** One entry of a clip's `coop` list (C8/R9 rail; also SyncedPlayer's tile
 * list) — another same-moment clip, from a different owner. `offset_s` is
 * signed seconds, `other - this`, so a clip captured after this one is
 * positive (rail copy: `+n.ns` / `−n.ns`); kept for back-compat, unused by
 * the synced player.
 */
export interface CoopClip {
  id: number;
  title: string;
  /** Same shortening as `Clip.display_title`. Optional for older payloads. */
  display_title?: string;
  user: string;
  offset_s: number;
  thumbnail_url: string | null;
  // Co-op synced player fields (build-brief "API contract") — mirror `Clip`'s
  // own rendition_url/duration_s/sync_offset_s so SyncedPlayer can build one
  // N-tile timeline from `[self, ...coop]` without a shape mismatch.
  /** `/api/clips/{id}/rendition` when the sibling has a web rendition, else
   * null — a null tile is skipped from playback and shown as a placeholder. */
  rendition_url: string | null;
  /** Needed for the tile's active-window bounds + shared-timeline length. */
  duration_s: number | null;
  /** Group-relative start on the shared timeline, seconds >= 0 (the group
   * anchor is 0). Precedence MANUAL > AUDIO > filename fallback — always a
   * number per the contract (unlike `Clip.sync_offset_s`, which is optional
   * only because non-detail payloads omit the whole field). */
  sync_offset_s: number;
}

export interface Me {
  gamertag: string;
  real_name: string;
  tz: string;
  login: string;
  /** Whether the clip page offers the shared-channel send button (Slack + its channel configured). */
  bros_enabled?: boolean;
  /** Display name for the shared channel (SQUADCAM_SLACK_BROS_LABEL). */
  bros_label?: string;
}

/** A row from GET /api/games (C6b) — the filter bar's game chips. `cover` is a
 * cache-presence hint, not a guarantee: even `false` is worth an <img> attempt,
 * since that GET is what triggers the fetch-and-cache on the backend. */
export interface Game {
  id: number;
  name: string;
  cover: boolean;
}

/** GET /api/feed query params (C6a/C6b) — all optional and AND'd together. */
export interface FeedParams {
  q?: string;
  game?: number;
  user?: number;
  date_from?: string;
  date_to?: string;
}

export interface PostResult {
  ok: true;
  status: "posted" | "already_posted";
  /** Every clip the export marked Posted — the click target, or all co-op siblings. */
  posted_ids: number[];
}

export interface BrosResult {
  ok: true;
  /** `partial`: some co-op angles went and `failed` names the rest; sending again retries them. */
  status: "sent" | "partial" | "already_sent";
  /** The server's one-line outcome, shown as-is. */
  message: string;
  sent_ids: number[];
  failed: { clip_id: number; reason: string }[];
}

/** An API response that came back non-2xx, carrying the status so callers can pick copy. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function getJson<T>(path: string): Promise<T> {
  const r = await fetch(path);
  if (!r.ok) throw new ApiError(r.status, `${path} ${r.status}`);
  return r.json() as Promise<T>;
}

async function patchJson<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(path, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new ApiError(r.status, `${path} ${r.status}`);
  return r.json() as Promise<T>;
}

export function getFeed(params: FeedParams = {}): Promise<Clip[]> {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") qs.set(key, String(value));
  }
  const suffix = qs.toString();
  return getJson<Clip[]>(suffix ? `/api/feed?${suffix}` : "/api/feed");
}

export function getMe(): Promise<Me> {
  return getJson<Me>("/api/me");
}

export function getClip(id: number): Promise<Clip> {
  return getJson<Clip>(`/api/clips/${id}`);
}

export function getGames(): Promise<Game[]> {
  return getJson<Game[]>("/api/games");
}

/** PATCH /api/clips/{id} body (C7 edit UI) — mirrors the backend's ClipUpdate:
 * every field optional, `ai_tags` deliberately absent (detection-owned). */
export interface ClipEdit {
  title?: string;
  caption?: string | null;
  tags?: string[];
  // Co-op synced player manual-nudge commit (build-brief PATCH contract) —
  // SyncedPlayer is the only caller; it PATCHes the nudged tile's OWN id
  // (self or a coop sibling), not necessarily the clip whose page is open.
  sync_offset_s?: number;
}

export function patchClip(id: number, body: ClipEdit): Promise<Clip> {
  return patchJson<Clip>(`/api/clips/${id}`, body);
}

/** GET /api/games/{id}/cover's URL — an <img src> the caller renders directly
 * and falls back on `onError` (a cache miss or fetch failure 404s). */
export function gameCoverUrl(gameId: number): string {
  return `/api/games/${gameId}/cover`;
}

/** Post a clip to Slack. 200 → posted (or already_posted); 404/409/503 carry a JSON error. */
export async function postClip(id: number): Promise<PostResult> {
  const r = await fetch(`/api/clips/${id}/export`, { method: "POST" });
  const body = (await r.json().catch(() => null)) as
    | (PostResult & { detail?: string; error?: string })
    | null;
  if (!r.ok) {
    throw new ApiError(r.status, body?.detail ?? body?.error ?? `export ${r.status}`);
  }
  const posted_ids =
    Array.isArray(body?.posted_ids) && body.posted_ids.length > 0
      ? body.posted_ids
      : [id];
  return {
    ok: true,
    status: body?.status === "already_posted" ? "already_posted" : "posted",
    posted_ids,
  };
}

/** Send a clip — every co-op angle — to the shared channel. 200 → sent/partial/already_sent;
 * 404/409/502/503 carry the server's human-readable reason as the error message. */
export async function sendClipToBros(id: number): Promise<BrosResult> {
  const r = await fetch(`/api/clips/${id}/export-bros`, { method: "POST" });
  const body = (await r.json().catch(() => null)) as
    | (BrosResult & { detail?: string })
    | null;
  if (!r.ok || !body) {
    throw new ApiError(r.status, body?.detail ?? `export-bros ${r.status}`);
  }
  return body;
}

/** Hard-delete a clip (source capture, rendition, thumbnail, row). 204 → gone;
 * 404/409/500 carry a JSON error. 404 means someone (or a double-click) already
 * removed it, which the caller treats as success.
 *
 * `originalFilename` is required: SQLite reuses rowids, so an id alone can point
 * at a different clip than the one this tab is showing. The server matches it
 * against the row and 409s "clip changed, refresh" when it doesn't. */
export async function deleteClip(id: number, originalFilename: string): Promise<void> {
  const q = `?original_filename=${encodeURIComponent(originalFilename)}`;
  const r = await fetch(`/api/clips/${id}${q}`, { method: "DELETE" });
  if (!r.ok) {
    // Only parse on failure — a 204 has no body, and .json() on it throws.
    const body = (await r.json().catch(() => null)) as
      | { detail?: string; error?: string }
      | null;
    throw new ApiError(r.status, body?.detail ?? body?.error ?? `delete ${r.status}`);
  }
}

export type EditRequestStatus = "queued" | "running" | "done" | "failed";

/** A clip edit request (clip-reanalyze) — the owner's note, queued for the
 * worker. `trim` is the parsed, keyframe-snapped cut (null for a reanalysis).
 * `trim_span` ("0:10.0–0:18.0", once the cut is pinned) and `trim_result` (the
 * "Trimmed to …" line, once it landed) come formatted from the backend, the same
 * strings the Slack card shows. `result` is the runner's resume markers
 * (`trim_applied`, `reanalyzed`, …), open-ended because the backend grows it per
 * phase. */
export interface EditRequest {
  id: number;
  clip_id: number;
  /** null: a note (reanalyze and/or trim). "undo_trim": an Undo, whose
   * `trim_result` is "Trim undone. Back to 45.0s" once the original is back.
   * "auto_edit" / "undo_auto_edit": the auto editor's Apply (the story proposal
   * as an edited copy) and its Undo; neither reanalyzes. */
  kind: "undo_trim" | "auto_edit" | "undo_auto_edit" | null;
  /** An "undo_auto_edit"'s target pinned at create ("junk" or "whole"), else null. */
  undo_to?: "junk" | "whole" | null;
  status: EditRequestStatus;
  note: string;
  trim: {
    start_s: number;
    end_s: number;
    snapped_start_s: number;
    source_duration_s: number;
  } | null;
  trim_span: string | null;
  trim_result: string | null;
  /** The note read like a trim but nothing was cut: `trim_result` says why
   * ("Not trimmed: 0:14.0–0:25.0 runs past the clip's end…"), shown as a warning. */
  trim_dropped: boolean;
  error: string | null;
  /** The runner's current step and its label ("Pulling 40 frames…"), rewritten
   * as the backend progresses; null while queued (and on rows from before stages). */
  stage: string | null;
  stage_label: string | null;
  created_at: string | null;
  finished_at: string | null;
  result: {
    trim_applied?: boolean;
    restored?: boolean;
    reanalyzed?: boolean;
    duration_before?: number;
    duration_after?: number;
    [key: string]: unknown;
  } | null;
  /** Offer "Undo trim": true only on the latest request, right after a trim or
   * an Undo while the pre-trim backup exists (the backend's `undo_target`). */
  undo_available: boolean;
}

/** postClip's error pattern for the edit-request routes: a non-2xx throws an
 * ApiError carrying the server's `detail`. A FastAPI 422 validation `detail` is
 * a list, not copy, so only a string detail is surfaced. */
async function editRequestFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  const body = (await r.json().catch(() => null)) as unknown;
  if (!r.ok) {
    const detail = (body as { detail?: unknown } | null)?.detail;
    throw new ApiError(r.status, typeof detail === "string" ? detail : `${path} ${r.status}`);
  }
  return body as T;
}

/** Queue the owner's note (202): a reanalysis, a trim, or both, as the backend
 * parses it. `originalFilename` is the rowid-reuse guard, as on delete; an
 * empty note is the plain re-run. */
export function createEditRequest(
  id: number,
  originalFilename: string,
  note: string,
): Promise<EditRequest> {
  return editRequestFetch<EditRequest>(`/api/clips/${id}/edit-requests`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ note, original_filename: originalFilename }),
  });
}

/** The clip's newest edit request, or null when it has none. */
export function getLatestEditRequest(id: number): Promise<EditRequest | null> {
  return editRequestFetch<EditRequest | null>(`/api/clips/${id}/edit-requests/latest`);
}

/** Re-queue a failed request, keeping what already landed. */
export function retryEditRequest(id: number, rid: number): Promise<EditRequest> {
  return editRequestFetch<EditRequest>(`/api/clips/${id}/edit-requests/${rid}/retry`, {
    method: "POST",
  });
}

// Co-op rail offset copy (G5, DESIGN.md § Clip Detail): human relative time —
// "1:47 later" / "0:52 earlier" (m:ss, minutes unpadded), from the signed
// `offset_s` (other − this): positive = the other clip is later. Sub-second
// deltas round to "same moment" (two captures within the same second).
export function formatOffset(offsetS: number): string {
  const rounded = Math.round(offsetS);
  if (rounded === 0) return "same moment";
  const abs = Math.abs(rounded);
  const clock = `${Math.floor(abs / 60)}:${(abs % 60).toString().padStart(2, "0")}`;
  return rounded > 0 ? `${clock} later` : `${clock} earlier`;
}

export function formatDuration(s: number | null): string {
  if (s == null) return "";
  // Round the TOTAL seconds first — rounding the modulo remainder (`s % 60`)
  // could yield 60 (e.g. 59.6 → "0:60"). Round once, then split.
  const total = Math.round(s);
  const m = Math.floor(total / 60);
  const sec = total % 60;
  return `${m}:${sec.toString().padStart(2, "0")}`;
}

// Relative capture-time (DESIGN uses "2 days ago"), from a UTC ISO string.
export function relativeTime(iso: string | null): string {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  const diff = Date.now() - then;
  const sec = Math.round(diff / 1000);
  const min = Math.round(sec / 60);
  const hr = Math.round(min / 60);
  const day = Math.round(hr / 24);
  if (sec < 60) return "just now";
  if (min < 60) return `${min}m ago`;
  if (hr < 24) return `${hr}h ago`;
  if (day < 30) return `${day}d ago`;
  return new Date(iso).toLocaleDateString();
}

/** Two-letter mark for a hex avatar (or a game's generated tile): the name's
 * capitals, else its first two chars. */
export function initials(name: string): string {
  const caps = name.match(/[A-Z]/g);
  if (caps && caps.length >= 2) return caps.slice(0, 2).join("");
  return name.slice(0, 2).toUpperCase();
}

/** Deterministic gradient for a game's generated-tile fallback (C6b, no cover
 * cached/available) — hashed from the name so the same game always gets the
 * same look, and different games are visually distinct at a glance. */
export function gameTileGradient(name: string): string {
  let hash = 0;
  for (let i = 0; i < name.length; i++) hash = (hash * 31 + name.charCodeAt(i)) >>> 0;
  const hue = hash % 360;
  return `linear-gradient(135deg, hsl(${hue}, 42%, 26%), hsl(${(hue + 40) % 360}, 42%, 15%))`;
}

/** Queue an Undo of the clip's latest trim (202): the backend restores the
 * pre-trim original, rebuilds, and re-runs the analysis. 409 when there's no trim
 * to undo or a request is already running. */
export function undoTrim(id: number, originalFilename: string): Promise<EditRequest> {
  return editRequestFetch<EditRequest>(`/api/clips/${id}/edit-requests/undo-trim`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ original_filename: originalFilename }),
  });
}

export type AutoEditAction = "apply" | "undo" | "keep";

/** The auto editor's buttons (POST /api/clips/{id}/auto-edit). "apply" (Trim) and
 * "undo" (Undo trim) queue a request (202) to poll like a trim; "keep" (Keep
 * whole) records the rejection at once and returns the clip's new `edit`. */
export function autoEdit(
  id: number,
  originalFilename: string,
  action: "keep",
): Promise<{ edit: ClipAutoEdit | null }>;
export function autoEdit(
  id: number,
  originalFilename: string,
  action: "apply" | "undo",
): Promise<EditRequest>;
export function autoEdit(
  id: number,
  originalFilename: string,
  action: AutoEditAction,
): Promise<EditRequest | { edit: ClipAutoEdit | null }> {
  return editRequestFetch(`/api/clips/${id}/auto-edit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, original_filename: originalFilename }),
  });
}
