#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["imagecodecs", "numpy", "pillow"]
# ///
"""Convert HDR JPEG XR (.jxr) screenshots to 8-bit SDR .png/.jpg via tone-mapping.

NVIDIA app / GeForce Experience saves HDR screenshots as JPEG XR (.jxr): 32-bit
float scRGB (linear light, Rec.709 primaries, 1.0 = 80-nit reference white, with
highlights above 1.0). Explorer/Finder won't thumbnail them and most apps can't
open them. This decodes them (imagecodecs / jxrlib), fits a tone curve to each
image's own highlights (99.95th-percentile white point + extended Reinhard), and
writes an sRGB 8-bit image next to the original.

Cross-platform — replaces both the Windows PowerShell (WIC) and macOS hdrfix
routes. See HDR-JXR-to-SDR.md for the rationale and tuning notes.

Usage:
    uv run jxr_to_sdr.py shot.jxr                 # one file  -> shot.png
    uv run jxr_to_sdr.py "Ghost of Tsushima Directors Cut"   # every .jxr in a folder
    uv run jxr_to_sdr.py . --recursive            # whole tree
    uv run jxr_to_sdr.py shot.jxr --jpg           # write .jpg instead of .png
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import imagecodecs
import numpy as np
from PIL import Image

# scRGB reference-white constant: 1.0 == 80 nits (fixed spec value; the "~nits"
# readout is just white_point * 80, for intuition).
NITS_PER_UNIT = 80.0


def tonemap_scrgb(rgb: np.ndarray, percentile: float = 0.9995) -> tuple[np.ndarray, float, float]:
    """scRGB float RGB -> 8-bit sRGB RGB. Returns (uint8 image, white_point, peak).

    Faithful port of Convert-JxrToSdr.ps1: clamp out-of-gamut negatives, pick the
    white point from the given percentile of per-pixel max-channel values (so the
    curve fits the image's own highlights and a single hot pixel can't darken the
    frame), apply per-channel extended Reinhard, then the sRGB OETF.
    """
    # float32 (not float64) halves peak RAM on 4K frames, with ample precision for
    # 8-bit output. nan_to_num first: a NaN/Inf sample (rare rendering glitch) would
    # otherwise cast to a garbage pixel — send NaN/-Inf to black, +Inf to a large
    # finite that tone-maps to white.
    rgb = np.nan_to_num(rgb.astype(np.float32), nan=0.0, posinf=1e4, neginf=0.0)
    rgb = np.clip(rgb, 0.0, None)  # drop out-of-Rec.709 negatives
    max_channel = rgb.max(axis=2)
    peak = float(max_channel.max())

    positive = max_channel[max_channel > 0]
    white = float(np.quantile(positive, percentile)) if positive.size else 1.0
    white = max(white, 1.0)  # never brighten below reference white

    w2 = white * white
    mapped = rgb * (1.0 + rgb / w2) / (1.0 + rgb)   # extended Reinhard, per channel
    mapped = np.clip(mapped, 0.0, 1.0)

    # sRGB OETF (gamma encode)
    srgb = np.where(mapped <= 0.0031308, 12.92 * mapped, 1.055 * mapped ** (1.0 / 2.4) - 0.055)
    out8 = (srgb * 255.0 + 0.5).astype(np.uint8)
    return out8, white, peak


def convert_file(path: Path, *, as_jpg: bool, percentile: float, overwrite: bool) -> str:
    out = path.with_suffix(".jpg" if as_jpg else ".png")
    if out.exists() and not overwrite:
        return f"skip: {path.name} (already converted)"

    arr = imagecodecs.jpegxr_decode(path.read_bytes())  # expect HxWx{3,4} float scRGB
    if arr.dtype.kind != "f" or arr.ndim != 3 or arr.shape[2] < 3:
        # The tone-map assumes float scRGB (1.0 = reference white). An integer or
        # grayscale JXR (non-NVIDIA source) would silently become a white smear or
        # crash on max(axis=2) — fail clearly instead.
        raise ValueError(f"not a float scRGB HDR .jxr (dtype {arr.dtype}, shape {arr.shape})")
    out8, white, peak = tonemap_scrgb(arr[..., :3], percentile)

    # Save to a sibling .part then os.replace(), so an interrupted write never leaves
    # a truncated image that the next run skips. Pillow can't infer the format from a
    # .part suffix, so pass it explicitly.
    fmt = "JPEG" if as_jpg else "PNG"
    part = out.with_name(out.name + ".part")
    try:
        Image.fromarray(out8, "RGB").save(part, format=fmt, **({"quality": 92} if as_jpg else {}))
        os.replace(part, out)
    except BaseException:  # BaseException so Ctrl-C also cleans up the partial file
        part.unlink(missing_ok=True)
        raise
    return f"{path.name} -> {out.name}  (white {white:.2f} = ~{white * NITS_PER_UNIT:.0f} nits, peak {peak:.2f})"


def gather(target: Path, recursive: bool) -> list[Path]:
    if target.is_file():
        return [target]
    # glob "*" then filter by suffix so uppercase .JXR is caught too — pathlib's
    # glob("*.jxr") matches the pattern case-sensitively even on case-insensitive
    # filesystems, so a bare "*.jxr" would silently skip .JXR files.
    pattern = "**/*" if recursive else "*"
    return sorted(p for p in target.glob(pattern) if p.is_file() and p.suffix.lower() == ".jxr")


def _unit_float(value: str) -> float:
    f = float(value)
    if not 0.0 < f <= 1.0:  # it's a quantile, not a percent — 99.95 would crash np.quantile per file
        raise argparse.ArgumentTypeError(f"must be in (0, 1], got {value!r}")
    return f


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Tone-map HDR .jxr screenshots to SDR .png/.jpg.")
    ap.add_argument("paths", nargs="+", type=lambda p: Path(p).expanduser(), help=".jxr file(s) or folder(s) to convert")
    ap.add_argument("--jpg", action="store_true", help="write .jpg (quality 92) instead of .png")
    ap.add_argument("-r", "--recursive", action="store_true", help="recurse into subfolders")
    ap.add_argument("--percentile", type=_unit_float, default=0.9995,
                    help="white-point quantile in (0,1] (lower = brighter/more clipping; default 0.9995)")
    ap.add_argument("--overwrite", action="store_true", help="reconvert even if the output exists")
    args = ap.parse_args(argv)

    files: list[Path] = []
    for target in args.paths:
        if not target.exists():
            print(f"  warn: {target} not found", file=sys.stderr)
            continue
        files.extend(gather(target, args.recursive))

    if not files:
        print("No .jxr files found.")
        return 0

    converted = skipped = failed = 0
    for path in files:
        try:
            msg = convert_file(path, as_jpg=args.jpg, percentile=args.percentile, overwrite=args.overwrite)
            print(f"  {msg}")
            if msg.startswith("skip:"):
                skipped += 1
            else:
                converted += 1
        except Exception as exc:  # keep going; report the file that failed
            print(f"  FAILED: {path.name}: {exc}", file=sys.stderr)
            failed += 1

    print(f"\nConverted {converted}, skipped {skipped}, failed {failed}.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
