"""Generate the app icon as an .icns file.

Run with the bundle's venv Python (Pillow is already a dependency); install.sh
passes the output path, named from app.conf:

    <bundle>/Contents/Resources/venv/bin/python scripts/make_icon.py out.icns

The mark is a dark rounded tile framed by film-strip sprocket holes, with a
download arrow through the middle: cinema plus fetch. It stays legible at 16px
because it is only two shapes and one strong colour. The artwork carries no
lettering, so it survives a rename untouched.
"""

import os
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw

BACKGROUND = (26, 26, 30, 255)
SPROCKET = (58, 58, 66, 255)
ACCENT = (224, 148, 58, 255)

# Rendered once at high resolution, then downsampled to every iconset size.
MASTER = 1024

# (size in points, scale) pairs macOS expects in an .iconset.
ICONSET = [
    (16, 1),
    (16, 2),
    (32, 1),
    (32, 2),
    (128, 1),
    (128, 2),
    (256, 1),
    (256, 2),
    (512, 1),
    (512, 2),
]


def draw_master() -> Image.Image:
    img = Image.new("RGBA", (MASTER, MASTER), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    d.rounded_rectangle([0, 0, MASTER - 1, MASTER - 1], radius=int(MASTER * 0.22), fill=BACKGROUND)

    # Film-strip sprocket holes down the left and right edges.
    hole_w, hole_h = int(MASTER * 0.075), int(MASTER * 0.075)
    margin = int(MASTER * 0.055)
    for i in range(4):
        y = int(MASTER * 0.16) + i * int(MASTER * 0.19)
        for x in (margin, MASTER - margin - hole_w):
            d.rounded_rectangle(
                [x, y, x + hole_w, y + hole_h], radius=int(hole_w * 0.28), fill=SPROCKET
            )

    # Download arrow: shaft plus head, centred between the sprocket columns.
    cx = MASTER // 2
    shaft_w = int(MASTER * 0.115)
    d.rounded_rectangle(
        [cx - shaft_w // 2, int(MASTER * 0.24), cx + shaft_w // 2, int(MASTER * 0.60)],
        radius=shaft_w // 2,
        fill=ACCENT,
    )
    d.polygon(
        [
            (cx - int(MASTER * 0.20), int(MASTER * 0.53)),
            (cx + int(MASTER * 0.20), int(MASTER * 0.53)),
            (cx, int(MASTER * 0.79)),
        ],
        fill=ACCENT,
    )

    return img


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {os.path.basename(__file__)} <output.icns>", file=sys.stderr)
        return 2
    out = os.path.abspath(sys.argv[1])

    master = draw_master()
    with tempfile.TemporaryDirectory() as tmp:
        iconset = os.path.join(tmp, "icon.iconset")
        os.makedirs(iconset)
        for pt, scale in ICONSET:
            px = pt * scale
            suffix = "" if scale == 1 else "@2x"
            master.resize((px, px), Image.LANCZOS).save(
                os.path.join(iconset, f"icon_{pt}x{pt}{suffix}.png")
            )
        os.makedirs(os.path.dirname(out), exist_ok=True)
        subprocess.run(["iconutil", "-c", "icns", iconset, "-o", out], check=True)

    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
