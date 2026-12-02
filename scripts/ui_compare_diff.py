# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow"]
# ///
"""Pixel-diff two screenshot folders from scripts/ui-compare.sh.

Usage: uv run scripts/ui_compare_diff.py <old-dir> <new-dir> <diff-dir>

Prints one line per screenshot with the count of pixels that differ by more
than THRESHOLD on any channel, and writes the new screenshot with those pixels
painted red into <diff-dir>. Exits 1 when any screenshot differs or is missing.
"""

import sys
from pathlib import Path

from PIL import Image, ImageChops

# Ignore sub-perceptual anti-aliasing noise (a few levels out of 255), because
# font smoothing differs by a level or two between otherwise identical renders.
THRESHOLD = 16


def main() -> int:
    old_dir, new_dir, diff_dir = (Path(a) for a in sys.argv[1:4])
    diff_dir.mkdir(parents=True, exist_ok=True)
    changed = False
    names = sorted({p.name for p in old_dir.glob("*.png")} | {p.name for p in new_dir.glob("*.png")})
    for name in names:
        old_path, new_path = old_dir / name, new_dir / name
        if not old_path.exists() or not new_path.exists():
            print(f"{name}: MISSING in {'old' if not old_path.exists() else 'new'}")
            changed = True
            continue
        old, new = Image.open(old_path).convert("RGB"), Image.open(new_path).convert("RGB")
        if old.size != new.size:
            print(f"{name}: SIZE {old.size} -> {new.size}")
            changed = True
            continue
        r, g, b = ImageChops.difference(old, new).split()
        worst = ImageChops.lighter(ImageChops.lighter(r, g), b)  # per-pixel max over channels
        mask = worst.point(lambda v: 255 if v > THRESHOLD else 0)
        count = mask.histogram()[255]
        bbox = mask.getbbox()
        print(f"{name}: {count} px differ" + (f" in box {bbox}" if bbox else ""))
        if bbox:
            changed = True
            Image.composite(Image.new("RGB", new.size, (255, 0, 0)), new, mask).save(diff_dir / name)
    return 1 if changed else 0


if __name__ == "__main__":
    sys.exit(main())
