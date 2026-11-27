#!/usr/bin/env python3
"""Generate crisp minimalist monochrome vector SVG & PNG icons for muOS Andromeda (glyph/chronicle.svg + chronicle.png)."""

from pathlib import Path
from PIL import Image, ImageDraw

CHRONICLE_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">
  <path fill="#FFFFFF" fill-rule="evenodd" d="M5.5 2.5A2.5 2.5 0 0 0 3 5v14a2.5 2.5 0 0 0 2.5 2.5h13A2.5 2.5 0 0 0 21 19V5a2.5 2.5 0 0 0-2.5-2.5h-13zm0 2H8v15H5.5a.5.5 0 0 1-.5-.5V5a.5.5 0 0 1 .5-.5zm4.5 0h4v5.2l1.8-1.35a.5.5 0 0 1 .6 0L18.2 9.7V4.5h.3a.5.5 0 0 1 .5.5v14a.5.5 0 0 1-.5.5H10v-15z"/>
  <rect x="11.5" y="12.2" width="6" height="1.5" rx="0.75" fill="#FFFFFF"/>
  <rect x="11.5" y="15.0" width="4.6" height="1.5" rx="0.75" fill="#FFFFFF"/>
  <rect x="11.5" y="17.8" width="3.2" height="1.5" rx="0.75" fill="#FFFFFF"/>
</svg>
"""


def generate_svg(out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(CHRONICLE_SVG, encoding="utf-8")
    print(f"Generated {out_path}")


def generate_icon(out_path: Path, size: int = 128) -> None:
    # Render at 4x for crisp antialiasing, then downsample
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    fg = (255, 255, 255, 255)
    pad = int(s * 0.14)
    stroke = int(s * 0.055)
    radius = int(s * 0.12)

    # Outer book / journal frame
    left, top, right, bottom = pad, int(s * 0.12), s - pad, int(s * 0.88)
    d.rounded_rectangle([left, top, right, bottom], radius=radius, outline=fg, width=stroke)

    # Vertical spine line on left
    spine_x = left + int((right - left) * 0.24)
    d.line([(spine_x, top + stroke // 2), (spine_x, bottom - stroke // 2)], fill=fg, width=stroke)

    # Bookmark ribbon notch at top-right
    bm_left = right - int((right - left) * 0.28)
    bm_right = right - int((right - left) * 0.12)
    bm_bottom = top + int((bottom - top) * 0.34)
    bm_mid = (bm_left + bm_right) // 2
    d.polygon(
        [
            (bm_left, top + stroke // 2),
            (bm_right, top + stroke // 2),
            (bm_right, bm_bottom),
            (bm_mid, bm_bottom - int(s * 0.065)),
            (bm_left, bm_bottom),
        ],
        fill=fg,
    )

    # Minimalist save-disk / timeline lines inside the journal page
    content_l = spine_x + int(s * 0.08)
    content_r = right - int(s * 0.10)
    y1 = top + int((bottom - top) * 0.48)
    y2 = top + int((bottom - top) * 0.62)
    y3 = top + int((bottom - top) * 0.76)

    for y, frac in [(y1, 1.0), (y2, 0.78), (y3, 0.56)]:
        x_end = content_l + int((content_r - content_l) * frac)
        d.rounded_rectangle(
            [content_l, y - stroke // 2, x_end, y + stroke // 2],
            radius=stroke // 2,
            fill=fg,
        )

    final_img = img.resize((size, size), Image.Resampling.LANCZOS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    final_img.save(out_path, "PNG")
    print(f"Generated {out_path} ({size}x{size})")


if __name__ == "__main__":
    glyph_dir = Path(__file__).resolve().parent
    grid_dir = glyph_dir.parent / "grid"
    for target_dir in (glyph_dir, grid_dir):
        generate_svg(target_dir / "chronicle.svg")
        generate_icon(target_dir / "chronicle.png")
