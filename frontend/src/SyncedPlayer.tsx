import {
  type ChangeEvent,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Toggle } from "@base-ui/react/toggle";
import { ToggleGroup } from "@base-ui/react/toggle-group";
import { type Clip, type CoopClip, patchClip } from "./api";
import { IconFullscreen, IconFullscreenExit, IconPause, IconPlay, IconVolume, IconVolumeOff } from "./icons";
import { formatTime } from "./VideoPlayer";

/** Co-op synced player (coop-synced-player-build-brief.md — the frozen
 * contract). N native `<video>` tiles of one game moment (different POVs) on a
 * single shared timeline. Clock model (2026-09-01 wall-clock refactor, post
 * 3-way review): the timebase is the currently-AUDIBLE tile — it free-runs at
 * native rate (clean audio) and is always an *active* tile, so the timeline is
 * never capped by any one clip's duration; a wall-clock (rAF) bridges gaps when
 * no tile is audible. Every tile is a follower drift-corrected toward
 * `sharedTime − offset` (the audible tile self-corrects to zero drift). Replaces
 * <VideoPlayer> on ClipDetail whenever a clip has co-op siblings (angles > 1).
 */

export interface SyncTile {
  id: number;
  title: string;
  user: string;
  renditionUrl: string | null;
  /** Waiting-state still. Null when this angle has no thumbnail yet. */
  thumbnailUrl: string | null;
  durationS: number | null;
  /** Group-relative start on the shared timeline, seconds (>= 0; the anchor
   * tile sits at exactly 0). */
  syncOffsetS: number;
}

type Layout = "pip" | "side" | "stack" | "focus";
const LAYOUTS: Layout[] = ["pip", "side", "stack", "focus"];
const LAYOUT_LABEL: Record<Layout, string> = { pip: "PiP", side: "Side", stack: "Stack", focus: "Focus" };

const FRAME_S = 1 / 60; // nudge ± step
const WINDOW_MARGIN_S = 0.05; // active-window slack (prototype's durA + 0.05)
const DRIFT_HARD_SEEK_S = 0.08; // >this: hard-seek a follower back into sync
const DRIFT_TRIM_S = 1 / 30; // ~33ms: below hard-seek, gently trim playbackRate
const TRIM_GAIN = 0.5;
const TRIM_MAX = 0.08; // clamp playbackRate correction to ±8%
const DISPLAY_TICK_MS = 100; // how often the loop pushes displayTime into React
const NUDGE_RANGE_S = 15; // ± seconds either side of a tile's committed offset

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/** Build the tile list from `[current clip, ...coop]` — the current clip carries
 * its own sync_offset_s/duration_s/rendition_url per the contract, defaulting a
 * missing sync_offset_s to 0. */
function buildTiles(clip: Clip, coop: CoopClip[]): SyncTile[] {
  const self: SyncTile = {
    id: clip.id,
    title: clip.display_title ?? clip.title,
    user: clip.user,
    renditionUrl: clip.rendition_url,
    thumbnailUrl: clip.thumbnail_url,
    durationS: clip.duration_s,
    syncOffsetS: clip.sync_offset_s ?? 0,
  };
  const others: SyncTile[] = coop.map((c) => ({
    id: c.id,
    title: c.display_title ?? c.title,
    user: c.user,
    renditionUrl: c.rendition_url,
    thumbnailUrl: c.thumbnail_url,
    durationS: c.duration_s,
    syncOffsetS: c.sync_offset_s,
  }));
  return [self, ...others];
}

/** The group anchor — earliest-starting tile (sync_offset_s === 0 by
 * construction). Used only as the auto-feature default (the plays-first tile);
 * it is NOT the clock master (there is no master). Ties break to array order. */
function pickAnchorId(tiles: SyncTile[]): number {
  let best = tiles[0];
  for (const t of tiles) if (t.syncOffsetS < best.syncOffsetS) best = t;
  return best.id;
}

// Pure helpers shared between render (from displayTime) and the rAF loop (from
// sharedTimeRef, via latestRef) — no closures, so both read identical logic.
function tileOffset(
  tile: SyncTile,
  liveOffsets: Record<number, number>,
  committedOverrides: Record<number, number>,
): number {
  return liveOffsets[tile.id] ?? committedOverrides[tile.id] ?? tile.syncOffsetS;
}

function tileDuration(tile: SyncTile, durationOverrides: Record<number, number>): number | null {
  return tile.durationS ?? durationOverrides[tile.id] ?? null;
}

/** [start, end] on the shared timeline; end is +Infinity when duration is
 * unknown (no server duration_s and metadata hasn't loaded yet). */
function activeWindow(offset: number, duration: number | null): [number, number] {
  return [offset, duration == null ? Number.POSITIVE_INFINITY : offset + duration];
}

function timelineLenOf(
  tiles: SyncTile[],
  liveOffsets: Record<number, number>,
  committedOverrides: Record<number, number>,
  durationOverrides: Record<number, number>,
): number {
  let maxEnd = 0;
  for (const t of tiles) {
    const offset = tileOffset(t, liveOffsets, committedOverrides);
    const duration = tileDuration(t, durationOverrides) ?? 0;
    maxEnd = Math.max(maxEnd, offset + duration);
  }
  return maxEnd > 0 ? maxEnd : 1;
}

/** Playable tiles whose active window contains `sharedTime`. */
function computeActiveIds(
  sharedTime: number,
  tiles: SyncTile[],
  liveOffsets: Record<number, number>,
  committedOverrides: Record<number, number>,
  durationOverrides: Record<number, number>,
): Set<number> {
  const active = new Set<number>();
  for (const tile of tiles) {
    if (tile.renditionUrl == null) continue;
    const offset = tileOffset(tile, liveOffsets, committedOverrides);
    const duration = tileDuration(tile, durationOverrides);
    const [start, end] = activeWindow(offset, duration);
    if (sharedTime >= start - WINDOW_MARGIN_S && sharedTime <= end + WINDOW_MARGIN_S) active.add(tile.id);
  }
  return active;
}

/** The audible tile: the chosen audio source if it's active, else the anchor if
 * active, else any active tile — so there is always sound while a window is
 * open. Returns null only in a gap (no active tile). This tile is also the clock
 * timebase. */
function computeAudibleId(
  active: Set<number>,
  tiles: SyncTile[],
  audioChoiceId: number,
  anchorId: number,
): number | null {
  if (active.has(audioChoiceId)) return audioChoiceId;
  if (active.has(anchorId)) return anchorId;
  const first = tiles.find((t) => t.renditionUrl != null && active.has(t.id));
  return first?.id ?? null;
}

/** The auto-featured (big) tile: the OPENED clip once its window is active, else
 * the anchor if it's active, else the first active playable tile, else the
 * anchor as a last resort (a manual pick overrides this entirely). Gating on
 * "active" avoids featuring a black/placeholder tile (review B5/#3). */
function computeDesiredFg(active: Set<number>, tiles: SyncTile[], openedId: number, anchorId: number): number {
  const opened = tiles.find((t) => t.id === openedId);
  if (opened?.renditionUrl != null && active.has(openedId)) return openedId;
  const anchor = tiles.find((t) => t.id === anchorId);
  if (anchor?.renditionUrl != null && active.has(anchorId)) return anchorId;
  const first = tiles.find((t) => t.renditionUrl != null && active.has(t.id));
  return first?.id ?? anchorId;
}

function formatNudge(seconds: number): string {
  return `${seconds.toFixed(2)}s`;
}

type LatestSnapshot = {
  tiles: SyncTile[];
  anchorId: number;
  openedId: number;
  audioChoiceId: number;
  liveOffsets: Record<number, number>;
  committedOverrides: Record<number, number>;
  durationOverrides: Record<number, number>;
  isDragging: boolean;
};

export default function SyncedPlayer({
  clip,
  coop,
  onUpdated,
}: {
  clip: Clip;
  /** Hydrated same-moment siblings, via ClipDetail: ClipModal passes its hydrated
   * `detail.coop` (that `detail` is also the `clip` here); ClipPage passes
   * `clip.coop`. */
  coop: CoopClip[];
  /** Wired to ClipDetail's `onUpdated`. Called only when a committed nudge
   * belongs to THIS clip (self tile) so its sync_offset_s stays fresh. */
  onUpdated: (clip: Clip) => void;
}) {
  const tiles = useMemo(() => buildTiles(clip, coop), [clip, coop]);
  // Thumbnail ids whose image failed to load. A failed still leaves the tile
  // black rather than showing a broken-image icon.
  const [hiddenPosters, setHiddenPosters] = useState<ReadonlySet<number>>(() => new Set());
  const anchorId = useMemo(() => pickAnchorId(tiles), [tiles]);
  const openedId = clip.id; // auto-feature target once its window opens
  const playableTiles = useMemo(() => tiles.filter((t) => t.renditionUrl != null), [tiles]);
  const nudgeCandidates = useMemo(
    () => playableTiles.filter((t) => t.id !== anchorId),
    [playableTiles, anchorId],
  );

  // The `.cv__sync` wrapper (stage + transport) — fullscreen target so the
  // COMPOSED view goes fullscreen, not a single `<video>` tile (a native FS on
  // one tile is why the teammate's fullscreen "didn't work").
  const syncRef = useRef<HTMLDivElement | null>(null);
  const videoRefs = useRef<Map<number, HTMLVideoElement>>(new Map());
  const refCallbacks = useRef<Map<number, (el: HTMLVideoElement | null) => void>>(new Map());
  // Once the viewer picks a featured tile / audio source, that control stops
  // auto-following. Featured and audio are independent (Devon 2026-09-01).
  const userChoseForeground = useRef(false);
  const userChoseAudio = useRef(false);
  function getVideoRef(id: number) {
    let fn = refCallbacks.current.get(id);
    if (!fn) {
      fn = (el) => {
        if (el) {
          el.muted = true; // safe default until the mute effect routes audio
          videoRefs.current.set(id, el);
        } else {
          videoRefs.current.delete(id);
        }
      };
      refCallbacks.current.set(id, fn);
    }
    return fn;
  }

  const [layout, setLayout] = useState<Layout>("pip");
  const [foregroundId, setForegroundId] = useState<number>(anchorId);
  const [audioChoiceId, setAudioChoiceId] = useState<number>(anchorId);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [displayTime, setDisplayTime] = useState(0);
  const [durationOverrides, setDurationOverrides] = useState<Record<number, number>>({});
  const [liveOffsets, setLiveOffsets] = useState<Record<number, number>>({});
  const [committedOverrides, setCommittedOverrides] = useState<Record<number, number>>({});
  const [nudgeTargetId, setNudgeTargetId] = useState<number | null>(() => nudgeCandidates[0]?.id ?? null);
  const [nudgeSaving, setNudgeSaving] = useState(false);
  const [nudgeError, setNudgeError] = useState<string | null>(null);

  // Drop every cached timing override when a served rendition changes (its URL
  // carries the file's mtime): an auto-edit Apply/Undo or a trim swaps the video,
  // and the API's offsets and durations shift with the head cut, so an override
  // saved under the old rendition would pin the old clock.
  const renditionKey = tiles.map((t) => `${t.id}:${t.renditionUrl ?? ""}`).join("|");
  const [overridesKey, setOverridesKey] = useState(renditionKey);
  if (overridesKey !== renditionKey) {
    setOverridesKey(renditionKey);
    setCommittedOverrides({});
    setLiveOffsets({});
    setDurationOverrides({});
  }

  const timelineLen = useMemo(
    () => timelineLenOf(tiles, liveOffsets, committedOverrides, durationOverrides),
    [tiles, liveOffsets, committedOverrides, durationOverrides],
  );

  // Display-time-derived state (review: derive in render, don't push from a
  // timer). `displayTime` is updated ~10fps by the rAF loop while playing and
  // directly by seeks, so these track playback without their own state.
  const activeIds = useMemo(
    () => computeActiveIds(displayTime, tiles, liveOffsets, committedOverrides, durationOverrides),
    [displayTime, tiles, liveOffsets, committedOverrides, durationOverrides],
  );
  const audibleId = useMemo(
    () => computeAudibleId(activeIds, tiles, audioChoiceId, anchorId),
    [activeIds, tiles, audioChoiceId, anchorId],
  );
  const desiredFg = useMemo(
    () => computeDesiredFg(activeIds, tiles, openedId, anchorId),
    [activeIds, tiles, openedId, anchorId],
  );

  // latestRef: the plain-data snapshot the rAF loop reads so it never closes
  // over stale state. Only fields the loop needs (no master/foreground — the
  // loop derives audible/active itself from sharedTimeRef).
  const sharedTimeRef = useRef(0);
  const latestRef = useRef<LatestSnapshot>({
    tiles,
    anchorId,
    openedId,
    audioChoiceId,
    liveOffsets,
    committedOverrides,
    durationOverrides,
    isDragging,
  });
  useEffect(() => {
    latestRef.current = {
      tiles,
      anchorId,
      openedId,
      audioChoiceId,
      liveOffsets,
      committedOverrides,
      durationOverrides,
      isDragging,
    };
  });

  useEffect(() => {
    if (nudgeTargetId == null && nudgeCandidates.length > 0) setNudgeTargetId(nudgeCandidates[0].id);
  }, [nudgeCandidates, nudgeTargetId]);

  // Audio defaults to the anchor until the viewer picks a source; re-evaluates
  // when late coop hydration changes the anchor.
  useEffect(() => {
    if (!userChoseAudio.current) setAudioChoiceId(anchorId);
  }, [anchorId]);

  // Auto-feature: follow `desiredFg` (opened clip once active, else anchor)
  // until the viewer picks a Featured tile. Same-value bailout in the updater
  // avoids a redundant render.
  useEffect(() => {
    if (!userChoseForeground.current) setForegroundId((cur) => (cur === desiredFg ? cur : desiredFg));
  }, [desiredFg]);

  // Route audio: mute every tile except the audible one. Keyed on the derived
  // audibleId (+ tiles, so a freshly-mounted video gets muted correctly).
  useEffect(() => {
    for (const tile of tiles) {
      const video = videoRefs.current.get(tile.id);
      if (video) video.muted = tile.id !== audibleId;
    }
  }, [audibleId, tiles]);

  // Keep the fullscreen icon in sync with the actual state — covers Esc/F11 and
  // any exit the button didn't initiate (mirrors VideoPlayer's listener).
  useEffect(() => {
    const root = syncRef.current;
    if (!root) return;
    const sync = () => setIsFullscreen(document.fullscreenElement === root);
    sync();
    document.addEventListener("fullscreenchange", sync);
    return () => document.removeEventListener("fullscreenchange", sync);
  }, []);

  // The clock engine: a wall-clock rAF loop that runs only while playing. Each
  // frame it (1) advances sharedTime — tracking the audible tile's currentTime
  // when it's playing (clean audio, and it can't cap the timeline), else a
  // wall-clock delta to bridge gaps; (2) drift-corrects every follower toward
  // `sharedTime − offset` (the audible tile self-corrects to ~0 drift, so it is
  // never rate-adjusted or seeked); (3) throttles displayTime into React.
  useEffect(() => {
    if (!isPlaying) return;
    let raf = 0;
    let lastWall = performance.now();
    let lastDisplay = 0;

    function frame(now: number) {
      const L = latestRef.current;
      if (L.isDragging) {
        lastWall = now;
        raf = requestAnimationFrame(frame);
        return;
      }
      const active = computeActiveIds(
        sharedTimeRef.current,
        L.tiles,
        L.liveOffsets,
        L.committedOverrides,
        L.durationOverrides,
      );
      const audId = computeAudibleId(active, L.tiles, L.audioChoiceId, L.anchorId);
      const audTile = audId != null ? L.tiles.find((t) => t.id === audId) : undefined;
      const audVideo = audId != null ? videoRefs.current.get(audId) : undefined;
      if (audTile && audVideo && !audVideo.paused && !audVideo.ended) {
        // Timebase = the audible tile's own clock (never rate-adjusted).
        sharedTimeRef.current = audVideo.currentTime + tileOffset(audTile, L.liveOffsets, L.committedOverrides);
      } else {
        // No audible tile playing (gap, or still spinning up) — bridge by wall time.
        sharedTimeRef.current += (now - lastWall) / 1000;
      }
      lastWall = now;

      const tl = timelineLenOf(L.tiles, L.liveOffsets, L.committedOverrides, L.durationOverrides);
      if (sharedTimeRef.current >= tl) {
        sharedTimeRef.current = tl;
        for (const tile of L.tiles) videoRefs.current.get(tile.id)?.pause();
        setDisplayTime(tl);
        setIsPlaying(false); // stops the loop via the effect cleanup
        return;
      }

      for (const tile of L.tiles) {
        if (tile.renditionUrl == null) continue;
        const video = videoRefs.current.get(tile.id);
        if (!video) continue;
        const offset = tileOffset(tile, L.liveOffsets, L.committedOverrides);
        const duration = tileDuration(tile, L.durationOverrides);
        const [start, end] = activeWindow(offset, duration);
        const inWindow =
          sharedTimeRef.current >= start - WINDOW_MARGIN_S && sharedTimeRef.current <= end + WINDOW_MARGIN_S;
        if (!inWindow) {
          if (!video.paused) video.pause();
          continue;
        }
        const local = clamp(sharedTimeRef.current - offset, 0, duration ?? Number.POSITIVE_INFINITY);
        const drift = video.currentTime - local;
        if (Math.abs(drift) > DRIFT_HARD_SEEK_S) {
          video.currentTime = local; // also clears `ended`, so the play() below resumes from `local`, not 0
          video.playbackRate = 1;
        } else if (Math.abs(drift) > DRIFT_TRIM_S) {
          video.playbackRate = clamp(1 - drift * TRIM_GAIN, 1 - TRIM_MAX, 1 + TRIM_MAX);
        } else {
          video.playbackRate = 1;
        }
        // `!video.ended` guard: play() on an ended element seeks it to 0 (spec),
        // which would flash the first frame; a meaningfully-behind ended tile
        // was already hard-seeked (clearing `ended`) just above (review B2).
        if (video.paused && !video.ended) void video.play().catch(() => {});
      }

      if (now - lastDisplay >= DISPLAY_TICK_MS) {
        lastDisplay = now;
        setDisplayTime(sharedTimeRef.current);
      }
      raf = requestAnimationFrame(frame);
    }

    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [isPlaying]);

  /** Seek all tiles to a shared-timeline position; pauses tiles outside their
   * window. Works with no master — any position up to timelineLen is reachable. */
  function seekSharedTime(target: number) {
    const clampedTarget = clamp(target, 0, timelineLen);
    sharedTimeRef.current = clampedTarget;
    setDisplayTime(clampedTarget);
    for (const tile of tiles) {
      const video = videoRefs.current.get(tile.id);
      if (!video || tile.renditionUrl == null) continue;
      const offset = tileOffset(tile, liveOffsets, committedOverrides);
      const duration = tileDuration(tile, durationOverrides);
      const [start, end] = activeWindow(offset, duration);
      if (clampedTarget >= start - WINDOW_MARGIN_S && clampedTarget <= end + WINDOW_MARGIN_S) {
        video.currentTime = clamp(clampedTarget - offset, 0, duration ?? Number.POSITIVE_INFINITY);
      } else if (!video.paused) {
        video.pause();
      }
    }
  }

  function togglePlay() {
    if (playableTiles.length === 0) return;
    if (isPlaying) {
      for (const tile of tiles) videoRefs.current.get(tile.id)?.pause();
      setIsPlaying(false);
      return;
    }
    // Restart from the top if we're parked at the end.
    if (sharedTimeRef.current >= timelineLen - WINDOW_MARGIN_S) {
      sharedTimeRef.current = 0;
      setDisplayTime(0);
    }
    // Kick the in-window tiles off inside the click (user gesture → audio can play).
    for (const tile of tiles) {
      if (tile.renditionUrl == null) continue;
      const video = videoRefs.current.get(tile.id);
      if (!video) continue;
      const offset = tileOffset(tile, liveOffsets, committedOverrides);
      const duration = tileDuration(tile, durationOverrides);
      const [start, end] = activeWindow(offset, duration);
      if (sharedTimeRef.current >= start - WINDOW_MARGIN_S && sharedTimeRef.current <= end + WINDOW_MARGIN_S) {
        video.currentTime = clamp(sharedTimeRef.current - offset, 0, duration ?? Number.POSITIVE_INFINITY);
        void video.play().catch(() => {});
      }
    }
    setIsPlaying(true);
  }

  // Fullscreen the whole composed view (`.cv__sync` = stage + transport), so
  // every tile and the controls stay reachable — unlike a native FS on one tile.
  async function toggleFullscreen() {
    const root = syncRef.current;
    if (!root) return;
    try {
      if (document.fullscreenElement === root) {
        if (document.exitFullscreen) await document.exitFullscreen();
        return;
      }
      if (root.requestFullscreen) await root.requestFullscreen();
    } catch {
      // Denied request (no transient activation, permissions-policy) is a safe
      // no-op — same posture as the video.play() catches in the clock loop.
    }
  }

  function handleScrubChange(event: ChangeEvent<HTMLInputElement>) {
    seekSharedTime((Number(event.target.value) / 1000) * timelineLen);
  }

  // Pointer capture + cancel/lost handlers so a drag released off the slider
  // still clears isDragging (review B3 — otherwise the clock freezes forever).
  function startDrag(event: ReactPointerEvent<HTMLInputElement>) {
    setIsDragging(true);
    event.currentTarget.setPointerCapture?.(event.pointerId);
    for (const tile of tiles) videoRefs.current.get(tile.id)?.pause();
  }
  function endDrag() {
    setIsDragging(false);
  }

  const nudgeTile = nudgeTargetId != null ? tiles.find((t) => t.id === nudgeTargetId) : undefined;
  const nudgeBase = nudgeTile ? (committedOverrides[nudgeTile.id] ?? nudgeTile.syncOffsetS) : 0;
  const nudgeValue = nudgeTile ? (liveOffsets[nudgeTile.id] ?? nudgeBase) : 0;
  const nudgeDirty = nudgeTile != null && nudgeValue !== nudgeBase;
  const nudgeRange: [number, number] = [Math.max(0, nudgeBase - NUDGE_RANGE_S), nudgeBase + NUDGE_RANGE_S];

  function adjustNudge(delta: number) {
    if (nudgeTargetId == null) return;
    setLiveOffsets((prev) => ({
      ...prev,
      [nudgeTargetId]: Math.max(0, (prev[nudgeTargetId] ?? nudgeBase) + delta),
    }));
  }

  // Reset/commit DELETE the liveOffsets key (not write the base value): a
  // lingering value re-creates the offset-shadow bug class — it would mask a
  // later AUDIO recompute or another session's MANUAL patch (review B4).
  function clearLiveOffset(id: number) {
    setLiveOffsets((prev) => {
      if (!(id in prev)) return prev;
      const { [id]: _drop, ...rest } = prev;
      return rest;
    });
  }

  function resetNudge() {
    if (nudgeTargetId != null) clearLiveOffset(nudgeTargetId);
  }

  async function commitNudge() {
    if (nudgeTargetId == null) return;
    const targetId = nudgeTargetId;
    const value = liveOffsets[targetId] ?? nudgeBase;
    setNudgeSaving(true);
    setNudgeError(null);
    try {
      const patched = await patchClip(targetId, { sync_offset_s: value });
      const persisted = patched.sync_offset_s ?? value;
      setCommittedOverrides((prev) => ({ ...prev, [targetId]: persisted }));
      clearLiveOffset(targetId);
      if (patched.id === clip.id) onUpdated(patched);
    } catch {
      setNudgeError("Couldn't save the offset. Try again.");
    } finally {
      setNudgeSaving(false);
    }
  }

  // Featured vs. inset is a CSS class only — every tile stays a direct child of
  // the stage in a STABLE order (never reparented), so changing the featured
  // tile / layout / seeking never remounts a <video> and never resets playback.
  const insetOrder = tiles.filter((t) => t.id !== foregroundId).map((t) => t.id);

  function renderTile(tile: SyncTile) {
    const isFg = tile.id === foregroundId;
    const isPlaceholder = tile.renditionUrl == null;
    const isInactive = !isPlaceholder && !activeIds.has(tile.id);
    const isAudible = tile.id === audibleId;
    const insetIndex = insetOrder.indexOf(tile.id);
    const tOffset = tileOffset(tile, liveOffsets, committedOverrides);
    const beforeStart = displayTime < tOffset;
    // Countdown 5→1 as this tile's window approaches. Only while playing —
    // displayTime ticks ~10fps in the rAF loop, so the number counts itself down
    // with no extra timer; paused-before-start keeps the static "starts m:ss".
    const secondsToStart = tOffset - displayTime;
    const showCountdown = beforeStart && isPlaying && secondsToStart <= 5;
    const countdownN = Math.ceil(secondsToStart);
    // Ended tiles are inactive but not beforeStart, so they stay black.
    const showPoster =
      isInactive && beforeStart && tile.thumbnailUrl != null && !hiddenPosters.has(tile.id);
    const classes = [
      "cv__sync-tile",
      isFg && "is-fg",
      isInactive && "is-inactive",
      isPlaceholder && "is-placeholder",
    ]
      .filter(Boolean)
      .join(" ");
    return (
      <div
        key={tile.id}
        className={classes}
        style={{ "--inset-i": insetIndex < 0 ? 0 : insetIndex } as CSSProperties}
      >
        <span className="cv__sync-tag">
          {tile.title} · {tile.user}
        </span>
        {!isPlaceholder && (
          <span className="cv__sync-audio" aria-hidden="true">
            {isAudible ? <IconVolume size={13} /> : <IconVolumeOff size={13} />}
          </span>
        )}
        {isPlaceholder ? (
          <div className="cv__sync-tile__placeholder">No rendition yet</div>
        ) : (
          <>
            <video
              ref={getVideoRef(tile.id)}
              className="cv__sync-tile__video"
              src={tile.renditionUrl ?? undefined}
              playsInline
              preload="auto"
              onLoadedMetadata={(event) => {
                if (tile.durationS != null) return;
                const d = event.currentTarget.duration;
                if (Number.isFinite(d)) setDurationOverrides((prev) => ({ ...prev, [tile.id]: d }));
              }}
            />
            {showPoster && (
              <img
                className="cv__sync-tile__poster"
                src={tile.thumbnailUrl ?? undefined}
                alt=""
                onError={() =>
                  setHiddenPosters((prev) => {
                    const next = new Set(prev);
                    next.add(tile.id);
                    return next;
                  })
                }
              />
            )}
            {isInactive && (
              <div className={showPoster ? "cv__sync-tile__wait has-poster" : "cv__sync-tile__wait"}>
                {showCountdown ? (
                  // aria-label so a screen reader announces "starts in 4", not a bare "4".
                  <span className="cv__sync-tile__countdown" aria-label={`starts in ${countdownN}`}>
                    {countdownN}
                  </span>
                ) : beforeStart ? (
                  `starts ${formatTime(tOffset)}`
                ) : (
                  "clip ended"
                )}
              </div>
            )}
          </>
        )}
      </div>
    );
  }

  const scrubValue = timelineLen > 0 ? clamp(Math.round((displayTime / timelineLen) * 1000), 0, 1000) : 0;

  return (
    <div className="cv__sync" ref={syncRef}>
      <div className={`cv__sync-stage cv__sync-stage--${layout}`}>{tiles.map((t) => renderTile(t))}</div>

      <div className="cv__sync-bar">
        <div className="cv__sync-row">
          <button
            type="button"
            className="cv__sync-play"
            onClick={togglePlay}
            disabled={playableTiles.length === 0}
            aria-label={isPlaying ? "Pause" : "Play"}
          >
            {isPlaying ? <IconPause size={18} /> : <IconPlay size={18} />}
          </button>
          <span className="cv__sync-clock">
            {formatTime(displayTime)} / {formatTime(timelineLen)}
          </span>
          <span className="cv__sync-scrubwrap">
            <input
              type="range"
              className="cv__sync-scrub"
              min={0}
              max={1000}
              step={1}
              value={scrubValue}
              onChange={handleScrubChange}
              onPointerDown={startDrag}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              onLostPointerCapture={endDrag}
              disabled={playableTiles.length === 0}
              aria-label="Seek all tiles"
            />
            <span className="cv__sync-windows" aria-hidden="true">
              {playableTiles.map((t, i) => {
                const offset = tileOffset(t, liveOffsets, committedOverrides);
                const duration = tileDuration(t, durationOverrides) ?? 0;
                return (
                  <span
                    key={t.id}
                    className={`cv__sync-window cv__sync-window--${i % 4}`}
                    style={{ left: `${(offset / timelineLen) * 100}%`, width: `${(duration / timelineLen) * 100}%` }}
                  />
                );
              })}
            </span>
          </span>
          {/* Only render the control where element-fullscreen actually works —
              iPhone Safari (video-only FS) and iframes without allow="fullscreen"
              report fullscreenEnabled=false, where the button would silently no-op. */}
          {document.fullscreenEnabled && (
            <button
              type="button"
              className="cv__sync-fs"
              onClick={() => void toggleFullscreen()}
              aria-label={isFullscreen ? "Exit fullscreen" : "Fullscreen"}
            >
              {isFullscreen ? <IconFullscreenExit size={18} /> : <IconFullscreen size={18} />}
            </button>
          )}
        </div>

        <div className="cv__sync-row">
          <span className="cv__sync-lbl">Featured</span>
          <ToggleGroup
            className="cv__seg"
            aria-label="Featured video"
            value={[String(foregroundId)]}
            onValueChange={(next, details) => {
              if (next.length === 0) {
                details.cancel();
                return;
              }
              userChoseForeground.current = true;
              setForegroundId(Number(next[0]));
            }}
          >
            {playableTiles.map((t) => (
              <Toggle
                key={t.id}
                value={String(t.id)}
                className={`cv__seg-btn${t.id === foregroundId ? " is-on" : ""}`}
              >
                {t.user}
              </Toggle>
            ))}
          </ToggleGroup>
          <span className="cv__sync-lbl">Audio</span>
          <ToggleGroup
            className="cv__seg"
            aria-label="Audio source"
            value={[String(audioChoiceId)]}
            onValueChange={(next, details) => {
              if (next.length === 0) {
                details.cancel();
                return;
              }
              userChoseAudio.current = true;
              setAudioChoiceId(Number(next[0]));
            }}
          >
            {playableTiles.map((t) => (
              <Toggle
                key={t.id}
                value={String(t.id)}
                className={`cv__seg-btn${t.id === audioChoiceId ? " is-on" : ""}`}
              >
                {t.user}
              </Toggle>
            ))}
          </ToggleGroup>
        </div>

        <details className="cv__sync-more">
          <summary className="cv__sync-lbl">
            {nudgeTile ? "Layout & Sync" : "Layout"}
            <span className="cv__sync-more__chev" aria-hidden="true" />
          </summary>
          <div className="cv__sync-row">
            <span className="cv__sync-lbl">Layout</span>
            <ToggleGroup
              className="cv__seg"
              aria-label="Layout"
              value={[layout]}
              onValueChange={(next, details) => {
                if (next.length === 0) {
                  details.cancel();
                  return;
                }
                setLayout(next[0] as Layout);
              }}
            >
              {LAYOUTS.map((l) => (
                <Toggle
                  key={l}
                  value={l}
                  className={`cv__seg-btn${layout === l ? " is-on" : ""}`}
                >
                  {LAYOUT_LABEL[l]}
                </Toggle>
              ))}
            </ToggleGroup>
          </div>
          {nudgeTile && (
            <div className="cv__sync-row cv__nudge">
            <span className="cv__sync-lbl">Nudge {nudgeTile.user}</span>
            {nudgeCandidates.length > 1 && (
              <ToggleGroup
                className="cv__seg"
                aria-label="Tile to nudge"
                value={nudgeTargetId === null ? [] : [String(nudgeTargetId)]}
                onValueChange={(next, details) => {
                  if (next.length === 0) {
                    details.cancel();
                    return;
                  }
                  setNudgeTargetId(Number(next[0]));
                }}
              >
                {nudgeCandidates.map((t) => (
                  <Toggle
                    key={t.id}
                    value={String(t.id)}
                    className={`cv__seg-btn${t.id === nudgeTargetId ? " is-on" : ""}`}
                  >
                    {t.user}
                  </Toggle>
                ))}
              </ToggleGroup>
            )}
            <button type="button" className="cv__nudge-btn" onClick={() => adjustNudge(-FRAME_S)}>
              −1 frame
            </button>
            <input
              type="range"
              className="cv__nudge-slider"
              min={nudgeRange[0]}
              max={nudgeRange[1]}
              step={FRAME_S}
              value={nudgeValue}
              onChange={(event) => {
                if (nudgeTargetId == null) return;
                const v = Number(event.target.value);
                setLiveOffsets((prev) => ({ ...prev, [nudgeTargetId]: v }));
              }}
              aria-label={`Nudge ${nudgeTile.user}'s offset`}
            />
            <button type="button" className="cv__nudge-btn" onClick={() => adjustNudge(FRAME_S)}>
              +1 frame
            </button>
            <span className="cv__nudge-read">{formatNudge(nudgeValue)}</span>
            <button type="button" className="cv__nudge-btn" onClick={resetNudge} disabled={!nudgeDirty}>
              Reset
            </button>
            <button
              type="button"
              className="cv__nudge-btn cv__nudge-save"
              onClick={() => void commitNudge()}
              disabled={!nudgeDirty || nudgeSaving}
            >
              {nudgeSaving ? "Saving…" : "Save offset"}
            </button>
            {nudgeError && (
              <span className="cv__nudge-error" role="status">
                {nudgeError}
              </span>
            )}
          </div>
          )}
        </details>
      </div>
    </div>
  );
}
