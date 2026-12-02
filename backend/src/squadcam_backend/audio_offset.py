"""Raw-waveform FFT cross-correlation for co-op video clip alignment.

# deps: numpy + scipy (backend pyproject).
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import scipy.signal

from .errors import describe, describe_exit

logger = logging.getLogger(__name__)

# 16 kHz is standard for voice comms (Phase 0) because it captures human speech up to 8 kHz
# while keeping sample counts small (~720k samples for 45s) for fast FFT convolution.
SAMPLE_RATE = 16000

# Gate defaults: overridable via environment variables.
# 8.0 because Phase 0 measured true comms match at 18.6 vs best spurious noise at 3.5.
DEFAULT_MIN_XCORR = 8.0
# 46.0s because NVIDIA Instant Replay default buffer is ~45s, bounding the maximum lag.
DEFAULT_MAX_LAG_S = 46.0

# Hang guards, not budgets: a local header read returns in well under a second and a
# 45 s track decodes to 16 kHz mono in about one, but a wedged ffmpeg can only be
# freed by a timeout.
_PROBE_TIMEOUT_S = 30
_EXTRACT_TIMEOUT_S = 120


def _probe_audio_stream_count(path: Path, diag: dict | None = None) -> int:
    """Count audio streams in `path` via ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a",
        "-show_entries",
        "stream=index",
        "-of",
        "csv=p=0",
        str(path),
    ]
    try:
        # ffprobe has no -nostdin (it rejects the option), so stdin is closed instead.
        proc = subprocess.run(
            cmd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=_PROBE_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        logger.warning("ffprobe timed out counting audio streams of %s", path)
        if diag is not None:
            diag["detail"] = describe(exc)
        return -1
    if proc.returncode != 0:
        detail = describe_exit(proc)
        logger.warning(
            "ffprobe failed for %s (exit %d): %s",
            path,
            proc.returncode,
            proc.stderr.strip() if proc.stderr else "no stderr",
        )
        if diag is not None:
            diag["detail"] = detail
        return -1
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return len(lines)


def _extract_audio_tracks(
    path: Path, sample_rate: int = SAMPLE_RATE
) -> tuple[list[np.ndarray], list[dict]]:
    """Extract all audio streams from `path` as sample_rate mono float32 numpy arrays."""
    probe_diag: dict = {}
    try:
        num_streams = _probe_audio_stream_count(path, diag=probe_diag)
    except TypeError:
        num_streams = _probe_audio_stream_count(path)
    if num_streams < 0:
        detail = probe_diag.get("detail")
        failure = (
            {"kind": "probe_failed", "detail": detail}
            if detail is not None
            else {"kind": "probe_failed"}
        )
        return [], [failure]
    if num_streams == 0:
        return [], []

    tracks: list[np.ndarray] = []
    failures: list[dict] = []
    for i in range(num_streams):
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            f"0:a:{i}",
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-f",
            "f32le",
            "-",
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                check=False,
                timeout=_EXTRACT_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as exc:
            logger.warning("ffmpeg timed out extracting audio track %d from %s", i, path)
            failures.append(describe(exc))
            continue
        if proc.returncode != 0:
            detail = describe_exit(proc)
            logger.warning(
                "ffmpeg failed extracting audio track %d from %s (exit %d): %s",
                i,
                path,
                proc.returncode,
                detail.get("stderr") or "no stderr",
            )
            failures.append(detail)
            continue
        data = proc.stdout
        if not data:
            logger.warning("Empty audio stream %d for %s", i, path)
            failures.append({"reason": "empty_output"})
            continue
        n_bytes = len(data) - (len(data) % 4)
        if n_bytes == 0:
            failures.append({"reason": "empty_output"})
            continue
        arr = np.frombuffer(data[:n_bytes], dtype=np.float32)
        tracks.append(arr)
    return tracks, failures


def _normalize_signal(x: np.ndarray) -> np.ndarray | None:
    """Zero-mean and unit-energy normalize signal. Returns None if silent/degenerate."""
    if len(x) == 0:
        return None
    centered = x - np.mean(x)
    norm = np.linalg.norm(centered)
    # 1e-6 because silent tracks (e.g. mic RMS 0.0 in Phase 0) have near-zero energy
    # and would cause divide-by-zero or amplify noise.
    if norm < 1e-6 or not np.isfinite(norm):
        return None
    return (centered / norm).astype(np.float32)


def compute_sync_offset(
    anchor_src: Path,
    other_src: Path,
    *,
    diag: dict | None = None,
) -> tuple[float, float] | None:
    """Group-relative start offset of `other` vs `anchor` via raw-waveform FFT
    cross-correlation over all audio track-pair combos (take the max-sharpness peak).
    Returns (offset_s, sharpness): offset_s = other_start - anchor_start (positive if
    `other` starts LATER on a shared timeline), sharpness = peak / 99th-percentile of
    the correlation. Returns None if below the precision gate or extraction fails.
    When `diag` is provided, populates `min_xcorr`, `max_lag_s`, `outcome`
    (`"audio"` | `"source_missing"` | `"no_tracks"` | `"probe_failed"` |
    `"extract_failed"` | `"below_gate"` | `"error"`), `sharpness` (when correlation
    ran), `detail` (when probe, track extraction or an unexpected error failed),
    and `failed_tracks` (when track extraction failed).
    Degrade, never raise."""
    try:
        min_xcorr = float(os.environ.get("SQUADCAM_COOP_OFFSET_MIN_XCORR", DEFAULT_MIN_XCORR))
    except (ValueError, TypeError):
        min_xcorr = DEFAULT_MIN_XCORR

    try:
        max_lag_s = float(os.environ.get("SQUADCAM_COOP_OFFSET_MAX_LAG_S", DEFAULT_MAX_LAG_S))
    except (ValueError, TypeError):
        max_lag_s = DEFAULT_MAX_LAG_S

    if diag is not None:
        diag["min_xcorr"] = min_xcorr
        diag["max_lag_s"] = max_lag_s

    try:
        if not anchor_src.exists() or not other_src.exists():
            logger.warning(
                "Source file missing: anchor_exists=%s other_exists=%s",
                anchor_src.exists(),
                other_src.exists(),
            )
            if diag is not None:
                diag["outcome"] = "source_missing"
            return None

        anchor_tracks, anchor_failures = _extract_audio_tracks(anchor_src)
        other_tracks, other_failures = _extract_audio_tracks(other_src)

        if not anchor_tracks or not other_tracks:
            logger.warning(
                "No audio tracks extracted: anchor=%d other=%d (anchor_failures=%d other_failures=%d)",
                len(anchor_tracks),
                len(other_tracks),
                len(anchor_failures),
                len(other_failures),
            )
            if diag is not None:
                anchor_short = not anchor_tracks
                other_short = not other_tracks
                if anchor_short and other_short:
                    if anchor_failures:
                        chosen_failures = anchor_failures
                    elif other_failures:
                        chosen_failures = other_failures
                    else:
                        chosen_failures = []
                elif anchor_short:
                    chosen_failures = anchor_failures
                else:
                    chosen_failures = other_failures

                if chosen_failures:
                    first = chosen_failures[0]
                    if first.get("kind") == "probe_failed":
                        diag["outcome"] = "probe_failed"
                        if "detail" in first and first["detail"] is not None:
                            diag["detail"] = first["detail"]
                    else:
                        diag["outcome"] = "extract_failed"
                        diag["detail"] = first
                        diag["failed_tracks"] = len(chosen_failures)
                else:
                    diag["outcome"] = "no_tracks"
            return None

        best_result: tuple[float, float] | None = None
        max_sharpness = -1.0

        for a_raw in anchor_tracks:
            norm_a = _normalize_signal(a_raw)
            if norm_a is None:
                continue

            for b_raw in other_tracks:
                norm_b = _normalize_signal(b_raw)
                if norm_b is None:
                    continue

                # Cross-correlation via convolution: c[p] = sum_m norm_a[m] * norm_b[m - k]
                # where k = p - (len(norm_b) - 1).
                c = scipy.signal.fftconvolve(norm_a, norm_b[::-1], mode="full")

                zero_lag = len(norm_b) - 1
                max_lag_samples = round(max_lag_s * SAMPLE_RATE)
                min_p = max(0, zero_lag - max_lag_samples)
                max_p = min(len(c) - 1, zero_lag + max_lag_samples)

                if min_p > max_p:
                    continue

                corr_window = c[min_p : max_p + 1]
                abs_corr = np.abs(corr_window)
                # 99th percentile because it measures the spurious correlation floor
                # without being influenced by the single true match peak.
                p99 = float(np.percentile(abs_corr, 99))
                rel_idx = int(np.argmax(corr_window))
                peak = float(corr_window[rel_idx])

                if p99 <= 1e-9 or peak <= 0:
                    sharpness = 0.0
                else:
                    sharpness = peak / p99

                if sharpness > max_sharpness:
                    max_sharpness = sharpness
                    best_p = min_p + rel_idx
                    lag_samples = best_p - zero_lag
                    # Sign derivation:
                    # An acoustic event at timeline time T occurs at sample s_a = (T - t_a)*fs
                    # in anchor, and s_b = (T - t_b)*fs in other.
                    # The correlation peak aligns s_a - s_b = lag_samples.
                    # Therefore lag_samples / fs = (T - t_a) - (T - t_b) = t_b - t_a.
                    # Thus offset_s = other_start - anchor_start (positive if other starts LATER).
                    offset_s = float(lag_samples) / float(SAMPLE_RATE)
                    best_result = (offset_s, sharpness)

        if best_result is None or best_result[1] < min_xcorr:
            sharp = max_sharpness if best_result is not None else 0.0
            if diag is not None:
                diag["outcome"] = "below_gate"
                diag["sharpness"] = sharp
            logger.info(
                "Audio sync below precision gate (max_sharpness=%.2f < min=%.2f) for %s vs %s",
                sharp,
                min_xcorr,
                other_src.name,
                anchor_src.name,
            )
            return None

        if diag is not None:
            diag["outcome"] = "audio"
            diag["sharpness"] = best_result[1]
        logger.info(
            "Audio sync resolved: offset_s=%.3f sharpness=%.2f for %s vs %s",
            best_result[0],
            best_result[1],
            other_src.name,
            anchor_src.name,
        )
        return best_result

    except Exception as exc:
        if diag is not None:
            diag["outcome"] = "error"
            diag["detail"] = describe(exc)
        logger.exception(
            "compute_sync_offset unexpected error for anchor=%s other=%s",
            anchor_src,
            other_src,
        )
        return None


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python -m squadcam_backend.audio_offset <anchor_src> <other_src>")
        sys.exit(1)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    res = compute_sync_offset(Path(sys.argv[1]), Path(sys.argv[2]))
    if res is None:
        print("Result: None (below precision gate or extraction failed)")
    else:
        off_s, sharp = res
        print(f"Result: offset_s={off_s:.3f}, sharpness={sharp:.2f}")
