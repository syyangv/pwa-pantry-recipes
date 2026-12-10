#!/usr/bin/env python3
"""Rebuild the install icons from the approved pan-and-egg master.

The artwork is a flat-background raster (`docs/assets/logo/recipe-pan-egg/
icon-1024.png`), not a vector, so the background colour is changed by
re-keying that raster, then every export is re-derived from it:

    .venv/bin/python scripts/rebuild_install_icons.py --background '#D6E9F8'

Needs Pillow and numpy, which are NOT project dependencies (the app never runs
this); install them into a throwaway venv. `scripts/generate_icons.py` is the
legacy pantry-jar generator and is unrelated.

How the background is replaced without touching the subject: the old colour is
read from the master's corner pixel, the region of near-background pixels
connected to the border is found, and only that region plus a 1px antialiasing
fringe is re-keyed. Inside the fringe each pixel is unmixed against the old
colour ("colour to alpha": the smallest alpha at which the foreground colour
stays valid) and composited over the new one, so edge pixels keep their
subject/background ratio and leave no grey halo. Everything else, including the
pan's translucent interior, is copied byte for byte.

Exports, all Lanczos from the master:

* `icon-512.png`, `icon-192.png`, `icon-180-apple.png` -- the master, resized.
* `icon-maskable-512.png` -- the master at 378px centred on a 512px canvas of
  the new colour, so every subject pixel sits inside the maskable safe circle.
* `icon-monochrome-512.png` -- NOT rebuilt: it has no background, only an alpha
  silhouette, so a background change cannot alter it.

Re-running with the master's current background is a no-op for the master.
"""

from __future__ import annotations

import argparse
import re
from collections import deque
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageFilter

REPO_ROOT = Path(__file__).resolve().parents[1]
MASTER = REPO_ROOT / "docs/assets/logo/recipe-pan-egg/icon-1024.png"
ICONS_DIR = REPO_ROOT / "app/static/icons"
REGULAR_SIZES = {"icon-512.png": 512, "icon-192.png": 192, "icon-180-apple.png": 180}
MASKABLE = ("icon-maskable-512.png", 512, 378)  # name, canvas, subject box
NEAR_BACKGROUND = 24  # max channel distance still counted as background
FRINGE_FILTER = 3  # MaxFilter size: grows the region by 1px each side

Pixels = NDArray[np.float64]


def _outside(near: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """Near-background pixels reachable from the image border (4-connected)."""
    height, width = near.shape
    seen = np.zeros_like(near)
    queue: deque[tuple[int, int]] = deque()
    border = [(y, x) for y in range(height) for x in (0, width - 1)]
    border += [(y, x) for x in range(width) for y in (0, height - 1)]
    for y, x in border:
        if near[y, x] and not seen[y, x]:
            seen[y, x] = True
            queue.append((y, x))
    while queue:
        y, x = queue.popleft()
        for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
            if 0 <= ny < height and 0 <= nx < width and near[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = True
                queue.append((ny, nx))
    return seen


def rekey_background(pixels: Pixels, new: Pixels) -> Pixels:
    """`pixels` (H x W x 3, 0-255) with the old corner colour swapped for `new`."""
    old = pixels[0, 0].copy()
    near = np.abs(pixels - old).max(axis=2) <= NEAR_BACKGROUND
    outside = _outside(near)
    mask = Image.fromarray((outside * 255).astype(np.uint8)).filter(
        ImageFilter.MaxFilter(FRINGE_FILTER)
    )
    zone = np.asarray(mask) > 0
    above = np.where(pixels > old, (pixels - old) / (255 - old), 0)
    below = np.where(pixels < old, (old - pixels) / old, 0)
    alpha = np.clip(np.maximum(above, below).max(axis=2), 0, 1)
    rekeyed = pixels + (1 - alpha)[..., None] * (new - old)
    return np.where(zone[..., None], rekeyed, pixels)


def _to_image(pixels: Pixels) -> Image.Image:
    rgb = np.clip(pixels.round(), 0, 255).astype(np.uint8)
    return Image.fromarray(rgb, "RGB").convert("RGBA")


def _save(image: Image.Image, path: Path) -> None:
    image.save(path, format="PNG", optimize=True)
    print(f"wrote {path.relative_to(REPO_ROOT)} {image.width}x{image.height}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--background", required=True, help="new background, e.g. '#D6E9F8'")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", args.background):
        parser.error("--background must be #RRGGBB")
    new = np.array([int(args.background[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float64)

    source = np.asarray(Image.open(MASTER).convert("RGB"), dtype=np.float64)
    master = _to_image(rekey_background(source, new))
    _save(master, MASTER)

    for name, size in REGULAR_SIZES.items():
        _save(master.resize((size, size), Image.Resampling.LANCZOS), ICONS_DIR / name)

    name, canvas, box = MASKABLE
    maskable = Image.new("RGBA", (canvas, canvas), (*(int(c) for c in new), 255))
    offset = (canvas - box) // 2
    maskable.paste(master.resize((box, box), Image.Resampling.LANCZOS), (offset, offset))
    _save(maskable, ICONS_DIR / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
