"""Reusable Pygame UI components: headers, tabs, badges, progress bars, modals, and QR screen."""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from ..scanner import system_display_name
from .theme import PALETTE, FontBook, UIMetrics


def truncate_text(font, text: str, max_width: int) -> str:
    if font.size(text)[0] <= max_width:
        return text
    ellipsis = "..."
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.size(text[:mid] + ellipsis)[0] <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ellipsis


def draw_badge(
    pygame,
    surface,
    fonts: FontBook,
    text: str,
    x: int,
    y: int,
    bg_color: Tuple[int, int, int],
    fg_color: Tuple[int, int, int] = PALETTE.text_dark,
) -> int:
    label = fonts.badge.render(text, True, fg_color)
    pad_x, pad_y = 7, 3
    rect = pygame.Rect(x, y, label.get_width() + pad_x * 2, label.get_height() + pad_y * 2)
    pygame.draw.rect(surface, bg_color, rect, border_radius=4)
    surface.blit(label, (x + pad_x, y + pad_y))
    return rect.width


def draw_header(
    pygame,
    surface,
    metrics: UIMetrics,
    fonts: FontBook,
    cloud_status_text: str,
    cloud_ok: bool,
) -> None:
    rect = pygame.Rect(0, 0, metrics.w, metrics.header_h)
    pygame.draw.rect(surface, PALETTE.sidebar_bg, rect)
    pygame.draw.line(surface, PALETTE.border, (0, metrics.header_h - 1), (metrics.w, metrics.header_h - 1), 1)

    # Left app title
    title_surf = fonts.title.render("CHRONICLE", True, PALETTE.accent)
    surface.blit(title_surf, (metrics.pad, (metrics.header_h - title_surf.get_height()) // 2))

    # Right cloud status indicator
    dot_color = PALETTE.green if cloud_ok else PALETTE.amber
    status_surf = fonts.small.render(cloud_status_text, True, PALETTE.text_primary if cloud_ok else PALETTE.text_secondary)
    sx = metrics.w - metrics.pad - status_surf.get_width()
    sy = (metrics.header_h - status_surf.get_height()) // 2
    pygame.draw.circle(surface, dot_color, (sx - 10, metrics.header_h // 2), 4)
    surface.blit(status_surf, (sx, sy))


def draw_sidebar(
    pygame,
    surface,
    metrics: UIMetrics,
    fonts: FontBook,
    tabs: Sequence[str],
    active_tab: int,
) -> None:
    top = metrics.header_h
    bottom = metrics.h - metrics.footer_h - metrics.status_h
    rect = pygame.Rect(0, top, metrics.sidebar_w, bottom - top)
    pygame.draw.rect(surface, PALETTE.sidebar_bg, rect)
    pygame.draw.line(surface, PALETTE.border, (metrics.sidebar_w - 1, top), (metrics.sidebar_w - 1, bottom), 1)

    y = top + metrics.pad
    item_h = max(36, int(40 * metrics.scale))
    for i, label in enumerate(tabs):
        item_rect = pygame.Rect(metrics.pad // 2, y, metrics.sidebar_w - metrics.pad, item_h)
        is_active = i == active_tab
        if is_active:
            pygame.draw.rect(surface, PALETTE.tab_active, item_rect, border_radius=6)
        txt_color = PALETTE.white if is_active else PALETTE.text_secondary
        txt = fonts.body_bold.render(label, True, txt_color)
        surface.blit(txt, (item_rect.x + 12, item_rect.y + (item_h - txt.get_height()) // 2))
        y += item_h + 6


def draw_status_and_footer(
    pygame,
    surface,
    metrics: UIMetrics,
    fonts: FontBook,
    status_text: str,
    hints: Sequence[Tuple[str, str]],
) -> None:
    status_y = metrics.h - metrics.footer_h - metrics.status_h
    pygame.draw.rect(surface, (16, 25, 38), (0, status_y, metrics.w, metrics.status_h))
    pygame.draw.line(surface, PALETTE.border, (0, status_y), (metrics.w, status_y), 1)

    clipped = truncate_text(fonts.small, status_text, metrics.w - metrics.pad * 2)
    s_surf = fonts.small.render(clipped, True, PALETTE.text_primary)
    surface.blit(s_surf, (metrics.pad, status_y + (metrics.status_h - s_surf.get_height()) // 2))

    footer_y = metrics.h - metrics.footer_h
    pygame.draw.rect(surface, PALETTE.sidebar_bg, (0, footer_y, metrics.w, metrics.footer_h))
    pygame.draw.line(surface, PALETTE.border, (0, footer_y), (metrics.w, footer_y), 1)

    x = metrics.pad
    for key_lbl, desc in hints:
        if x > metrics.w - 80:
            break
        bw = draw_badge(pygame, surface, fonts, key_lbl, x, footer_y + (metrics.footer_h - 20) // 2, PALETTE.card_selected, PALETTE.accent)
        x += bw + 5
        d_surf = fonts.small.render(desc, True, PALETTE.text_secondary)
        surface.blit(d_surf, (x, footer_y + (metrics.footer_h - d_surf.get_height()) // 2))
        x += d_surf.get_width() + 14


def draw_progress_bar(
    pygame,
    surface,
    x: int,
    y: int,
    w: int,
    h: int,
    ratio: float,
    fill_color: Tuple[int, int, int] = PALETTE.accent,
) -> None:
    ratio = max(0.0, min(1.0, ratio))
    pygame.draw.rect(surface, (12, 19, 29), (x, y, w, h), border_radius=h // 2)
    fill_w = int(w * ratio)
    if fill_w > 0:
        pygame.draw.rect(surface, fill_color, (x, y, max(h, fill_w), h), border_radius=h // 2)


def draw_modal_menu(
    pygame,
    surface,
    metrics: UIMetrics,
    fonts: FontBook,
    title: str,
    subtitle: str,
    options: Sequence[str],
    selected_idx: int,
) -> None:
    overlay = pygame.Surface((metrics.w, metrics.h), pygame.SRCALPHA)
    overlay.fill((6, 10, 16, 200))
    surface.blit(overlay, (0, 0))

    mw = min(metrics.w - 48, int(420 * metrics.scale))
    opt_h = max(34, int(36 * metrics.scale))
    mh = min(metrics.h - 48, 92 + len(options) * (opt_h + 6))
    mx = (metrics.w - mw) // 2
    my = (metrics.h - mh) // 2

    pygame.draw.rect(surface, PALETTE.card_bg, (mx, my, mw, mh), border_radius=12)
    pygame.draw.rect(surface, PALETTE.border_active, (mx, my, mw, mh), width=2, border_radius=12)

    t_surf = fonts.heading.render(truncate_text(fonts.heading, title, mw - 28), True, PALETTE.white)
    surface.blit(t_surf, (mx + 16, my + 14))
    if subtitle:
        s_surf = fonts.small.render(truncate_text(fonts.small, subtitle, mw - 28), True, PALETTE.text_secondary)
        surface.blit(s_surf, (mx + 16, my + 38))

    oy = my + 66
    for idx, label in enumerate(options):
        row_rect = pygame.Rect(mx + 14, oy, mw - 28, opt_h)
        is_sel = idx == selected_idx
        pygame.draw.rect(
            surface,
            PALETTE.tab_active if is_sel else (16, 25, 38),
            row_rect,
            border_radius=6,
        )
        lbl = fonts.body_bold.render(label, True, PALETTE.white if is_sel else PALETTE.text_primary)
        surface.blit(lbl, (row_rect.x + 12, row_rect.y + (opt_h - lbl.get_height()) // 2))
        oy += opt_h + 6


def draw_qr_setup_screen(
    pygame,
    surface,
    metrics: UIMetrics,
    fonts: FontBook,
    qr_matrix: List[List[bool]],
    url: str,
    status_message: str,
    connected_remote: Optional[str],
) -> None:
    overlay = pygame.Surface((metrics.w, metrics.h), pygame.SRCALPHA)
    overlay.fill((8, 12, 20, 235))
    surface.blit(overlay, (0, 0))

    pad = metrics.pad * 2
    box = pygame.Rect(pad, pad, metrics.w - pad * 2, metrics.h - pad * 2)
    pygame.draw.rect(surface, PALETTE.card_bg, box, border_radius=12)
    pygame.draw.rect(surface, PALETTE.border_active, box, width=2, border_radius=12)

    title = fonts.title.render("PHONE-ONLY CLOUD SETUP", True, PALETTE.accent)
    surface.blit(title, (box.x + 18, box.y + 16))

    # Render QR code with 4-module white quiet zone on the left
    n = len(qr_matrix)
    quiet = 3
    avail_qr = min(box.height - 96, int(box.width * 0.44))
    cell = max(3, avail_qr // (n + quiet * 2))
    qr_px = cell * (n + quiet * 2)
    qx = box.x + 20
    qy = box.y + 58

    pygame.draw.rect(surface, PALETTE.white, (qx, qy, qr_px, qr_px), border_radius=6)
    for r in range(n):
        for c in range(n):
            if qr_matrix[r][c]:
                pygame.draw.rect(
                    surface,
                    PALETTE.black,
                    (qx + (c + quiet) * cell, qy + (r + quiet) * cell, cell, cell),
                )

    # Instructions on the right
    ix = qx + qr_px + 20
    iw = box.right - ix - 16
    iy = qy
    lines = [
        ("1. Scan QR with your phone", PALETTE.text_primary),
        ("   (same Wi-Fi network)", PALETTE.text_secondary),
        ("2. Or open in browser:", PALETTE.text_primary),
        (url, PALETTE.accent),
        ("3. Pick Google Drive, Dropbox,", PALETTE.text_secondary),
        ("   OneDrive, MEGA, WebDAV, S3", PALETTE.text_secondary),
        ("4. Follow phone steps — config", PALETTE.text_secondary),
        ("   saves automatically!", PALETTE.text_secondary),
    ]
    for line, color in lines:
        f = fonts.mono if line.startswith("http") else fonts.small
        surf = f.render(truncate_text(f, line, iw), True, color)
        surface.blit(surf, (ix, iy))
        iy += surf.get_height() + 6

    # Status pill at bottom of modal
    st_color = PALETTE.green if connected_remote else PALETTE.amber
    st_text = f"STATUS: {status_message}"
    st_surf = fonts.body_bold.render(truncate_text(fonts.body_bold, st_text, box.width - 36), True, st_color)
    surface.blit(st_surf, (box.x + 18, box.bottom - 54))

    hint = fonts.small.render("[B] Close Wizard & Return to Cloud Sync", True, PALETTE.text_secondary)
    surface.blit(hint, (box.x + 18, box.bottom - 28))


def draw_transfer_progress_modal(
    pygame,
    surface,
    metrics: UIMetrics,
    fonts: FontBook,
    progress,
) -> None:
    """Render an animated upload/download progress modal over the current screen."""
    overlay = pygame.Surface((metrics.w, metrics.h), pygame.SRCALPHA)
    overlay.fill((6, 10, 16, 210))
    surface.blit(overlay, (0, 0))

    mw = min(metrics.w - 48, int(450 * metrics.scale))
    mh = max(172, int(186 * metrics.scale))
    mx = (metrics.w - mw) // 2
    my = (metrics.h - mh) // 2

    is_download = getattr(progress, "direction", "upload") == "download"
    bar_color = PALETTE.accent if is_download else PALETTE.green
    header_txt = "DOWNLOADING FROM CLOUD" if is_download else "UPLOADING TO CLOUD"
    total_items = max(1, int(getattr(progress, "total_items", 1) or 1))
    cur_idx = max(1, int(getattr(progress, "current_index", 1) or 1))
    if total_items > 1:
        header_txt = f"{header_txt} ({cur_idx}/{total_items})"

    pygame.draw.rect(surface, PALETTE.card_bg, (mx, my, mw, mh), border_radius=12)
    pygame.draw.rect(surface, bar_color, (mx, my, mw, mh), width=2, border_radius=12)

    h_surf = fonts.heading.render(truncate_text(fonts.heading, header_txt, mw - 32), True, bar_color)
    surface.blit(h_surf, (mx + 16, my + 14))

    # System badge + game name
    sys_name = str(getattr(progress, "system", "") or "").strip()
    gx = mx + 16
    gy = my + 46
    if sys_name:
        is_pm = sys_name == "PORTMASTER"
        bcol = PALETTE.orange if is_pm else PALETTE.accent
        bfg = PALETTE.white if is_pm else PALETTE.text_dark
        badge_lbl = sys_name if sys_name.upper() in ("CLOUD", "JOURNAL") else system_display_name(sys_name)
        bw = draw_badge(pygame, surface, fonts, badge_lbl, gx, gy, bcol, bfg)
        gx += bw + 8

    g_name = str(getattr(progress, "game_name", "") or "Save Data")
    g_surf = fonts.body_bold.render(truncate_text(fonts.body_bold, g_name, mx + mw - 16 - gx), True, PALETTE.white)
    surface.blit(g_surf, (gx, gy))

    # Stage & bytes/speed detail
    stage_txt = str(getattr(progress, "stage", "Working...") or "Working...")
    st_surf = fonts.small.render(truncate_text(fonts.small, stage_txt, mw - 32), True, PALETTE.text_primary)
    surface.blit(st_surf, (mx + 16, my + 80))

    ratio = max(0.0, min(1.0, float(getattr(progress, "ratio", 0.0) or 0.0)))
    pct = int(round(ratio * 100))
    pct_surf = fonts.body_bold.render(f"{pct}%", True, bar_color)
    bar_x = mx + 16
    bar_y = my + 106
    bar_w = mw - 32 - pct_surf.get_width() - 12
    bar_h = max(14, int(16 * metrics.scale))
    draw_progress_bar(pygame, surface, bar_x, bar_y, max(60, bar_w), bar_h, ratio, bar_color)
    surface.blit(pct_surf, (mx + mw - 16 - pct_surf.get_width(), bar_y - 1))

    detail = str(getattr(progress, "detail", "") or "")
    if not detail:
        done_b = int(getattr(progress, "bytes_done", 0) or 0)
        tot_b = int(getattr(progress, "bytes_total", 0) or 0)
        if tot_b > 0:
            detail = f"{max(1, done_b // 1024)} KB / {max(1, tot_b // 1024)} KB"
    if detail:
        d_surf = fonts.mono.render(truncate_text(fonts.mono, detail, mw - 32), True, PALETTE.text_secondary)
        surface.blit(d_surf, (mx + 16, bar_y + bar_h + 10))

    hint_txt = "Cancelling..." if getattr(progress, "cancelled", False) else "[B] Cancel Transfer"
    hint_surf = fonts.small.render(hint_txt, True, PALETTE.text_secondary)
    surface.blit(hint_surf, (mx + 16, my + mh - 26))
