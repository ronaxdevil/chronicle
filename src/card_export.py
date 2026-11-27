"""Retro-styled PNG completion card generator (Screen Snap Card) saved to MUOS/screenshot/."""

from __future__ import annotations

import re
import textwrap
from datetime import datetime
from pathlib import Path
from typing import Optional

from .journal import JournalEntry
from .scanner import format_duration


def _safe_filename(title: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")
    return slug[:48] or "chronicle_card"


def export_completion_card(
    entry: JournalEntry,
    total_seconds: int,
    screenshot_dir: Path,
    cover_art_path: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
) -> Path:
    """Render a 640x480 retro-styled PNG completion card and save to MUOS/screenshot/."""
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = screenshot_dir / f"Chronicle_{_safe_filename(entry.game_name)}_{stamp}.png"

    try:
        from PIL import Image, ImageDraw, ImageFont
        return _render_with_pillow(
            out_path, entry, total_seconds, cover_art_path, Image, ImageDraw, ImageFont, assets_dir
        )
    except ImportError:
        return _render_with_pygame_or_sdl(out_path, entry, total_seconds, assets_dir)


def _load_pil_font(ImageFont, size: int, bold: bool = False, assets_dir: Optional[Path] = None):
    candidates = []
    if assets_dir:
        candidates.append(str(assets_dir / "fonts" / ("sans-bold.ttf" if bold else "sans-regular.ttf")))
    candidates.extend([
        str(Path(__file__).resolve().parent.parent / "assets" / "fonts" / ("sans-bold.ttf" if bold else "sans-regular.ttf")),
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ])
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _render_with_pillow(
    out_path: Path,
    entry: JournalEntry,
    total_seconds: int,
    cover_art_path: Optional[Path],
    Image,
    ImageDraw,
    ImageFont,
    assets_dir: Optional[Path] = None,
) -> Path:
    w, h = 640, 480
    bg = (15, 23, 34)
    panel = (24, 35, 52)
    border = (48, 69, 96)
    accent = (56, 189, 248)
    orange = (255, 90, 31)
    gold = (250, 204, 21)
    text_fg = (238, 243, 249)
    muted = (147, 167, 190)

    img = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(img)

    # Outer frame & header bar
    d.rounded_rectangle([18, 18, w - 18, h - 18], radius=14, fill=panel, outline=border, width=2)
    d.rectangle([18, 18, w - 18, 72], fill=(20, 30, 46))
    d.line([(18, 72), (w - 18, 72)], fill=border, width=2)

    f_header = _load_pil_font(ImageFont, 18, bold=True, assets_dir=assets_dir)
    f_title = _load_pil_font(ImageFont, 28, bold=True, assets_dir=assets_dir)
    f_sub = _load_pil_font(ImageFont, 16, bold=True, assets_dir=assets_dir)
    f_body = _load_pil_font(ImageFont, 16, bold=False, assets_dir=assets_dir)
    f_meta = _load_pil_font(ImageFont, 13, bold=False, assets_dir=assets_dir)

    d.text((36, 35), "CHRONICLE // COMPLETION CARD", fill=accent, font=f_header)

    # Platform badge
    badge_color = orange if entry.system == "PORTMASTER" else accent
    badge_text = entry.system.upper()
    d.rounded_rectangle([w - 170, 30, w - 34, 60], radius=6, fill=badge_color)
    d.text((w - 158, 36), badge_text[:12], fill=(10, 15, 22) if entry.system != "PORTMASTER" else (255, 255, 255), font=f_sub)

    # Optional cover art on right
    text_max_w = w - 76
    if cover_art_path and cover_art_path.is_file():
        try:
            art = Image.open(cover_art_path).convert("RGB")
            art.thumbnail((160, 210))
            img.paste(art, (w - 196, 94))
            d.rectangle([w - 196, 94, w - 196 + art.width, 94 + art.height], outline=border, width=2)
            text_max_w = w - 230
        except OSError:
            pass

    # Game Title
    y = 94
    for line in textwrap.wrap(entry.game_name, width=28)[:2]:
        d.text((36, y), line, fill=text_fg, font=f_title)
        y += 34

    # Status pill + stars
    y += 10
    status_label = f"STATUS: {entry.status.upper()}"
    d.text((36, y), status_label, fill=(34, 197, 94) if entry.status == "Completed" else accent, font=f_sub)
    y += 28

    stars = ("★" * entry.rating) + ("☆" * (5 - entry.rating)) if entry.rating > 0 else "UNRATED"
    d.text((36, y), f"RATING:  {stars}", fill=gold, font=f_sub)
    y += 28

    playtime_str = format_duration(total_seconds)
    comp_date = entry.completion_date or datetime.now().strftime("%Y-%m-%d")
    d.text((36, y), f"PLAYTIME: {playtime_str}    |    DATE: {comp_date}", fill=muted, font=f_body)
    y += 38

    # Journal Note Box
    d.rounded_rectangle([36, y, w - 36, h - 68], radius=10, fill=(14, 21, 31), outline=border, width=1)
    note_text = entry.note.strip() or "No journal note recorded."
    ny = y + 14
    for line in textwrap.wrap(note_text, width=54)[:5]:
        d.text((52, ny), line, fill=text_fg, font=f_body)
        ny += 24

    # Footer
    d.text((36, h - 46), "Generated on muOS 2606.0 Andromeda — Chronicle Save Historian", fill=muted, font=f_meta)

    img.save(out_path, "PNG")
    return out_path


def _render_with_pygame_or_sdl(
    out_path: Path,
    entry: JournalEntry,
    total_seconds: int,
    assets_dir: Optional[Path] = None,
) -> Path:
    from .ui.theme import FontBook, UIMetrics, get_graphics_backend

    gfx = get_graphics_backend()
    if hasattr(gfx, "font") and hasattr(gfx.font, "init"):
        try:
            gfx.font.init()
        except Exception:
            pass
    if assets_dir is None:
        assets_dir = Path(__file__).resolve().parent.parent / "assets"

    metrics = UIMetrics(640, 480)
    fonts = FontBook(assets_dir, metrics, backend=gfx)
    surf = gfx.Surface((640, 480))
    surf.fill((15, 23, 34))
    gfx.draw.rect(surf, (24, 35, 52), (18, 18, 604, 444), border_radius=12)
    gfx.draw.rect(surf, (48, 69, 96), (18, 18, 604, 444), width=2, border_radius=12)
    gfx.draw.rect(surf, (20, 30, 46), (18, 18, 604, 54))
    gfx.draw.line(surf, (48, 69, 96), (18, 72), (622, 72), width=2)

    surf.blit(fonts.heading.render("CHRONICLE // COMPLETION CARD", True, (56, 189, 248)), (36, 35))
    badge_color = (255, 90, 31) if entry.system == "PORTMASTER" else (56, 189, 248)
    badge_fg = (255, 255, 255) if entry.system == "PORTMASTER" else (10, 15, 22)
    gfx.draw.rect(surf, badge_color, (470, 30, 136, 30), border_radius=6)
    surf.blit(fonts.body_bold.render(entry.system.upper()[:12], True, badge_fg), (482, 36))

    y = 94
    for line in textwrap.wrap(entry.game_name, width=28)[:2]:
        surf.blit(fonts.title.render(line, True, (238, 243, 249)), (36, y))
        y += 30

    y += 10
    status_col = (34, 197, 94) if entry.status == "Completed" else (56, 189, 248)
    surf.blit(fonts.body_bold.render(f"STATUS: {entry.status.upper()}", True, status_col), (36, y))
    y += 28
    stars = ("*" * entry.rating) if entry.rating > 0 else "UNRATED"
    surf.blit(fonts.body_bold.render(f"RATING: {stars}", True, (250, 204, 21)), (36, y))
    y += 28
    comp_date = entry.completion_date or datetime.now().strftime("%Y-%m-%d")
    surf.blit(
        fonts.body.render(f"PLAYTIME: {format_duration(total_seconds)}  |  DATE: {comp_date}", True, (147, 167, 190)),
        (36, y),
    )
    y += 38

    gfx.draw.rect(surf, (14, 21, 31), (36, y, 568, 412 - y), border_radius=10)
    note_text = entry.note.strip() or "No journal note recorded."
    ny = y + 14
    for line in textwrap.wrap(note_text, width=54)[:5]:
        surf.blit(fonts.body.render(line, True, (238, 243, 249)), (52, ny))
        ny += 24

    surf.blit(
        fonts.small.render("Generated on muOS 2606.0 Andromeda — Chronicle Save Historian", True, (147, 167, 190)),
        (36, 434),
    )

    gfx.image.save(surf, str(out_path))
    return out_path
