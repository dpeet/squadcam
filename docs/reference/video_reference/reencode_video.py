#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Reencode HDR gameplay clips to SDR H.265 at a target file size (default ~15 MB).

Tone-maps HDR -> SDR (zscale linear light + hable), scales to a target height,
and encodes to hit a byte budget so clips fit under upload caps (Discord, etc.).
Takes a file or a folder; writes "<name>-<size>mb.mp4" next to each input and
leaves the original in place.

Encoder: software libx265 2-pass by default (tight size adherence). With
--hardware, probes the platform for a usable HEVC hardware encoder
(VideoToolbox / NVENC / QSV / AMF) and uses it single-pass instead: much faster,
but the output size is approximate. The HDR->SDR tone-map always runs on the CPU
(zscale); only the encoder changes.

Requires ffmpeg + ffprobe on PATH (no Python deps). See HDR-JXR-to-SDR.md for the
color rationale; this is the video counterpart to jxr_to_sdr.py.

Usage:
    uv run reencode_video.py clip.mp4
    uv run reencode_video.py "Battlefield 6/processing"      # every .mp4 in a folder
    uv run reencode_video.py clip.mp4 --target-mb 25 --height 1080
    uv run reencode_video.py clip.mp4 --hardware             # use a HW encoder if available
    uv run reencode_video.py clips/ --no-tonemap             # source already SDR
"""

from __future__ import annotations

import argparse
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

AUDIO_BITRATE_K = 128  # kbps, stereo AAC
PRESET = "slow"  # libx265 preset: best size/quality for an offline batch (HW encoders use their own)

# HDR -> SDR. Input transfer AND primaries/matrix are pinned explicitly: PQ/HLG
# are BT.2020 by definition, so a clip tagged with only a transfer (or nothing)
# can't make zscale fail with "no path between colorspaces" or be mis-read.
# npl=100 normalizes linear light so 100 nits = 1.0 (SDR reference white); pixels
# brighter than that stay >1.0 for hable to roll off. The final zscale downscales
# with lanczos and dithers the 10-bit->8-bit reduction to avoid banding.
TONEMAP = (
    "zscale=pin=bt2020:min=bt2020nc:tin={tin}:t=linear:npl=100,format=gbrpf32le,zscale=p=709,"
    "tonemap=hable:desat=0,"
    "zscale=w={w}:h={h}:t=709:m=709:r=tv:f=lanczos:dither=error_diffusion,format=yuv420p"
)
# SDR source (no HDR->SDR needed): just scale + pixel format.
SCALE_ONLY = "scale=w={w}:h={h}:flags=lanczos,format=yuv420p"

# ffprobe color_transfer values that actually carry HDR (need tone-mapping).
HDR_TRANSFERS = {"smpte2084": "PQ/HDR10", "arib-std-b67": "HLG"}
# Our own outputs are "<name>-<N>mb.mp4"; skip them on folder re-runs without
# false-matching ordinary names that merely end in "mb" (bomb.mp4, climb.mp4).
OUTPUT_STEM_RE = re.compile(r"-\d+mb$")
# First video + first audio (optional). Keeps the size math honest (one 128k
# track) and avoids picking a secondary/higher-res video stream by default.
MAPS = ["-map", "0:v:0", "-map", "0:a:0?"]

# HW HEVC encoders to try, per platform, best first.
HW_ENCODERS = {
    "Darwin": ["hevc_videotoolbox"],
    "Windows": ["hevc_nvenc", "hevc_qsv", "hevc_amf"],
    "Linux": ["hevc_nvenc", "hevc_qsv", "hevc_amf"],
}


def run_probe(path: Path, entry: str) -> str:
    try:
        return subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", entry, "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, encoding="utf-8", errors="replace", check=True,
        ).stdout.strip()
    except subprocess.CalledProcessError as exc:  # surface ffprobe's real message, not just the exit code
        raise ValueError((exc.stderr or "").strip() or f"ffprobe failed for {entry}") from exc


def probe_float(path: Path, entry: str) -> float:
    out = run_probe(path, entry)
    if not out:  # ffprobe exited 0 but printed nothing (audio-only / missing tag)
        raise ValueError(f"ffprobe returned no {entry}")
    return float(out.splitlines()[0])


def probe_str(path: Path, entry: str) -> str:
    out = run_probe(path, entry)  # empty is legitimate here (e.g. untagged color_transfer)
    return out.splitlines()[0] if out else ""


def target_dims(path: Path, height: int) -> tuple[int, int]:
    sw = probe_float(path, "stream=width")
    sh = probe_float(path, "stream=height")
    height -= height % 2  # force even (yuv420p rejects odd dimensions)
    w = round(sw / sh * height / 2) * 2  # keep aspect, force even width
    return w, height


def encoder_video_flags(encoder: str, video_k: int) -> list[str]:
    """Codec + rate-control flags to hit ~video_k kbps. Each HW encoder has a
    different native quality model (VideoToolbox quality, NVENC cq, QSV ICQ), so
    we drive them all to the same bitrate target — the tool's actual contract.
    A -maxrate cap curbs VBR overshoot on high-motion scenes."""
    tag = ["-tag:v", "hvc1"]  # required for Apple HEVC playback; harmless elsewhere
    maxrate = f"{video_k * 2}k"
    bufsize = f"{video_k * 4}k"
    if encoder == "hevc_videotoolbox":
        # VideoToolbox honors generic -maxrate (DataRateLimits) but ignores -bufsize.
        return ["-c:v", "hevc_videotoolbox", "-b:v", f"{video_k}k", "-maxrate", maxrate] + tag
    if encoder == "hevc_nvenc":
        return ["-c:v", "hevc_nvenc", "-preset", "p6", "-rc", "vbr", "-multipass", "fullres",
                "-b:v", f"{video_k}k", "-maxrate", maxrate, "-bufsize", bufsize] + tag
    if encoder == "hevc_qsv":
        return ["-c:v", "hevc_qsv", "-b:v", f"{video_k}k", "-maxrate", maxrate, "-bufsize", bufsize] + tag
    if encoder == "hevc_amf":
        return ["-c:v", "hevc_amf", "-rc", "vbr_peak", "-b:v", f"{video_k}k",
                "-maxrate", maxrate, "-bufsize", bufsize] + tag
    raise ValueError(f"unknown encoder {encoder}")


def detect_hw_encoder() -> str | None:
    """A HEVC hardware encoder that this platform can actually use, or None.

    Presence in `ffmpeg -encoders` only means it was compiled in; a 1-frame null
    encode with the REAL rate-control flags is what proves the device (GPU /
    VideoToolbox) is there AND accepts our options — so we never pass the probe
    and then fail every file on an unsupported flag.
    """
    listed = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                            capture_output=True, encoding="utf-8", errors="replace").stdout
    for enc in HW_ENCODERS.get(platform.system(), []):
        if enc in listed and _encoder_inits(enc):
            return enc
    return None


def _encoder_inits(enc: str) -> bool:
    # 320x240 (not a tiny 64x64) because NVENC rejects sub-minimum resolutions;
    # probe with the same flags the real encode uses so a rejected RC option
    # fails here, not once per file mid-batch.
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "color=c=black:s=320x240:d=0.1"] + encoder_video_flags(enc, 1000)
        + ["-frames:v", "1", "-f", "null", "-"],
        capture_output=True,
    )
    return r.returncode == 0


def build_filter(path: Path, w: int, h: int, tonemap: bool) -> tuple[str, str]:
    """Return (vf, note). Tonemap only tagged-HDR sources; scale SDR untouched."""
    if not tonemap:
        return SCALE_ONLY.format(w=w, h=h), ""
    trc = probe_str(path, "stream=color_transfer")
    if trc in HDR_TRANSFERS:
        return TONEMAP.format(tin=trc, w=w, h=h), ""
    return SCALE_ONLY.format(w=w, h=h), f"  [source transfer '{trc or 'untagged'}' not HDR -> scaled, no tonemap]"


def reencode(path: Path, *, target_mb: int, height: int, tonemap: bool,
             encoder: str | None, overwrite: bool) -> str:
    path = path.resolve()
    out = path.with_name(f"{path.stem}-{target_mb}mb.mp4")
    if out.exists() and not overwrite:
        return f"skip: {path.name} (already encoded)"

    duration = probe_float(path, "format=duration")
    if duration <= 0:
        raise ValueError("could not read a positive duration")
    # ceil the duration so a fractional value biases the bitrate DOWN -> output
    # stays under the byte cap (the whole point) rather than creeping over it.
    video_k = int(target_mb * 8192 / math.ceil(duration)) - AUDIO_BITRATE_K
    if video_k < 100:
        raise ValueError(f"clip too long for {target_mb} MB (computed {video_k}k video bitrate)")

    w, h = target_dims(path, height)
    vf, note = build_filter(path, w, h, tonemap)

    audio = ["-c:a", "aac", "-b:a", f"{AUDIO_BITRATE_K}k", "-ac", "2"]
    # -f mp4 is explicit because the ".part" output name isn't a muxer ffmpeg can auto-detect.
    tail = ["-movflags", "+faststart", "-f", "mp4"]
    # Encode to a sibling .part and os.replace() on success, so an interrupted or
    # failed encode never leaves a truncated file that the next run skips.
    part = out.with_name(out.name + ".part")
    try:
        if encoder:  # hardware: single pass (NVENC does its own multipass internally)
            subprocess.run(["ffmpeg", "-y", "-i", str(path)] + MAPS + ["-vf", vf]
                           + encoder_video_flags(encoder, video_k) + audio + tail + [str(part)],
                           check=True)
            used = encoder
        else:  # software: 2-pass libx265 for tight size adherence
            with tempfile.TemporaryDirectory() as tmp:
                # x265-params uses ':' as its option separator, so an absolute Windows
                # stats path (C:\...) breaks parsing. Run ffmpeg with cwd=tmp and a bare
                # relative stats name (no colon); input/output are absolute.
                stats = "x265pass"
                base = ["ffmpeg", "-y", "-i", str(path), "-vf", vf,
                        "-c:v", "libx265", "-b:v", f"{video_k}k", "-preset", PRESET]
                subprocess.run(base + ["-map", "0:v:0",
                                       "-x265-params", f"pass=1:stats={stats}:no-slow-firstpass=1",
                                       "-an", "-f", "null", os.devnull], check=True, cwd=tmp)
                subprocess.run(base + MAPS + ["-x265-params", f"pass=2:stats={stats}", "-tag:v", "hvc1"]
                               + audio + tail + [str(part)], check=True, cwd=tmp)
            used = "libx265 2-pass"
        os.replace(part, out)
    except BaseException:  # BaseException so Ctrl-C also cleans up the partial file
        Path(part).unlink(missing_ok=True)
        raise

    size_mb = out.stat().st_size / (1024 * 1024)
    return f"{path.name} -> {out.name}  ({math.ceil(duration)}s @ {video_k}k, {w}x{h}, {used}, {size_mb:.1f} MB){note}"


def gather(target: Path, recursive: bool) -> list[Path]:
    if target.is_file():
        return [target]
    pattern = "**/*" if recursive else "*"  # glob "*" then filter, so .MP4 (case) is caught too
    return sorted(p for p in target.glob(pattern)
                  if p.is_file() and p.suffix.lower() == ".mp4" and not OUTPUT_STEM_RE.search(p.stem))


def _positive_int(value: str) -> int:
    i = int(value)
    if i <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive integer, got {value!r}")
    return i


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="HDR->SDR H.265 reencode to a target file size.")
    ap.add_argument("paths", nargs="+", type=lambda p: Path(p).expanduser(), help=".mp4 file(s) or folder(s)")
    ap.add_argument("--target-mb", type=_positive_int, default=15, help="target size in MB (default 15)")
    ap.add_argument("--height", type=_positive_int, default=720, help="output height; width follows aspect (default 720)")
    ap.add_argument("-r", "--recursive", action="store_true", help="recurse into subfolders")
    ap.add_argument("--no-tonemap", dest="tonemap", action="store_false",
                    help="source is already SDR — scale only, skip HDR tonemapping")
    ap.add_argument("--hardware", action="store_true",
                    help="use a platform HW encoder (VideoToolbox/NVENC/QSV/AMF) if available: faster, size approximate")
    ap.add_argument("--overwrite", action="store_true", help="reencode even if the output exists")
    args = ap.parse_args(argv)

    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            print(f"error: {tool} not found on PATH", file=sys.stderr)
            return 2

    encoder: str | None = None
    if args.hardware:
        encoder = detect_hw_encoder()
        if encoder:
            print(f"Hardware encoder: {encoder} (single-pass; size is approximate)")
        else:
            print("No usable hardware HEVC encoder found — falling back to libx265 (software 2-pass).",
                  file=sys.stderr)

    files: list[Path] = []
    for target in args.paths:
        if not target.exists():
            print(f"  warn: {target} not found", file=sys.stderr)
            continue
        files.extend(gather(target, args.recursive))

    if not files:
        print("No .mp4 files found.")
        return 0

    done = skipped = failed = 0
    for i, path in enumerate(files, 1):
        print(f"[{i}/{len(files)}] {path.name}")
        try:
            msg = reencode(path, target_mb=args.target_mb, height=args.height,
                           tonemap=args.tonemap, encoder=encoder, overwrite=args.overwrite)
            print(f"  {msg}")
            if msg.startswith("skip:"):
                skipped += 1
            else:
                done += 1
        except Exception as exc:  # keep the batch going; report the one that failed
            print(f"  FAILED: {path.name}: {exc}", file=sys.stderr)
            failed += 1

    print(f"\nEncoded {done}, skipped {skipped}, failed {failed}.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
