"""Box art / cover image finder for RetroArch games and PortMaster ports.

muOS stores artwork in:
  <SD_ROOT>/MUOS/info/catalogue/<SystemName>/box/<GameName>.png   (primary)
  <SD_ROOT>/MUOS/info/catalogue/<SystemName>/preview/<GameName>.png
  <SD_ROOT>/MUOS/info/catalogue/PORTS/<slug>/cover.png            (PortMaster)
  <SD_ROOT>/MUOS/info/catalogue/PORTS/<slug>/screenshot.png       (PortMaster fallback)

Additionally PortMaster games carry their own cover/screenshot inside their port dir:
  <ports_base>/<slug>/cover.png
  <ports_base>/<slug>/screenshot.png

The finder resolves a Path or None synchronously; callers cache the result.
Images are returned as raw bytes so the UI layer can decode them without
importing PIL (uses pygame.image.load from a BytesIO if available, otherwise
falls back to a stub surface).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import ChroniclePaths
from .scanner import SYSTEM_DISPLAY_NAMES

# Catalogue sub-dirs to search within a system folder, in priority order
_BOX_SUBDIRS = ("box", "box_art", "boxart", "cover", "covers", "preview", "previews", "")

# muOS system folder name aliases (internal code -> possible catalogue folder names)
_SYSTEM_CATALOGUE_NAMES: Dict[str, List[str]] = {
    "GBA":       ["Game Boy Advance", "GBA", "gba"],
    "GBC":       ["Game Boy Color", "GBC", "gbc"],
    "GB":        ["Game Boy", "GB", "gb"],
    "SNES":      ["Super Nintendo Entertainment System", "SNES", "snes", "Super Famicom"],
    "NES":       ["Nintendo Entertainment System", "NES", "nes", "Famicom"],
    "N64":       ["Nintendo 64", "N64", "n64"],
    "NDS":       ["Nintendo DS", "NDS", "nds"],
    "PS1":       ["PlayStation", "PS1", "psx", "ps1"],
    "PS2":       ["PlayStation 2", "PS2", "ps2"],
    "PSP":       ["PlayStation Portable", "PSP", "psp"],
    "MD":        ["Sega Mega Drive - Genesis", "Genesis", "Mega Drive", "MD", "md"],
    "SEGACD":    ["Sega CD", "SEGACD", "segacd"],
    "DC":        ["Dreamcast", "DC", "dc"],
    "ARCADE":    ["MAME", "FBNeo", "Arcade", "arcade"],
    "PCE":       ["PC Engine - TurboGrafx-16", "PC Engine", "PCE", "TurboGrafx-16"],
    "NGP":       ["Neo Geo Pocket", "NGP"],
    "WS":        ["WonderSwan", "WS"],
    "VB":        ["Virtual Boy", "VB"],
    "A2600":     ["Atari 2600", "A2600"],
    "A7800":     ["Atari 7800", "A7800"],
    "A800":      ["Atari 800", "A800"],
    "LYNX":      ["Atari Lynx", "Lynx"],
    "MSX":       ["MSX"],
    "PORTMASTER": ["Ports", "PORTS", "PortMaster"],
}

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp")


def _slugify_for_lookup(name: str) -> str:
    """Remove region tags, strip punctuation, lowercase — for fuzzy filename matching."""
    name = re.sub(r"\s*[\(\[].*?[\)\]]", "", name)  # strip (USA), [!], etc.
    name = re.sub(r"[^a-z0-9 ]+", " ", name.lower())
    return " ".join(name.split())


def _find_image_in_dir(directory: Path, game_name: str) -> Optional[Path]:
    """Search a directory for an image matching game_name (exact then fuzzy)."""
    if not directory.is_dir():
        return None

    slug = _slugify_for_lookup(game_name)
    best: Optional[Path] = None

    try:
        entries = list(directory.iterdir())
    except OSError:
        return None

    for ext in _IMAGE_EXTS:
        # Exact name match
        candidate = directory / f"{game_name}{ext}"
        if candidate.is_file():
            return candidate

    # Case-insensitive and fuzzy slug match
    for entry in entries:
        if entry.suffix.lower() not in _IMAGE_EXTS:
            continue
        entry_slug = _slugify_for_lookup(entry.stem)
        if entry_slug == slug:
            return entry
        # Partial: catalogue name starts with our slug (handles subtitle variants)
        if entry_slug.startswith(slug) or slug.startswith(entry_slug):
            if best is None:
                best = entry

    return best


class BoxArtFinder:
    """Finds and caches box art / cover images for RetroArch and PortMaster games.

    Usage::

        finder = BoxArtFinder(paths)
        art_path = finder.find(game_name, system, port_dir=save_item.path)
        # art_path is a Path or None
    """

    def __init__(self, paths: ChroniclePaths) -> None:
        self.paths = paths
        self._cache: Dict[str, Optional[Path]] = {}  # game_id -> path or None

    def _catalogue_roots(self) -> List[Path]:
        """Return all muOS catalogue roots across SD1 and SD2."""
        # Prefer the pre-built list from detect_paths if available
        if self.paths.catalogue_dirs:
            return list(self.paths.catalogue_dirs)
        roots = [self.paths.sd1_root]
        if self.paths.sd2_root:
            roots.append(self.paths.sd2_root)
        return [r / "MUOS" / "info" / "catalogue" for r in roots]

    def find_retroarch(self, game_name: str, system: str) -> Optional[Path]:
        """Look up box art in muOS/info/catalogue/<SystemFolder>/<subdir>/<GameName>.png"""
        sys_folders = _SYSTEM_CATALOGUE_NAMES.get(system.upper(), [system])

        for cat_root in self._catalogue_roots():
            if not cat_root.is_dir():
                continue
            for sys_folder in sys_folders:
                sys_dir = cat_root / sys_folder
                if not sys_dir.is_dir():
                    continue
                for subdir in _BOX_SUBDIRS:
                    search_dir = sys_dir / subdir if subdir else sys_dir
                    hit = _find_image_in_dir(search_dir, game_name)
                    if hit:
                        return hit
        return None

    def find_portmaster(self, game_name: str, port_dir: Optional[Path] = None) -> Optional[Path]:
        """Look up cover for a PortMaster game.

        Priority:
        1. <port_dir>/cover.png
        2. <port_dir>/screenshot.png  (auto-convert aspect implied by caller)
        3. muOS catalogue PORTS/<slug>/cover.png
        4. muOS catalogue PORTS/<slug>/screenshot.png
        """
        slug_compact = re.sub(r"[^a-z0-9]+", "", game_name.lower())
        slug_folder = re.sub(r"[^a-z0-9]+", "-", game_name.lower()).strip("-")

        # 1 & 2: port_dir embedded cover / screenshot
        if port_dir and port_dir.is_dir():
            for img_name in ("cover.png", "Cover.png", "screenshot.png", "Screenshot.png",
                             "logo.png", "Logo.png"):
                candidate = port_dir / img_name
                if candidate.is_file():
                    return candidate

        # 3 & 4: muOS catalogue for PORTS
        for cat_root in self._catalogue_roots():
            ports_cat = cat_root / "Ports"
            for try_name in (game_name, slug_folder, slug_compact):
                port_cat_dir = ports_cat / try_name
                for img_name in ("cover.png", "screenshot.png"):
                    candidate = port_cat_dir / img_name
                    if candidate.is_file():
                        return candidate
            # Fuzzy match against existing subdirs
            if ports_cat.is_dir():
                try:
                    for child in ports_cat.iterdir():
                        if not child.is_dir():
                            continue
                        child_slug = re.sub(r"[^a-z0-9]+", "", child.name.lower())
                        if child_slug == slug_compact:
                            for img_name in ("cover.png", "screenshot.png", "logo.png"):
                                candidate = child / img_name
                                if candidate.is_file():
                                    return candidate
                except OSError:
                    pass
        return None

    def find(
        self,
        game_id: str,
        game_name: str,
        system: str,
        is_portmaster: bool = False,
        port_dir: Optional[Path] = None,
    ) -> Optional[Path]:
        """Return a cached image path (or None) for the given game."""
        if game_id in self._cache:
            return self._cache[game_id]

        result: Optional[Path] = None
        if is_portmaster or system == "PORTMASTER":
            result = self.find_portmaster(game_name, port_dir)
        else:
            result = self.find_retroarch(game_name, system)

        self._cache[game_id] = result
        return result

    def invalidate(self, game_id: Optional[str] = None) -> None:
        """Clear one or all cache entries (call after SD card change)."""
        if game_id is None:
            self._cache.clear()
        else:
            self._cache.pop(game_id, None)


def load_image_surface(pygame, image_path: Path, target_w: int, target_h: int):
    """Load an image file and scale it to target dimensions.

    Returns a pygame/SDL surface, or None on failure.
    Handles both pygame and the bundled PySDL2 backend transparently.
    """
    try:
        import io
        raw = image_path.read_bytes()
        buf = io.BytesIO(raw)
        # pygame.image.load accepts file-like objects
        surf = pygame.image.load(buf)
        if surf is None:
            return None
        # Scale to target size, preserving aspect ratio with letterbox
        src_w, src_h = surf.get_width(), surf.get_height()
        if src_w <= 0 or src_h <= 0:
            return None
        scale = min(target_w / src_w, target_h / src_h)
        new_w = max(1, int(src_w * scale))
        new_h = max(1, int(src_h * scale))
        try:
            scaled = pygame.transform.scale(surf, (new_w, new_h))
        except Exception:
            scaled = surf
        return scaled
    except Exception:
        return None
