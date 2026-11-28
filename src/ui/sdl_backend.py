"""Pure-Python PySDL2 compatibility backend for muOS handhelds without Pygame.

Exposes the subset of the ``pygame`` API used by Chronicle (display, surfaces,
drawing primitives, TTF fonts, events, gamecontrollers, and PNG saving) backed
by system ``libSDL2-2.0.so.0`` and ``libSDL2_ttf-2.0.so.0``.
"""

from __future__ import annotations

import ctypes
import importlib.util
import math
import os
import struct
import sys
import time as _py_time
import zlib
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Optional, Tuple

_APP_ROOT = Path(__file__).resolve().parent.parent.parent
_DEPS_DIR = _APP_ROOT / "deps"
if _DEPS_DIR.is_dir() and str(_DEPS_DIR) not in sys.path:
    sys.path.insert(0, str(_DEPS_DIR))


def _configure_dll_path() -> None:
    if os.environ.get("PYSDL2_DLL_PATH"):
        return
    if sys.platform.startswith("linux") and Path("/usr/lib/libSDL2-2.0.so.0").exists():
        os.environ["PYSDL2_DLL_PATH"] = "/usr/lib"
        return
    spec = importlib.util.find_spec("pygame")
    if spec and spec.origin:
        pg_dir = Path(spec.origin).parent
        if any(pg_dir.glob("*SDL2*")):
            os.environ["PYSDL2_DLL_PATH"] = str(pg_dir)


_configure_dll_path()

sdl2 = None  # type: ignore
ttf = None  # type: ignore


def _ensure_sdl2():
    global sdl2, ttf
    if sdl2 is not None:
        return sdl2, ttf
    import sdl2 as _sdl2  # type: ignore

    try:
        import sdl2.sdlttf as _ttf  # type: ignore
    except Exception:  # pragma: no cover
        _ttf = None
    sdl2 = _sdl2
    ttf = _ttf
    _populate_sdl_constants()
    return sdl2, ttf


SRCALPHA = 1
FULLSCREEN = 1

QUIT = 1
KEYDOWN = 2
JOYBUTTONDOWN = 3
JOYHATMOTION = 4

# Standard SDL2 keycode values (refreshed from sdl2 module once loaded)
K_UP = 0x40000052
K_DOWN = 0x40000051
K_LEFT = 0x40000050
K_RIGHT = 0x4000004F
K_RETURN = 13
K_SPACE = 32
K_ESCAPE = 27
K_BACKSPACE = 8
K_x = ord("x")
K_y = ord("y")
K_q = ord("q")
K_e = ord("e")
K_TAB = 9
K_s = ord("s")
K_h = ord("h")

_KEY_UNICODE: Dict[int, str] = {}
_CONTROLLER_BTN_MAP: Dict[int, int] = {}
_DPAD_BUTTONS: Dict[int, Tuple[int, int]] = {}


def _populate_sdl_constants() -> None:
    global K_UP, K_DOWN, K_LEFT, K_RIGHT, K_RETURN, K_SPACE, K_ESCAPE, K_BACKSPACE
    global K_x, K_y, K_q, K_e, K_TAB, K_s, K_h
    if sdl2 is None:
        return
    K_UP = sdl2.SDLK_UP
    K_DOWN = sdl2.SDLK_DOWN
    K_LEFT = sdl2.SDLK_LEFT
    K_RIGHT = sdl2.SDLK_RIGHT
    K_RETURN = sdl2.SDLK_RETURN
    K_SPACE = sdl2.SDLK_SPACE
    K_ESCAPE = sdl2.SDLK_ESCAPE
    K_BACKSPACE = sdl2.SDLK_BACKSPACE
    K_x = sdl2.SDLK_x
    K_y = sdl2.SDLK_y
    K_q = sdl2.SDLK_q
    K_e = sdl2.SDLK_e
    K_TAB = sdl2.SDLK_TAB
    K_s = sdl2.SDLK_s
    K_h = sdl2.SDLK_h

    _KEY_UNICODE.clear()
    _KEY_UNICODE.update({
        sdl2.SDLK_SPACE: " ",
        sdl2.SDLK_EXCLAIM: "!",
        sdl2.SDLK_QUOTEDBL: '"',
        sdl2.SDLK_HASH: "#",
        sdl2.SDLK_DOLLAR: "$",
        sdl2.SDLK_AMPERSAND: "&",
        sdl2.SDLK_QUOTE: "'",
        sdl2.SDLK_LEFTPAREN: "(",
        sdl2.SDLK_RIGHTPAREN: ")",
        sdl2.SDLK_ASTERISK: "*",
        sdl2.SDLK_PLUS: "+",
        sdl2.SDLK_COMMA: ",",
        sdl2.SDLK_MINUS: "-",
        sdl2.SDLK_PERIOD: ".",
        sdl2.SDLK_SLASH: "/",
        sdl2.SDLK_COLON: ":",
        sdl2.SDLK_SEMICOLON: ";",
        sdl2.SDLK_EQUALS: "=",
        sdl2.SDLK_QUESTION: "?",
        sdl2.SDLK_AT: "@",
        sdl2.SDLK_UNDERSCORE: "_",
    })
    _CONTROLLER_BTN_MAP.clear()
    _CONTROLLER_BTN_MAP.update({
        sdl2.SDL_CONTROLLER_BUTTON_A: 0,
        sdl2.SDL_CONTROLLER_BUTTON_B: 1,
        sdl2.SDL_CONTROLLER_BUTTON_X: 2,
        sdl2.SDL_CONTROLLER_BUTTON_Y: 3,
        sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER: 4,
        sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER: 5,
        sdl2.SDL_CONTROLLER_BUTTON_BACK: 6,
        sdl2.SDL_CONTROLLER_BUTTON_START: 7,
    })
    _DPAD_BUTTONS.clear()
    _DPAD_BUTTONS.update({
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP: (0, 1),
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN: (0, -1),
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT: (-1, 0),
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT: (1, 0),
    })


class Rect:
    """Minimal pygame.Rect-compatible rectangle."""

    def __init__(self, x, y=None, w=None, h=None) -> None:
        if y is None and hasattr(x, "__len__"):
            x, y, w, h = x[0], x[1], x[2], x[3]
        self.x = int(x)
        self.y = int(y or 0)
        self.w = int(w or 0)
        self.h = int(h or 0)

    @property
    def width(self) -> int:
        return self.w

    @property
    def height(self) -> int:
        return self.h

    @property
    def left(self) -> int:
        return self.x

    @property
    def top(self) -> int:
        return self.y

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h


def _coerce_rect(r) -> Rect:
    if isinstance(r, Rect):
        return r
    return Rect(r[0], r[1], r[2], r[3])


def _coerce_color(c) -> Tuple[int, int, int, int]:
    if len(c) >= 4:
        return int(c[0]), int(c[1]), int(c[2]), int(c[3])
    return int(c[0]), int(c[1]), int(c[2]), 255


def _write_png_rgba(path: Path, width: int, height: int, rgba: bytes) -> None:
    """Write a compressed RGBA PNG using only Python stdlib."""
    stride = width * 4
    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)
        start = y * stride
        raw_rows.extend(rgba[start : start + stride])

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    png_bytes = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png_bytes)


class Surface:
    """Offscreen RGBA pixel surface (also used for text renders & overlays)."""

    def __init__(self, size: Tuple[int, int], flags: int = 0) -> None:
        self.w = max(0, int(size[0]))
        self.h = max(0, int(size[1]))
        self.flags = flags
        self._rgba = bytearray(self.w * self.h * 4)
        self._sdl_surface = None
        self._solid_rgba: Optional[Tuple[int, int, int, int]] = None
        self._tex_key: Optional[Tuple[int, str, Tuple[int, int, int, int]]] = None

    def __del__(self) -> None:
        surf = getattr(self, "_sdl_surface", None)
        if surf and sdl2 is not None:
            try:
                sdl2.SDL_FreeSurface(surf)
            except Exception:
                pass
            self._sdl_surface = None

    def get_width(self) -> int:
        return self.w

    def get_height(self) -> int:
        return self.h

    def fill(self, color) -> None:
        r, g, b, a = _coerce_color(color)
        self._solid_rgba = (r, g, b, a)
        self._tex_key = None
        if self._sdl_surface and sdl2 is not None:
            sdl2.SDL_FreeSurface(self._sdl_surface)
            self._sdl_surface = None
        if self.w > 0 and self.h > 0:
            self._rgba[:] = bytes((r, g, b, a)) * (self.w * self.h)

    def _blend_pixel(self, x: int, y: int, r: int, g: int, b: int, a: int) -> None:
        if x < 0 or y < 0 or x >= self.w or y >= self.h or a <= 0:
            return
        idx = (y * self.w + x) * 4
        if a == 255:
            self._rgba[idx] = r
            self._rgba[idx + 1] = g
            self._rgba[idx + 2] = b
            self._rgba[idx + 3] = 255
        else:
            inv = 255 - a
            self._rgba[idx] = (r * a + self._rgba[idx] * inv) // 255
            self._rgba[idx + 1] = (g * a + self._rgba[idx + 1] * inv) // 255
            self._rgba[idx + 2] = (b * a + self._rgba[idx + 2] * inv) // 255
            self._rgba[idx + 3] = min(255, a + (self._rgba[idx + 3] * inv) // 255)

    def fill_rect(self, x: int, y: int, w: int, h: int, color) -> None:
        r, g, b, a = _coerce_color(color)
        self._solid_rgba = None
        x0 = max(0, int(x))
        y0 = max(0, int(y))
        x1 = min(self.w, int(x + w))
        y1 = min(self.h, int(y + h))
        if x1 <= x0 or y1 <= y0:
            return
        if a == 255:
            row = bytes((r, g, b, 255)) * (x1 - x0)
            stride = self.w * 4
            for py in range(y0, y1):
                start = py * stride + x0 * 4
                self._rgba[start : start + len(row)] = row
        else:
            for py in range(y0, y1):
                for px in range(x0, x1):
                    self._blend_pixel(px, py, r, g, b, a)

    def blit(self, src: "Surface", pos: Tuple[int, int]) -> None:
        if src.w <= 0 or src.h <= 0:
            return
        dx, dy = int(pos[0]), int(pos[1])
        if src._solid_rgba is not None:
            self.fill_rect(dx, dy, src.w, src.h, src._solid_rgba)
            return

        src_bytes = src._ensure_rgba_bytes()
        sx0 = max(0, -dx)
        sy0 = max(0, -dy)
        sx1 = min(src.w, self.w - dx)
        sy1 = min(src.h, self.h - dy)
        if sx1 <= sx0 or sy1 <= sy0:
            return
        for sy in range(sy0, sy1):
            ty = dy + sy
            for sx in range(sx0, sx1):
                si = (sy * src.w + sx) * 4
                a = src_bytes[si + 3]
                if a:
                    self._blend_pixel(dx + sx, ty, src_bytes[si], src_bytes[si + 1], src_bytes[si + 2], a)

    def _ensure_rgba_bytes(self) -> bytes:
        if self._sdl_surface and sdl2 is not None:
            converted = sdl2.SDL_ConvertSurfaceFormat(self._sdl_surface, sdl2.SDL_PIXELFORMAT_ABGR8888, 0)
            if converted:
                try:
                    surf_obj = converted.contents
                    pitch = surf_obj.pitch
                    pixels_ptr = ctypes.cast(surf_obj.pixels, ctypes.POINTER(ctypes.c_uint8))
                    out = bytearray(self.w * self.h * 4)
                    base_addr = ctypes.addressof(pixels_ptr.contents)
                    for row in range(self.h):
                        row_bytes = ctypes.string_at(base_addr + row * pitch, self.w * 4)
                        out[row * self.w * 4 : (row + 1) * self.w * 4] = row_bytes
                    return bytes(out)
                finally:
                    sdl2.SDL_FreeSurface(converted)
        return bytes(self._rgba)


class _RendererScreen:
    """Main display surface backed by SDL_Renderer with texture caching."""

    def __init__(self, window, renderer, w: int, h: int) -> None:
        self.window = window
        self.renderer = renderer
        self.w = w
        self.h = h
        self._tex_cache: "OrderedDict[object, Tuple[object, int, int]]" = OrderedDict()

    def get_width(self) -> int:
        return self.w

    def get_height(self) -> int:
        return self.h

    def fill(self, color) -> None:
        r, g, b, a = _coerce_color(color)
        sdl2.SDL_SetRenderDrawColor(self.renderer, r, g, b, a)
        sdl2.SDL_RenderClear(self.renderer)

    def fill_rect(self, x: int, y: int, w: int, h: int, color) -> None:
        r, g, b, a = _coerce_color(color)
        sdl2.SDL_SetRenderDrawColor(self.renderer, r, g, b, a)
        sdl2.SDL_RenderFillRect(self.renderer, sdl2.SDL_Rect(int(x), int(y), int(w), int(h)))

    def draw_rect_outline(self, x: int, y: int, w: int, h: int, color, width: int = 1) -> None:
        r, g, b, a = _coerce_color(color)
        sdl2.SDL_SetRenderDrawColor(self.renderer, r, g, b, a)
        for i in range(max(1, int(width))):
            sdl2.SDL_RenderDrawRect(
                self.renderer,
                sdl2.SDL_Rect(int(x + i), int(y + i), max(0, int(w - 2 * i)), max(0, int(h - 2 * i))),
            )

    def draw_line(self, p1: Tuple[int, int], p2: Tuple[int, int], color, width: int = 1) -> None:
        r, g, b, a = _coerce_color(color)
        sdl2.SDL_SetRenderDrawColor(self.renderer, r, g, b, a)
        sdl2.SDL_RenderDrawLine(self.renderer, int(p1[0]), int(p1[1]), int(p2[0]), int(p2[1]))

    def blit(self, src: Surface, pos: Tuple[int, int]) -> None:
        if src.w <= 0 or src.h <= 0:
            return
        dx, dy = int(pos[0]), int(pos[1])
        if src._solid_rgba is not None:
            self.fill_rect(dx, dy, src.w, src.h, src._solid_rgba)
            return

        if src._tex_key is not None and src._tex_key in self._tex_cache:
            tex, tw, th = self._tex_cache[src._tex_key]
            self._tex_cache.move_to_end(src._tex_key)
        elif src._sdl_surface:
            tex = sdl2.SDL_CreateTextureFromSurface(self.renderer, src._sdl_surface)
            if not tex:
                return
            tw, th = src.w, src.h
            if src._tex_key is not None:
                self._tex_cache[src._tex_key] = (tex, tw, th)
                while len(self._tex_cache) > 256:
                    _, (old_tex, _, _) = self._tex_cache.popitem(last=False)
                    sdl2.SDL_DestroyTexture(old_tex)
            else:
                sdl2.SDL_RenderCopy(self.renderer, tex, None, sdl2.SDL_Rect(dx, dy, tw, th))
                sdl2.SDL_DestroyTexture(tex)
                return
        else:
            return

        sdl2.SDL_RenderCopy(self.renderer, tex, None, sdl2.SDL_Rect(dx, dy, tw, th))

    def destroy(self) -> None:
        for tex, _, _ in self._tex_cache.values():
            sdl2.SDL_DestroyTexture(tex)
        self._tex_cache.clear()
        if self.renderer:
            sdl2.SDL_DestroyRenderer(self.renderer)
            self.renderer = None
        if self.window:
            sdl2.SDL_DestroyWindow(self.window)
            self.window = None


class _DrawNS:
    @staticmethod
    def rect(surface, color, rect, width: int = 0, border_radius: int = 0) -> None:
        rc = _coerce_rect(rect)
        if rc.w <= 0 or rc.h <= 0:
            return
        rad = min(max(0, int(border_radius)), rc.w // 2, rc.h // 2)
        if isinstance(surface, _RendererScreen):
            if width == 0:
                if rad <= 1:
                    surface.fill_rect(rc.x, rc.y, rc.w, rc.h, color)
                else:
                    surface.fill_rect(rc.x + rad, rc.y, rc.w - 2 * rad, rc.h, color)
                    surface.fill_rect(rc.x, rc.y + rad, rad, rc.h - 2 * rad, color)
                    surface.fill_rect(rc.x + rc.w - rad, rc.y + rad, rad, rc.h - 2 * rad, color)
                    for i in range(rad):
                        dx = rad - int(math.sqrt(max(0.0, rad * rad - (rad - i - 0.5) ** 2)))
                        surface.fill_rect(rc.x + dx, rc.y + i, rad - dx, 1, color)
                        surface.fill_rect(rc.x + rc.w - rad, rc.y + i, rad - dx, 1, color)
                        surface.fill_rect(rc.x + dx, rc.y + rc.h - 1 - i, rad - dx, 1, color)
                        surface.fill_rect(rc.x + rc.w - rad, rc.y + rc.h - 1 - i, rad - dx, 1, color)
            else:
                surface.draw_rect_outline(rc.x, rc.y, rc.w, rc.h, color, width=width)
        else:
            if width == 0:
                surface.fill_rect(rc.x, rc.y, rc.w, rc.h, color)
            else:
                w = max(1, int(width))
                surface.fill_rect(rc.x, rc.y, rc.w, w, color)
                surface.fill_rect(rc.x, rc.y + rc.h - w, rc.w, w, color)
                surface.fill_rect(rc.x, rc.y, w, rc.h, color)
                surface.fill_rect(rc.x + rc.w - w, rc.y, w, rc.h, color)

    @staticmethod
    def line(surface, color, start_pos, end_pos, width: int = 1) -> None:
        if isinstance(surface, _RendererScreen):
            surface.draw_line(start_pos, end_pos, color, width=width)
        else:
            x0, y0 = int(start_pos[0]), int(start_pos[1])
            x1, y1 = int(end_pos[0]), int(end_pos[1])
            if y0 == y1:
                surface.fill_rect(min(x0, x1), y0, abs(x1 - x0) + 1, max(1, width), color)
            elif x0 == x1:
                surface.fill_rect(x0, min(y0, y1), max(1, width), abs(y1 - y0) + 1, color)

    @staticmethod
    def circle(surface, color, center, radius: int) -> None:
        cx, cy = int(center[0]), int(center[1])
        r = max(1, int(radius))
        for dy in range(-r, r + 1):
            half = int(math.sqrt(max(0, r * r - dy * dy)))
            surface.fill_rect(cx - half, cy + dy, 2 * half + 1, 1, color)


draw = _DrawNS()


class _SDLFont:
    def __init__(self, path: Optional[str], size: int) -> None:
        self.size_px = max(8, int(size))
        self._ttf = None
        try:
            _, ttf_mod = _ensure_sdl2()
        except Exception:
            ttf_mod = None
        if ttf_mod is not None:
            if ttf_mod.TTF_WasInit() == 0:
                ttf_mod.TTF_Init()
            if path and Path(path).is_file():
                self._ttf = ttf_mod.TTF_OpenFont(path.encode("utf-8"), self.size_px)
            if self._ttf is None:
                for candidate in _fallback_font_paths():
                    if candidate.is_file():
                        self._ttf = ttf_mod.TTF_OpenFont(str(candidate).encode("utf-8"), self.size_px)
                        if self._ttf:
                            break

    def size(self, text: str) -> Tuple[int, int]:
        if not text:
            return (0, self.size_px)
        if self._ttf and ttf is not None:
            w, h = ctypes.c_int(0), ctypes.c_int(0)
            if ttf.TTF_SizeUTF8(self._ttf, text.encode("utf-8"), ctypes.byref(w), ctypes.byref(h)) == 0:
                return (int(w.value), int(h.value))
        return (len(text) * max(6, self.size_px // 2), self.size_px + 2)

    def get_height(self) -> int:
        if self._ttf and ttf is not None:
            return max(8, int(ttf.TTF_FontHeight(self._ttf)))
        return self.size_px + 2

    def render(self, text: str, antialias: bool, color) -> Surface:
        rgba = _coerce_color(color)
        if not text:
            return Surface((0, self.get_height()), SRCALPHA)
        if self._ttf and ttf is not None and sdl2 is not None:
            sdl_col = sdl2.SDL_Color(rgba[0], rgba[1], rgba[2], rgba[3])
            sdl_surf = ttf.TTF_RenderUTF8_Blended(self._ttf, text.encode("utf-8"), sdl_col)
            if sdl_surf:
                surf_obj = sdl_surf.contents
                out = Surface((int(surf_obj.w), int(surf_obj.h)), SRCALPHA)
                out._sdl_surface = sdl_surf
                out._tex_key = (id(self), text, rgba)
                return out
        w, h = self.size(text)
        out = Surface((w, h), SRCALPHA)
        out.fill((rgba[0], rgba[1], rgba[2], 180))
        return out


def _fallback_font_paths() -> List[Path]:
    return [
        _APP_ROOT / "assets" / "fonts" / "sans-regular.ttf",
        _APP_ROOT / "assets" / "fonts" / "sans-bold.ttf",
        Path("/opt/muos/share/font/default.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
    ]


class _FontNS:
    @staticmethod
    def init() -> None:
        _, ttf_mod = _ensure_sdl2()
        if ttf_mod is not None and ttf_mod.TTF_WasInit() == 0:
            ttf_mod.TTF_Init()

    @staticmethod
    def Font(path: str, size: int) -> _SDLFont:
        return _SDLFont(path, size)

    @staticmethod
    def SysFont(name: str, size: int, bold: bool = False) -> _SDLFont:
        for cand in _fallback_font_paths():
            if cand.is_file():
                return _SDLFont(str(cand), size)
        return _SDLFont(None, size)


font = _FontNS()


class _State:
    screen: Optional[_RendererScreen] = None
    controllers: Dict[int, object] = {}
    joysticks: Dict[int, object] = {}
    axis_dirs: Dict[Tuple[int, int], int] = {}


_state = _State()


class _DisplayNS:
    @staticmethod
    def init() -> None:
        init()

    @staticmethod
    def Info():
        sw = os.environ.get("SCREEN_WIDTH")
        sh = os.environ.get("SCREEN_HEIGHT")
        if sw and sh and sw.isdigit() and sh.isdigit():
            return SimpleNamespace(current_w=int(sw), current_h=int(sh))
        s2, _ = _ensure_sdl2()
        dm = s2.SDL_DisplayMode()
        if s2.SDL_GetCurrentDisplayMode(0, ctypes.byref(dm)) == 0 and dm.w >= 320 and dm.h >= 240:
            return SimpleNamespace(current_w=int(dm.w), current_h=int(dm.h))
        return SimpleNamespace(current_w=640, current_h=480)

    @staticmethod
    def set_mode(size: Tuple[int, int], flags: int = 0) -> _RendererScreen:
        s2, _ = _ensure_sdl2()
        w, h = int(size[0]), int(size[1])
        s2.SDL_SetHint(s2.SDL_HINT_RENDER_SCALE_QUALITY, b"1")
        win_flags = s2.SDL_WINDOW_SHOWN
        if flags & FULLSCREEN:
            win_flags |= s2.SDL_WINDOW_FULLSCREEN_DESKTOP
        window = s2.SDL_CreateWindow(
            b"Chronicle",
            s2.SDL_WINDOWPOS_UNDEFINED,
            s2.SDL_WINDOWPOS_UNDEFINED,
            w,
            h,
            win_flags,
        )
        if not window:
            raise RuntimeError(f"SDL_CreateWindow failed: {s2.SDL_GetError()}")
        renderer = s2.SDL_CreateRenderer(window, -1, s2.SDL_RENDERER_ACCELERATED)
        if not renderer:
            renderer = s2.SDL_CreateRenderer(window, -1, s2.SDL_RENDERER_SOFTWARE)
        if not renderer:
            raise RuntimeError(f"SDL_CreateRenderer failed: {s2.SDL_GetError()}")
        s2.SDL_RenderSetLogicalSize(renderer, w, h)
        s2.SDL_SetRenderDrawBlendMode(renderer, s2.SDL_BLENDMODE_BLEND)
        s2.SDL_ShowCursor(s2.SDL_DISABLE)
        _state.screen = _RendererScreen(window, renderer, w, h)
        return _state.screen

    @staticmethod
    def set_caption(title: str) -> None:
        if _state.screen and _state.screen.window and sdl2 is not None:
            sdl2.SDL_SetWindowTitle(_state.screen.window, title.encode("utf-8"))

    @staticmethod
    def flip() -> None:
        if _state.screen and _state.screen.renderer and sdl2 is not None:
            sdl2.SDL_RenderPresent(_state.screen.renderer)


display = _DisplayNS()


class _JoystickObj:
    def __init__(self, idx: int) -> None:
        self.idx = idx

    def init(self) -> None:
        s2, _ = _ensure_sdl2()
        if s2.SDL_IsGameController(self.idx):
            ctrl = s2.SDL_GameControllerOpen(self.idx)
            if ctrl:
                joy = s2.SDL_GameControllerGetJoystick(ctrl)
                _state.controllers[s2.SDL_JoystickInstanceID(joy)] = ctrl
                return
        joy = s2.SDL_JoystickOpen(self.idx)
        if joy:
            _state.joysticks[s2.SDL_JoystickInstanceID(joy)] = joy


class _JoystickNS:
    @staticmethod
    def init() -> None:
        s2, _ = _ensure_sdl2()
        s2.SDL_GameControllerEventState(s2.SDL_ENABLE)

    @staticmethod
    def get_count() -> int:
        s2, _ = _ensure_sdl2()
        return int(s2.SDL_NumJoysticks())

    @staticmethod
    def Joystick(idx: int) -> _JoystickObj:
        return _JoystickObj(idx)


joystick = _JoystickNS()


class _Clock:
    def __init__(self) -> None:
        self._last = _py_time.monotonic()

    def tick(self, fps: int) -> None:
        target = 1.0 / max(1, int(fps))
        elapsed = _py_time.monotonic() - self._last
        if elapsed < target:
            _py_time.sleep(target - elapsed)
        self._last = _py_time.monotonic()


class _TimeNS:
    @staticmethod
    def Clock() -> _Clock:
        return _Clock()


time = _TimeNS()


class _EventNS:
    @staticmethod
    def get() -> List[SimpleNamespace]:
        s2, _ = _ensure_sdl2()
        events: List[SimpleNamespace] = []
        ev = s2.SDL_Event()
        while s2.SDL_PollEvent(ctypes.byref(ev)) != 0:
            t = ev.type
            if t == s2.SDL_QUIT:
                events.append(SimpleNamespace(type=QUIT))
            elif t == s2.SDL_KEYDOWN:
                sym = ev.key.keysym.sym
                mod = ev.key.keysym.mod
                uni = ""
                if s2.SDLK_a <= sym <= s2.SDLK_z:
                    ch = chr(sym)
                    uni = ch.upper() if (mod & (s2.KMOD_SHIFT | s2.KMOD_CAPS)) else ch
                elif s2.SDLK_0 <= sym <= s2.SDLK_9:
                    uni = chr(sym)
                elif sym in _KEY_UNICODE:
                    uni = _KEY_UNICODE[sym]
                events.append(SimpleNamespace(type=KEYDOWN, key=sym, unicode=uni))
            elif t == s2.SDL_CONTROLLERBUTTONDOWN:
                btn = ev.cbutton.button
                if btn in _DPAD_BUTTONS:
                    events.append(SimpleNamespace(type=JOYHATMOTION, value=_DPAD_BUTTONS[btn]))
                elif btn in _CONTROLLER_BTN_MAP:
                    events.append(SimpleNamespace(type=JOYBUTTONDOWN, button=_CONTROLLER_BTN_MAP[btn]))
            elif t == s2.SDL_CONTROLLERAXISMOTION:
                inst = ev.caxis.which
                axis = ev.caxis.axis
                val = ev.caxis.value
                key = (inst, axis)
                prev = _state.axis_dirs.get(key, 0)
                cur = 1 if val > 16000 else (-1 if val < -16000 else 0)
                if cur != prev:
                    _state.axis_dirs[key] = cur
                    if axis == s2.SDL_CONTROLLER_AXIS_LEFTX and cur != 0:
                        events.append(SimpleNamespace(type=JOYHATMOTION, value=(cur, 0)))
                    elif axis == s2.SDL_CONTROLLER_AXIS_LEFTY and cur != 0:
                        events.append(SimpleNamespace(type=JOYHATMOTION, value=(0, -cur)))
            elif t == s2.SDL_JOYBUTTONDOWN:
                if ev.jbutton.which not in _state.controllers:
                    events.append(SimpleNamespace(type=JOYBUTTONDOWN, button=int(ev.jbutton.button)))
            elif t == s2.SDL_JOYHATMOTION:
                if ev.jhat.which not in _state.controllers:
                    v = ev.jhat.value
                    hx = 1 if (v & s2.SDL_HAT_RIGHT) else (-1 if (v & s2.SDL_HAT_LEFT) else 0)
                    hy = 1 if (v & s2.SDL_HAT_UP) else (-1 if (v & s2.SDL_HAT_DOWN) else 0)
                    events.append(SimpleNamespace(type=JOYHATMOTION, value=(hx, hy)))
        return events


event = _EventNS()


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter_scanlines(raw: bytes, width: int, height: int, bpp: int, stride: int) -> bytearray:
    out = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        if pos >= len(raw):
            break
        ftype = raw[pos]
        pos += 1
        row = bytearray(raw[pos : pos + stride])
        pos += stride
        if len(row) < stride:
            row.extend(b"\x00" * (stride - len(row)))
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                above = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth_predictor(left, above, up_left)) & 0xFF
        out[y * stride : (y + 1) * stride] = row
        prev = row
    return out


def _decode_png_rgba(data: bytes) -> Tuple[int, int, bytes]:
    """Decode standard PNG bytes into (width, height, rgba_bytes) using Python stdlib only."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Not a PNG stream")
    pos = 8
    width = height = 0
    bit_depth = color_type = interlace = 0
    plte = b""
    trns = b""
    idat_parts: List[bytes] = []

    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_start = pos + 8
        chunk_end = chunk_start + length
        if chunk_end > len(data):
            break
        payload = data[chunk_start:chunk_end]
        pos = chunk_end + 4
        if ctype == b"IHDR" and len(payload) >= 13:
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", payload[:13])
        elif ctype == b"PLTE":
            plte = payload
        elif ctype == b"tRNS":
            trns = payload
        elif ctype == b"IDAT":
            idat_parts.append(payload)
        elif ctype == b"IEND":
            break

    if width <= 0 or height <= 0 or not idat_parts:
        raise ValueError("Invalid PNG image dimensions or IDAT")
    if interlace != 0:
        raise ValueError("Interlaced PNG requires SDL2_image or Pillow")

    raw = zlib.decompress(b"".join(idat_parts))
    channels_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    channels = channels_map.get(color_type)
    if channels is None:
        raise ValueError(f"Unsupported PNG color type: {color_type}")

    bits_per_pixel = channels * bit_depth
    stride = (width * bits_per_pixel + 7) // 8
    bpp = max(1, (bits_per_pixel + 7) // 8)
    pixels = _unfilter_scanlines(raw, width, height, bpp, stride)

    rgba = bytearray(width * height * 4)

    def _unpack_samples(row_bytes: memoryview) -> List[int]:
        if bit_depth == 8:
            return list(row_bytes)
        if bit_depth == 16:
            return [row_bytes[i] for i in range(0, len(row_bytes) - 1, 2)]
        vals: List[int] = []
        mask = (1 << bit_depth) - 1
        per_byte = 8 // bit_depth
        for b in row_bytes:
            for s in range(per_byte - 1, -1, -1):
                vals.append((b >> (s * bit_depth)) & mask)
        return vals[: width * channels]

    max_sample = (1 << bit_depth) - 1 if bit_depth < 8 else 255

    for y in range(height):
        row_view = memoryview(pixels)[y * stride : (y + 1) * stride]
        samples = _unpack_samples(row_view)
        out_base = y * width * 4
        if color_type == 6 and bit_depth in (8, 16):
            if bit_depth == 8:
                rgba[out_base : out_base + width * 4] = row_view[: width * 4]
            else:
                for x in range(width):
                    rgba[out_base + x * 4 : out_base + x * 4 + 4] = bytes(samples[x * 4 : x * 4 + 4])
        elif color_type == 2:
            tr = trns[1] if len(trns) >= 6 else -1
            tg = trns[3] if len(trns) >= 6 else -1
            tb = trns[5] if len(trns) >= 6 else -1
            for x in range(width):
                r, g, b = samples[x * 3], samples[x * 3 + 1], samples[x * 3 + 2]
                a = 0 if (tr >= 0 and r == tr and g == tg and b == tb) else 255
                oi = out_base + x * 4
                rgba[oi] = r
                rgba[oi + 1] = g
                rgba[oi + 2] = b
                rgba[oi + 3] = a
        elif color_type == 0:
            tr_g = trns[1] if len(trns) >= 2 else -1
            for x in range(width):
                v = samples[x]
                g = (v * 255) // max_sample if max_sample != 255 else v
                a = 0 if (tr_g >= 0 and v == tr_g) else 255
                oi = out_base + x * 4
                rgba[oi] = rgba[oi + 1] = rgba[oi + 2] = g
                rgba[oi + 3] = a
        elif color_type == 4:
            for x in range(width):
                g, a = samples[x * 2], samples[x * 2 + 1]
                oi = out_base + x * 4
                rgba[oi] = rgba[oi + 1] = rgba[oi + 2] = g
                rgba[oi + 3] = a
        elif color_type == 3:
            for x in range(width):
                idx = samples[x]
                pi = idx * 3
                r, g, b = (plte[pi], plte[pi + 1], plte[pi + 2]) if pi + 2 < len(plte) else (0, 0, 0)
                a = trns[idx] if idx < len(trns) else 255
                oi = out_base + x * 4
                rgba[oi] = r
                rgba[oi + 1] = g
                rgba[oi + 2] = b
                rgba[oi + 3] = a

    return width, height, bytes(rgba)


def _scale_rgba_bytes(src_rgba: bytes, sw: int, sh: int, tw: int, th: int) -> bytes:
    """Fast pure-Python RGBA nearest/bilinear-friendly box scale fallback."""
    if sw <= 0 or sh <= 0 or tw <= 0 or th <= 0:
        return b""
    out = bytearray(tw * th * 4)
    for dy in range(th):
        sy = min(sh - 1, (dy * sh) // th)
        src_row = sy * sw * 4
        dst_row = dy * tw * 4
        for dx in range(tw):
            sx = min(sw - 1, (dx * sw) // tw)
            si = src_row + sx * 4
            di = dst_row + dx * 4
            out[di : di + 4] = src_rgba[si : si + 4]
    return bytes(out)


def _surface_from_rgba(w: int, h: int, rgba: bytes, tex_key=None) -> Surface:
    surf = Surface((w, h), SRCALPHA)
    surf._rgba = bytearray(rgba)
    surf._tex_key = tex_key
    try:
        s2, _ = _ensure_sdl2()
        sdl_surf = s2.SDL_CreateRGBSurfaceWithFormat(0, w, h, 32, s2.SDL_PIXELFORMAT_ABGR8888)
        if sdl_surf:
            s2.SDL_LockSurface(sdl_surf)
            try:
                so = sdl_surf.contents
                pitch = so.pitch
                row_bytes = w * 4
                base_addr = ctypes.cast(so.pixels, ctypes.c_void_p).value
                if base_addr:
                    for y in range(h):
                        ctypes.memmove(base_addr + y * pitch, rgba[y * row_bytes : (y + 1) * row_bytes], row_bytes)
            finally:
                s2.SDL_UnlockSurface(sdl_surf)
            surf._sdl_surface = sdl_surf
    except Exception:
        pass
    return surf


def _surface_from_sdl_ptr(sdl_ptr, tex_key=None) -> Optional[Surface]:
    if not sdl_ptr or sdl2 is None:
        return None
    converted = sdl2.SDL_ConvertSurfaceFormat(sdl_ptr, sdl2.SDL_PIXELFORMAT_ABGR8888, 0)
    sdl2.SDL_FreeSurface(sdl_ptr)
    if not converted:
        return None
    obj = converted.contents
    out = Surface((int(obj.w), int(obj.h)), SRCALPHA)
    out._sdl_surface = converted
    out._tex_key = tex_key
    return out


class _ImageNS:
    @staticmethod
    def save(surface: Surface, path: str) -> None:
        out = Path(path)
        rgba = surface._ensure_rgba_bytes()
        _write_png_rgba(out, surface.w, surface.h, rgba)

    @staticmethod
    def load(source, namehint: str = "") -> Surface:
        tex_key = None
        if isinstance(source, (str, os.PathLike)):
            p = Path(source)
            tex_key = ("img_file", str(p))
            raw = p.read_bytes()
        elif hasattr(source, "read"):
            raw = source.read()
        elif isinstance(source, (bytes, bytearray)):
            raw = bytes(source)
        else:
            raise ValueError("Unsupported image source")

        # 1. Try native SDL2_image (supports PNG, JPG, WEBP, BMP at C speed on muOS)
        try:
            s2, _ = _ensure_sdl2()
            import sdl2.sdlimage as sdlimg  # type: ignore
            if sdlimg.IMG_Init(sdlimg.IMG_INIT_PNG | sdlimg.IMG_INIT_JPG | sdlimg.IMG_INIT_WEBP) >= 0:
                buf = ctypes.create_string_buffer(raw, len(raw))
                rw = s2.SDL_RWFromConstMem(ctypes.cast(buf, ctypes.c_void_p), len(raw))
                if rw:
                    sdl_ptr = sdlimg.IMG_Load_RW(rw, 1)
                    if sdl_ptr:
                        wrapped = _surface_from_sdl_ptr(sdl_ptr, tex_key=tex_key)
                        if wrapped is not None:
                            return wrapped
        except Exception:
            pass

        # 2. Pure-Python PNG decoder fallback (works cleanly without SDL2_image or Pillow)
        w, h, rgba = _decode_png_rgba(raw)
        return _surface_from_rgba(w, h, rgba, tex_key=tex_key)


image = _ImageNS()


class _TransformNS:
    @staticmethod
    def scale(surface: Surface, size: Tuple[int, int]) -> Surface:
        tw = max(1, int(size[0]))
        th = max(1, int(size[1]))
        if surface.w == tw and surface.h == th:
            return surface

        tex_key = (surface._tex_key, tw, th) if surface._tex_key is not None else None
        if surface._sdl_surface and sdl2 is not None:
            try:
                dst = sdl2.SDL_CreateRGBSurfaceWithFormat(0, tw, th, 32, sdl2.SDL_PIXELFORMAT_ABGR8888)
                if dst:
                    old_mode = sdl2.SDL_BlendMode(0)
                    sdl2.SDL_GetSurfaceBlendMode(surface._sdl_surface, ctypes.byref(old_mode))
                    sdl2.SDL_SetSurfaceBlendMode(surface._sdl_surface, sdl2.SDL_BLENDMODE_NONE)
                    try:
                        rc = sdl2.SDL_UpperBlitScaled(surface._sdl_surface, None, dst, None)
                    finally:
                        sdl2.SDL_SetSurfaceBlendMode(surface._sdl_surface, old_mode.value)
                    if rc == 0:
                        out = Surface((tw, th), SRCALPHA)
                        out._sdl_surface = dst
                        out._tex_key = tex_key
                        return out
                    sdl2.SDL_FreeSurface(dst)
            except Exception:
                pass

        src_rgba = surface._ensure_rgba_bytes()
        scaled_rgba = _scale_rgba_bytes(src_rgba, surface.w, surface.h, tw, th)
        return _surface_from_rgba(tw, th, scaled_rgba, tex_key=tex_key)

    @staticmethod
    def smoothscale(surface: Surface, size: Tuple[int, int]) -> Surface:
        return _TransformNS.scale(surface, size)


transform = _TransformNS()


def init() -> None:
    s2, ttf_mod = _ensure_sdl2()
    if s2.SDL_Init(s2.SDL_INIT_VIDEO | s2.SDL_INIT_GAMECONTROLLER | s2.SDL_INIT_JOYSTICK) != 0:
        raise RuntimeError(f"SDL_Init failed: {s2.SDL_GetError()}")
    if ttf_mod is not None and ttf_mod.TTF_WasInit() == 0:
        ttf_mod.TTF_Init()


def quit() -> None:  # noqa: A001
    if _state.screen is not None:
        _state.screen.destroy()
        _state.screen = None
    if sdl2 is not None:
        for ctrl in list(_state.controllers.values()):
            try:
                sdl2.SDL_GameControllerClose(ctrl)
            except Exception:
                pass
        _state.controllers.clear()
        for joy in list(_state.joysticks.values()):
            try:
                sdl2.SDL_JoystickClose(joy)
            except Exception:
                pass
        _state.joysticks.clear()
    if ttf is not None and ttf.TTF_WasInit():
        try:
            ttf.TTF_Quit()
        except Exception:
            pass
    if sdl2 is not None:
        sdl2.SDL_Quit()
