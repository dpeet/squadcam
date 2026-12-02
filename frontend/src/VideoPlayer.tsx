import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Menu } from "@base-ui/react/menu";
import {
  IconDownload,
  IconFullscreen,
  IconFullscreenExit,
  IconPause,
  IconPlay,
  IconVolume,
  IconVolumeOff,
} from "./icons";

type VideoPlayerProps = {
  src?: string;
  poster?: string;
  /** Suggested filename for the rendition download (same-origin `<a download>`). */
  downloadName?: string;
  /** Authenticated capture-file URL. When set, download opens a popover. */
  originalSrc?: string;
  originalDownloadName?: string;
};

type HTMLVideoElementWithWebkit = HTMLVideoElement & {
  webkitEnterFullscreen?: () => void;
  webkitExitFullscreen?: () => void;
  webkitDisplayingFullscreen?: boolean;
};

const SCRUB_HIDE_DELAY_MS = 2500;
const SCRUB_LEAVE_HIDE_MS = 150;
const SCRUB_STEP_SECONDS = 5;
const VOLUME_STEP = 0.1;

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

// Exported so SyncedPlayer's shared transport clock reads the same m:ss/h:mm:ss
// formatting instead of duplicating it (DESIGN priorities: Consistency).
export function formatTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const rounded = Math.floor(seconds);
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const secs = rounded % 60;
  if (hours > 0) return `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  return `${minutes}:${String(secs).padStart(2, "0")}`;
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  return target.matches("input, textarea, select");
}

function getBufferedEnd(video: HTMLVideoElement, currentTime: number): number {
  const buffered = video.buffered;
  if (buffered.length === 0) return 0;
  for (let i = 0; i < buffered.length; i += 1) {
    const start = buffered.start(i);
    const end = buffered.end(i);
    if (currentTime >= start && currentTime <= end) return end;
  }
  return buffered.end(buffered.length - 1);
}

function clipDownloadName(name?: string): string {
  const base = (name ?? "clip").replace(/[^\w.\-: ]+/g, " ").replace(/\s+/g, " ").trim() || "clip";
  return base.toLowerCase().endsWith(".mp4") ? base : `${base}.mp4`;
}

export default function VideoPlayer({
  src,
  poster,
  downloadName,
  originalSrc,
  originalDownloadName,
}: VideoPlayerProps) {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const scrubRef = useRef<HTMLDivElement | null>(null);
  const downloadRef = useRef<HTMLDivElement | null>(null);
  const hideTimerRef = useRef<number | null>(null);
  const revealOnlyRef = useRef(false);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isMuted, setIsMuted] = useState(false);
  const [duration, setDuration] = useState(0);
  const [currentTime, setCurrentTime] = useState(0);
  const [bufferedEnd, setBufferedEnd] = useState(0);
  const [isDragging, setIsDragging] = useState(false);
  const [dragTime, setDragTime] = useState(0);
  const [hoverRatio, setHoverRatio] = useState<number | null>(null);
  const [controlsVisible, setControlsVisible] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [downloadOpen, setDownloadOpen] = useState(false);
  const overBarRef = useRef(false);

  const hasOriginal = Boolean(originalSrc);

  const canSeek = Number.isFinite(duration) && duration > 0;
  const displayTime = isDragging ? dragTime : currentTime;
  const progressRatio = canSeek ? clamp(displayTime / duration, 0, 1) : 0;
  const bufferedRatio = canSeek ? clamp(bufferedEnd / duration, 0, 1) : 0;

  const clearHideTimer = useCallback(() => {
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
  }, []);

  const scheduleHide = useCallback(
    (delayMs = SCRUB_HIDE_DELAY_MS) => {
      clearHideTimer();
      if (isDragging || downloadOpen || overBarRef.current) return;
      hideTimerRef.current = window.setTimeout(() => {
        setControlsVisible(false);
      }, delayMs);
    },
    [clearHideTimer, downloadOpen, isDragging],
  );

  const revealControls = useCallback(() => {
    setControlsVisible(true);
    scheduleHide();
  }, [scheduleHide]);

  const commitSeek = useCallback(
    (time: number) => {
      const video = videoRef.current;
      if (!video || !canSeek) return;
      video.currentTime = clamp(time, 0, duration);
    },
    [canSeek, duration],
  );

  const positionToRatio = useCallback((clientX: number): number => {
    const scrub = scrubRef.current;
    if (!scrub) return 0;
    const rect = scrub.getBoundingClientRect();
    if (rect.width <= 0) return 0;
    return clamp((clientX - rect.left) / rect.width, 0, 1);
  }, []);

  const seekFromPointer = useCallback(
    (clientX: number, writeTime: boolean) => {
      const ratio = positionToRatio(clientX);
      setHoverRatio(ratio);
      if (!canSeek) return;
      const targetTime = ratio * duration;
      setDragTime(targetTime);
      if (writeTime) commitSeek(targetTime);
    },
    [canSeek, commitSeek, duration, positionToRatio],
  );

  const togglePlay = useCallback(async () => {
    const video = videoRef.current;
    if (!video || !src) return;
    if (video.paused) {
      try {
        await video.play();
      } catch {
        // Autoplay restrictions or missing media are a safe no-op.
      }
      return;
    }
    video.pause();
  }, [src]);

  const setVideoMuted = useCallback((nextMuted: boolean) => {
    const video = videoRef.current;
    if (!video) return;
    video.muted = nextMuted;
    setIsMuted(video.muted);
  }, []);

  const adjustVolume = useCallback((delta: number) => {
    const video = videoRef.current;
    if (!video) return;
    const nextVolume = clamp(video.volume + delta, 0, 1);
    video.volume = nextVolume;
    if (nextVolume > 0 && video.muted) video.muted = false;
    setIsMuted(video.muted || video.volume === 0);
  }, []);

  const toggleMute = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    setVideoMuted(!(video.muted || video.volume === 0));
  }, [setVideoMuted]);

  const toggleFullscreen = useCallback(async () => {
    const root = rootRef.current;
    const video = videoRef.current as HTMLVideoElementWithWebkit | null;
    if (!root || !video) return;
    if (document.fullscreenElement === root) {
      if (document.exitFullscreen) await document.exitFullscreen();
      return;
    }
    if (root.requestFullscreen) {
      await root.requestFullscreen();
      return;
    }
    if (video.webkitEnterFullscreen) video.webkitEnterFullscreen();
  }, []);

  const handlePlayerKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLElement>) => {
      if (downloadOpen) return;
      if (isEditableTarget(event.target)) return;
      if (event.target instanceof HTMLElement && event.target.closest(".vdl")) return;
      revealControls();
      const key = event.key.toLowerCase();
      if (event.key === " " || event.key === "Spacebar") {
        event.preventDefault();
        void togglePlay();
        return;
      }
      const mediaTime = videoRef.current?.currentTime ?? currentTime;
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        commitSeek(mediaTime - SCRUB_STEP_SECONDS);
        return;
      }
      if (event.key === "ArrowRight") {
        event.preventDefault();
        commitSeek(mediaTime + SCRUB_STEP_SECONDS);
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        adjustVolume(VOLUME_STEP);
        return;
      }
      if (event.key === "ArrowDown") {
        event.preventDefault();
        adjustVolume(-VOLUME_STEP);
        return;
      }
      if (key === "f") {
        event.preventDefault();
        void toggleFullscreen();
        return;
      }
      if (key === "m") {
        event.preventDefault();
        toggleMute();
      }
    },
    [adjustVolume, commitSeek, downloadOpen, revealControls, toggleFullscreen, toggleMute, togglePlay],
  );

  const handleFramePointerMove = useCallback(() => {
    revealControls();
  }, [revealControls]);

  const handleFramePointerDown = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      // A tap on hidden chrome should reveal the bar, not pause — otherwise
      // mobile "show controls" is indistinguishable from toggle-play. The
      // center play button is the exception: it should still start playback.
      const target = event.target;
      const onPlayHit =
        target instanceof HTMLElement && Boolean(target.closest(".vbig__hit, .vctrls"));
      revealOnlyRef.current = !controlsVisible && !onPlayHit;
      rootRef.current?.focus();
      revealControls();
    },
    [controlsVisible, revealControls],
  );

  const handleFramePointerLeave = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      if (rootRef.current?.contains(event.relatedTarget as Node)) return;
      overBarRef.current = false;
      if (isDragging || downloadOpen) return;
      scheduleHide(SCRUB_LEAVE_HIDE_MS);
    },
    [downloadOpen, isDragging, scheduleHide],
  );

  const handleBarPointerEnter = useCallback(() => {
    overBarRef.current = true;
    clearHideTimer();
    setControlsVisible(true);
  }, [clearHideTimer]);

  const handleBarPointerLeave = useCallback(() => {
    overBarRef.current = false;
    scheduleHide();
  }, [scheduleHide]);

  const handleFrameFocusIn = useCallback(() => {
    revealControls();
  }, [revealControls]);

  const handleToggleClick = useCallback(
    (event: React.MouseEvent<HTMLElement>) => {
      event.preventDefault();
      rootRef.current?.focus();
      revealControls();
      if (revealOnlyRef.current) {
        revealOnlyRef.current = false;
        return;
      }
      void togglePlay();
    },
    [revealControls, togglePlay],
  );

  const handleScrubPointerDown = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      rootRef.current?.focus();
      revealControls();
      event.currentTarget.setPointerCapture(event.pointerId);
      setIsDragging(true);
      seekFromPointer(event.clientX, true);
    },
    [revealControls, seekFromPointer],
  );

  const handleScrubPointerMove = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      if (isDragging || event.currentTarget.matches(":hover")) {
        seekFromPointer(event.clientX, isDragging);
      }
    },
    [isDragging, seekFromPointer],
  );

  const handleScrubPointerUp = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      if (event.currentTarget.hasPointerCapture(event.pointerId)) {
        event.currentTarget.releasePointerCapture(event.pointerId);
      }
      const under = document.elementFromPoint(event.clientX, event.clientY);
      overBarRef.current = Boolean(under instanceof Element && under.closest(".vctrls"));
      setIsDragging(false);
      setHoverRatio(null);
      scheduleHide();
    },
    [scheduleHide],
  );

  const handleScrubPointerLeave = useCallback(() => {
    if (!isDragging) setHoverRatio(null);
  }, [isDragging]);

  const tooltipTime = useMemo(() => {
    if (hoverRatio === null || !canSeek) return null;
    return formatTime(hoverRatio * duration);
  }, [canSeek, duration, hoverRatio]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    const syncTime = () => {
      if (!isDragging) setCurrentTime(video.currentTime);
    };
    const syncDuration = () => {
      const next = Number.isFinite(video.duration) ? video.duration : 0;
      setDuration(next);
      setCurrentTime(video.currentTime);
      setBufferedEnd(getBufferedEnd(video, video.currentTime));
    };
    const syncBuffered = () => {
      setBufferedEnd(getBufferedEnd(video, video.currentTime));
    };
    const syncPlayState = () => {
      setIsPlaying(!video.paused && !video.ended);
    };
    const syncVolume = () => {
      setIsMuted(video.muted || video.volume === 0);
    };

    syncDuration();
    syncPlayState();
    syncVolume();
    syncBuffered();

    video.addEventListener("loadedmetadata", syncDuration);
    video.addEventListener("durationchange", syncDuration);
    video.addEventListener("timeupdate", syncTime);
    video.addEventListener("progress", syncBuffered);
    video.addEventListener("play", syncPlayState);
    video.addEventListener("pause", syncPlayState);
    video.addEventListener("ended", syncPlayState);
    video.addEventListener("volumechange", syncVolume);

    return () => {
      video.removeEventListener("loadedmetadata", syncDuration);
      video.removeEventListener("durationchange", syncDuration);
      video.removeEventListener("timeupdate", syncTime);
      video.removeEventListener("progress", syncBuffered);
      video.removeEventListener("play", syncPlayState);
      video.removeEventListener("pause", syncPlayState);
      video.removeEventListener("ended", syncPlayState);
      video.removeEventListener("volumechange", syncVolume);
    };
  }, [isDragging]);

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const syncFullscreen = () => {
      const video = videoRef.current as HTMLVideoElementWithWebkit | null;
      setIsFullscreen(Boolean(document.fullscreenElement === root || video?.webkitDisplayingFullscreen));
    };
    syncFullscreen();
    document.addEventListener("fullscreenchange", syncFullscreen);
    return () => {
      document.removeEventListener("fullscreenchange", syncFullscreen);
    };
  }, []);

  useEffect(() => {
    scheduleHide();
    return clearHideTimer;
  }, [clearHideTimer, isPlaying, scheduleHide]);

  // An open menu pins the control bar: the bar must not fade out from under it.
  useEffect(() => {
    if (!downloadOpen) return;
    clearHideTimer();
    setControlsVisible(true);
  }, [clearHideTimer, downloadOpen]);

  useEffect(() => {
    overBarRef.current = false;
    setDownloadOpen(false);
    setControlsVisible(false);
  }, [src, originalSrc]);

  useEffect(() => {
    return () => clearHideTimer();
  }, [clearHideTimer]);

  return (
    <div
      ref={rootRef}
      className={`cv__player${controlsVisible || downloadOpen ? " is-controls-visible" : " is-controls-hidden"}`}
      tabIndex={0}
      onKeyDownCapture={handlePlayerKeyDown}
      onPointerMove={handleFramePointerMove}
      onPointerDown={handleFramePointerDown}
      onPointerLeave={handleFramePointerLeave}
      onFocus={handleFrameFocusIn}
      aria-label="Video player"
    >
      <video
        ref={videoRef}
        src={src}
        poster={poster}
        playsInline
        preload="metadata"
        onClick={handleToggleClick}
      />
      <div className="cv__chrome">
        {!isPlaying && (
          <div className="vbig">
            <button type="button" className="vbig__hit" onClick={handleToggleClick} aria-label="Play clip">
              <IconPlay size={26} />
            </button>
          </div>
        )}
        <div className="vscrim" aria-hidden="true" />
        <div
          className="vctrls"
          onClick={(event) => {
            // A click inside the download menu must not pull focus back to the
            // player. The menu opens on mousedown and focuses itself on the
            // next frame; this click lands after that and would steal it.
            if (event.target instanceof Element && event.target.closest(".vdl")) return;
            rootRef.current?.focus();
          }}
          onPointerEnter={handleBarPointerEnter}
          onPointerLeave={handleBarPointerLeave}
          onFocusCapture={handleBarPointerEnter}
          onBlurCapture={(event) => {
            if (event.currentTarget.contains(event.relatedTarget as Node)) return;
            overBarRef.current = false;
            scheduleHide();
          }}
        >
        <button type="button" className="vicon" onClick={() => void togglePlay()}>
          <span className="vvis">Toggle play</span>
          {isPlaying ? <IconPause size={20} /> : <IconPlay size={20} />}
        </button>

        <span className="vtime">
          {formatTime(displayTime)} / {formatTime(duration)}
        </span>

        <div
          ref={scrubRef}
          className="vscrub"
          role="slider"
          tabIndex={0}
          aria-valuemin={0}
          aria-valuemax={canSeek ? Math.floor(duration) : 0}
          aria-valuenow={Math.floor(displayTime)}
          aria-valuetext={`${formatTime(displayTime)} of ${formatTime(duration)}`}
          aria-label="Seek"
          onPointerDown={handleScrubPointerDown}
          onPointerMove={handleScrubPointerMove}
          onPointerUp={handleScrubPointerUp}
          onPointerCancel={handleScrubPointerUp}
          onPointerLeave={handleScrubPointerLeave}
        >
          <div className="vtrack" />
          <div className="vbuf" style={{ width: `${bufferedRatio * 100}%` }} />
          <div className="vprog" style={{ width: `${progressRatio * 100}%` }} />
          <div
            className={`vknob${isDragging ? " is-grabbing" : ""}`}
            style={{ left: `${progressRatio * 100}%` }}
            aria-hidden="true"
          />
          {tooltipTime && (
            <div className="vtip" style={{ left: `${hoverRatio! * 100}%` }} aria-hidden="true">
              {tooltipTime}
            </div>
          )}
        </div>

        <button type="button" className="vicon" onClick={toggleMute}>
          <span className="vvis">Toggle mute</span>
          {isMuted ? <IconVolumeOff size={20} /> : <IconVolume size={20} />}
        </button>

        {src && !hasOriginal && (
          <a className="vicon" href={src} download={clipDownloadName(downloadName)}>
            <span className="vvis">Download clip</span>
            <IconDownload size={20} />
          </a>
        )}

        {src && hasOriginal && (
          // modal stays off: the default backdrop is position:fixed inside .vdl,
          // so it covers the page, swallows the click under it, and keeps the
          // control bar from auto-hiding.
          <Menu.Root modal={false} open={downloadOpen} onOpenChange={setDownloadOpen}>
            <div className="vdl" ref={downloadRef}>
              <Menu.Trigger
                className="vicon"
                aria-label="Download"
                onClick={() => {
                  revealControls();
                }}
              >
                <span className="vvis">Download</span>
                <IconDownload size={20} />
              </Menu.Trigger>
              <Menu.Portal container={downloadRef}>
                <Menu.Positioner side="top" align="end" sideOffset={8} className="ui-positioner">
                  <Menu.Popup className="vdl__menu" aria-label="Download clip">
                    <Menu.LinkItem
                      className="vdl__opt"
                      closeOnClick
                      href={src}
                      download={clipDownloadName(downloadName)}
                    >
                      <span>Web · 720p</span>
                      <span className="vdl__hint">Plays in a browser</span>
                    </Menu.LinkItem>
                    <Menu.LinkItem
                      className="vdl__opt"
                      closeOnClick
                      href={originalSrc}
                      download={clipDownloadName(originalDownloadName)}
                    >
                      <span>Original</span>
                      <span className="vdl__hint">As captured</span>
                    </Menu.LinkItem>
                  </Menu.Popup>
                </Menu.Positioner>
              </Menu.Portal>
            </div>
          </Menu.Root>
        )}

        <button type="button" className="vicon" onClick={() => void toggleFullscreen()}>
          <span className="vvis">Toggle fullscreen</span>
          {isFullscreen ? <IconFullscreenExit size={20} /> : <IconFullscreen size={20} />}
        </button>
        </div>
      </div>
    </div>
  );
}
