"""High-contrast handheld UI palette, resolution scaling, and font loader."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

Color = Tuple[int, int, int]


@dataclass(frozen=True)
class ThemePalette:
    bg: Color = (14, 21, 32)
    sidebar_bg: Color = (18, 27, 41)
    card_bg: Color = (24, 35, 52)
    card_selected: Color = (32, 49, 74)
    border: Color = (45, 64, 90)
    border_active: Color = (56, 189, 248)
    text_primary: Color = (240, 244, 249)
    text_secondary: Color = (148, 168, 192)
    text_dark: Color = (10, 16, 24)
    accent: Color = (56, 189, 248)
    tab_active: Color = (43, 125, 233)
    orange: Color = (255, 90, 31)
    green: Color = (34, 197, 94)
    amber: Color = (250, 204, 21)
    red: Color = (239, 68, 68)
    white: Color = (255, 255, 255)
    black: Color = (0, 0, 0)


PALETTE = ThemePalette()


class UIMetrics:
    """Responsive layout metrics scaling cleanly across 640x480, 720x480, and 720x720."""

    def __init__(self, width: int, height: int) -> None:
        self.w = width
        self.h = height
        self.scale = min(width / 640.0, height / 480.0)
        self.header_h = max(38, int(44 * self.scale))
        self.footer_h = max(32, int(36 * self.scale))
        self.status_h = max(28, int(32 * self.scale))
        self.sidebar_w = max(136, int(width * 0.24))
        self.pad = max(8, int(12 * self.scale))
        self.radius = max(6, int(8 * self.scale))
        self.row_h = max(52, int(58 * self.scale))

    def sz(self, px: int) -> int:
        return max(10, int(round(px * self.scale)))


def get_graphics_backend(prefer_sdl2: bool = False):
    """Return pygame when available (unless SDL2 is preferred), else pure-Python PySDL2 backend."""
    if not prefer_sdl2:
        try:
            import pygame  # type: ignore
            return pygame
        except ImportError:
            pass
    from . import sdl_backend
    return sdl_backend


class FontBook:
    """Loads crisp sans/mono fonts with safe muOS & desktop fallbacks."""

    def __init__(self, assets_dir: Path, metrics: UIMetrics, backend=None) -> None:
        self.pygame = backend if backend is not None else get_graphics_backend()
        self.metrics = metrics
        self._sans_path = self._find_font(
            [
                assets_dir / "fonts" / "sans-regular.ttf",
                Path("/opt/muos/share/font/default.ttf"),
                Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"),
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            ]
        )
        self._bold_path = self._find_font(
            [
                assets_dir / "fonts" / "sans-bold.ttf",
                Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            ]
        ) or self._sans_path
        self._mono_path = self._find_font(
            [
                assets_dir / "fonts" / "mono-regular.ttf",
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
                Path("/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf"),
            ]
        ) or self._sans_path

        self.title = self._load(self._bold_path, metrics.sz(18))
        self.heading = self._load(self._bold_path, metrics.sz(15))
        self.body = self._load(self._sans_path, metrics.sz(14))
        self.body_bold = self._load(self._bold_path, metrics.sz(14))
        self.small = self._load(self._sans_path, metrics.sz(12))
        self.badge = self._load(self._bold_path, metrics.sz(11))
        self.mono = self._load(self._mono_path, metrics.sz(12))

    @staticmethod
    def _find_font(candidates) -> Optional[Path]:
        for p in candidates:
            if p.is_file():
                return p
        return None

    def _load(self, path: Optional[Path], size: int):
        if path and path.is_file():
            try:
                return self.pygame.font.Font(str(path), size)
            except Exception:
                pass
        return self.pygame.font.SysFont("sans", size)
