"""Generates the demo volume's images for the e2e harness and screenshots.

Called by fake-home.js: `python3 make_images.py <dir>`. Everything is
deterministic: fixed seeds and fixed mtimes, so every run renders the same
grid and the screenshots stay stable. Years span 2024-2026 so the year
sidebar has something to show.
"""

import os
import random
import sys
from io import BytesIO

from PIL import Image

IMAGES = [
    # (filename, seed, mtime)
    ("IMG_2401.jpg", 2401, "2024-03-15T10:30:00Z"),
    ("IMG_2402.jpg", 2402, "2024-07-04T18:45:00Z"),
    ("IMG_2403.jpg", 2403, "2024-11-20T08:15:00Z"),
    ("IMG_2501.jpg", 2501, "2025-02-14T12:00:00Z"),
    ("IMG_2502.jpg", 2502, "2025-06-01T16:20:00Z"),
    ("IMG_2503.png", 2503, "2025-09-30T09:05:00Z"),
    ("IMG_2601.jpg", 2601, "2026-01-10T14:40:00Z"),
    ("IMG_2602.jpg", 2602, "2026-04-22T19:55:00Z"),
]


def _image(seed: int) -> Image.Image:
    # Seeded colored blocks: stable bytes, visibly distinct cells, and enough
    # structure that thumbnails are not flat color.
    rng = random.Random(seed)
    grid = 12
    small = Image.new("RGB", (grid, grid))
    small.putdata(
        [(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(grid * grid)]
    )
    return small.resize((480, 360), Image.NEAREST)


def main() -> None:
    target = sys.argv[1]
    os.makedirs(target, exist_ok=True)
    for filename, seed, mtime in IMAGES:
        path = os.path.join(target, filename)
        img = _image(seed)
        buf = BytesIO()
        if filename.endswith(".png"):
            img.save(buf, format="PNG")
        else:
            img.save(buf, format="JPEG", quality=85)
        with open(path, "wb") as f:
            f.write(buf.getvalue())
        ts = _parse_mtime(mtime)
        os.utime(path, (ts, ts))
    # A non-image file the scanner must ignore.
    with open(os.path.join(target, "notes.txt"), "w", encoding="utf-8") as f:
        f.write("not a photo\n")


def _parse_mtime(mtime: str) -> float:
    from datetime import datetime, timezone

    return datetime.strptime(mtime, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


if __name__ == "__main__":
    main()
