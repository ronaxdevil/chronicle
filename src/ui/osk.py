"""Gamepad-driven On-Screen Keyboard (OSK) for entering short journal notes."""

from __future__ import annotations

from typing import List, Optional

from .theme import PALETTE, FontBook, UIMetrics

ROWS_LOWER = [
    list("1234567890"),
    list("qwertyuiop"),
    list("asdfghjkl'"),
    list("zxcvbnm,.!"),
    ["SHIFT", "SPACE", "BKSP", "DONE"],
]

ROWS_UPPER = [
    list("!@#$%^&*()"),
    list("QWERTYUIOP"),
    list("ASDFGHJKL:"),
    list("ZXCVBNM?-_"),
    ["SHIFT", "SPACE", "BKSP", "DONE"],
]


class OnScreenKeyboard:
    def __init__(self, initial_text: str = "", title: str = "Edit Journal Note", max_len: int = 120) -> None:
        self.text = initial_text
        self.title = title
        self.max_len = max_len
        self.row = 1
        self.col = 0
        self.shifted = False
        self.done = False
        self.cancelled = False

    @property
    def layout(self) -> List[List[str]]:
        return ROWS_UPPER if self.shifted else ROWS_LOWER

    def move(self, dr: int, dc: int) -> None:
        rows = self.layout
        self.row = (self.row + dr) % len(rows)
        self.col = min(self.col, len(rows[self.row]) - 1)
        if dc != 0:
            self.col = (self.col + dc) % len(rows[self.row])

    def press_confirm(self) -> None:
        key = self.layout[self.row][self.col]
        if key == "SHIFT":
            self.shifted = not self.shifted
        elif key == "SPACE":
            if len(self.text) < self.max_len:
                self.text += " "
        elif key == "BKSP":
            self.text = self.text[:-1]
        elif key == "DONE":
            self.done = True
        else:
            if len(self.text) < self.max_len:
                self.text += key

    def backspace(self) -> None:
        self.text = self.text[:-1]

    def space(self) -> None:
        if len(self.text) < self.max_len:
            self.text += " "

    def handle_unicode(self, ch: str) -> None:
        """Allow direct keyboard typing in desktop --dev mode."""
        if ch and ch.isprintable() and len(self.text) < self.max_len:
            self.text += ch

    def draw(self, pygame, surface, metrics: UIMetrics, fonts: FontBook) -> None:
        overlay = pygame.Surface((metrics.w, metrics.h), pygame.SRCALPHA)
        overlay.fill((6, 10, 16, 230))
        surface.blit(overlay, (0, 0))

        pad = metrics.pad * 2
        box = pygame.Rect(pad, pad, metrics.w - pad * 2, metrics.h - pad * 2)
        pygame.draw.rect(surface, PALETTE.card_bg, box, border_radius=12)
        pygame.draw.rect(surface, PALETTE.border_active, box, width=2, border_radius=12)

        t = fonts.heading.render(self.title, True, PALETTE.accent)
        surface.blit(t, (box.x + 16, box.y + 12))

        # Text input preview box
        inp_rect = pygame.Rect(box.x + 16, box.y + 42, box.width - 32, 42)
        pygame.draw.rect(surface, (11, 17, 26), inp_rect, border_radius=6)
        pygame.draw.rect(surface, PALETTE.border, inp_rect, width=1, border_radius=6)
        display_txt = (self.text + "_")[-54:]
        txt_surf = fonts.body.render(display_txt, True, PALETTE.white)
        surface.blit(txt_surf, (inp_rect.x + 10, inp_rect.y + (inp_rect.height - txt_surf.get_height()) // 2))

        # Key grid
        grid_top = inp_rect.bottom + 14
        grid_h = box.bottom - grid_top - 36
        rows = self.layout
        row_h = max(30, (grid_h - (len(rows) - 1) * 6) // len(rows))

        for r_idx, row_keys in enumerate(rows):
            n_cols = len(row_keys)
            key_w = (box.width - 32 - (n_cols - 1) * 6) // n_cols
            ky = grid_top + r_idx * (row_h + 6)
            for c_idx, key in enumerate(row_keys):
                kx = box.x + 16 + c_idx * (key_w + 6)
                krect = pygame.Rect(kx, ky, key_w, row_h)
                is_sel = (r_idx == self.row and c_idx == self.col)
                bg = PALETTE.orange if (key == "DONE" and is_sel) else (
                    PALETTE.tab_active if is_sel else (18, 28, 43)
                )
                pygame.draw.rect(surface, bg, krect, border_radius=5)
                lbl = fonts.body_bold.render(key, True, PALETTE.white if is_sel else PALETTE.text_primary)
                surface.blit(lbl, (krect.x + (krect.width - lbl.get_width()) // 2, krect.y + (krect.height - lbl.get_height()) // 2))

        hint = fonts.small.render("[A] Type  [X] Backspace  [Y] Space  [START] Save  [B] Cancel", True, PALETTE.text_secondary)
        surface.blit(hint, (box.x + 16, box.bottom - 24))
