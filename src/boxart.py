"""Box art / cover image finder & PortMaster catalogue converter for muOS.

muOS stores artwork under ``MUOS/info/catalogue/<SystemName>/``:
  - ``box/<GameName>.png``      (list view / box art)
  - ``preview/<GameName>.png``  (screenshot / detail preview)

For PortMaster games, individual ports natively ship ``cover.png`` and/or
``screenshot.png`` inside ``<ports_base>/<slug>/``.  Chronicle:
  1. Displays box art directly from ``MUOS/info/catalogue/<System>/`` for
     emulated games, and checks ``cover.png`` -> ``MUOS/info/catalogue/...``
     -> ``screenshot.png`` for PortMaster games.
  2. Converts PortMaster ``cover.png`` (falling back to ``screenshot.png``)
     to ``320x240`` (or any configured target size) PNG files in
     ``MUOS/info/catalogue/External - Ports/box/<LaunchScriptName>.png``.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .config import ChroniclePaths
from .scanner import infer_system_from_core

_BOX_SUBDIRS = ("box", "box_art", "boxart", "cover", "covers", "preview", "previews", "")

# muOS MUOS/info/catalogue/<System> folder names (authentic muOS names + common aliases)
_SYSTEM_CATALOGUE_NAMES: Dict[str, List[str]] = {
    "GBA":        ["Nintendo Game Boy Advance", "Nintendo GBA", "Game Boy Advance", "GBA", "gba"],
    "GBC":        ["Nintendo Game Boy Color", "Nintendo GBC", "Game Boy Color", "GBC", "gbc"],
    "GB":         ["Nintendo Game Boy", "Nintendo GB", "Game Boy", "GB", "gb"],
    "SNES":       ["Nintendo SNES - SFC", "Super Nintendo", "Super Nintendo Entertainment System", "Nintendo Super Nintendo", "Super Famicom", "SNES", "snes"],
    "NES":        ["Nintendo NES - Famicom", "Nintendo Entertainment System", "Nintendo NES", "Famicom", "NES", "nes"],
    "N64":        ["Nintendo N64", "Nintendo 64", "N64", "n64"],
    "NDS":        ["Nintendo DS", "Nintendo NDS", "NDS", "nds"],
    "3DS":        ["Nintendo 3DS", "3DS"],
    "GC":         ["Nintendo GameCube", "GameCube", "GC"],
    "PS1":        ["Sony PlayStation", "PlayStation", "PS1", "PSX", "psx", "ps1"],
    "PS2":        ["Sony PlayStation 2", "PlayStation 2", "PS2", "ps2"],
    "PSP":        ["Sony PlayStation Portable", "PlayStation Portable", "PSP", "psp"],
    "MD":         ["Sega Mega Drive - Genesis", "Sega Genesis", "Sega Mega Drive", "Genesis", "Mega Drive", "MD", "md"],
    "SMS":        ["Sega Master System", "Master System", "SMS"],
    "GG":         ["Sega Game Gear", "Game Gear", "GG"],
    "SEGACD":     ["Sega Mega-CD - Sega CD", "Sega CD", "SEGACD", "segacd"],
    "32X":        ["Sega 32X", "32X"],
    "SATURN":     ["Sega Saturn", "Saturn"],
    "DC":         ["Sega Dreamcast", "Dreamcast", "DC", "dc"],
    "ARCADE":     ["Arcade", "FBNeo - Arcade Games", "MAME", "FBNeo", "arcade"],
    "NEOGEO":     ["SNK Neo Geo", "Neo Geo", "NEOGEO"],
    "NEOCD":      ["SNK Neo Geo CD", "Neo Geo CD"],
    "PCE":        ["NEC PC Engine", "NEC PC Engine - TurboGrafx-16", "PC Engine - TurboGrafx-16", "PC Engine", "TurboGrafx-16", "PCE"],
    "PCFX":       ["NEC PC-FX", "PC-FX", "PCFX"],
    "NGP":        ["SNK Neo Geo Pocket - Color", "Neo Geo Pocket", "NGP"],
    "WS":         ["Bandai WonderSwan - Color", "WonderSwan", "WS"],
    "VB":         ["Nintendo Virtual Boy", "Virtual Boy", "VB"],
    "A2600":      ["Atari 2600", "A2600"],
    "A5200":      ["Atari 5200", "A5200"],
    "A7800":      ["Atari 7800", "A7800"],
    "A800":       ["Atari 800", "A800"],
    "LYNX":       ["Atari Lynx", "Lynx"],
    "MSX":        ["MSX", "Microsoft - MSX"],
    "C64":        ["Commodore C64", "Commodore 64", "C64"],
    "AMIGA":      ["Commodore Amiga", "Amiga"],
    "SCUMMVM":    ["ScummVM"],
    "DOS":        ["DOS", "DOSBox"],
    "PICO8":      ["PICO-8", "PICO8"],
    "TIC80":      ["TIC-80", "TIC80"],
    "EASYRPG":    ["RPG Maker 2000 - 2003", "EasyRPG"],
    "COLECO":     ["ColecoVision"],
    "INTV":       ["Mattel Intellivision", "Intellivision"],
    "PORTMASTER": ["External - Ports", "Ports", "PORTS", "PortMaster"],
}

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
_PORT_COVER_NAMES = (
    "cover.png", "cover.jpg", "cover.jpeg", "cover.webp", "cover.bmp",
    "Cover.png", "Cover.jpg", "COVER.PNG",
)
_PORT_SCREENSHOT_NAMES = (
    "screenshot.png", "screenshot.jpg", "screenshot.jpeg", "screenshot.webp", "screenshot.bmp",
    "Screenshot.png", "Screenshot.jpg", "SCREENSHOT.PNG",
    "screenshoot.png", "screenshoot.jpg", "Screenshoot.png",
)
_PORT_EXTRA_NAMES = ("logo.png", "game.png", "icon.png", "Logo.png")


def _slugify_for_lookup(name: str) -> str:
    """Remove region tags, strip punctuation, lowercase — for fuzzy filename matching."""
    cleaned = re.sub(r"\s*[\(\[].*?[\)\]]", "", name)
    cleaned = re.sub(r"[^a-z0-9 ]+", " ", cleaned.lower())
    return " ".join(cleaned.split())


def _compact_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _find_image_in_dir(directory: Path, stems: Iterable[str]) -> Optional[Path]:
    """Search a directory for an image matching any candidate stem (exact then fuzzy)."""
    if not directory.is_dir():
        return None
    stem_list = [s for s in stems if s]
    if not stem_list:
        return None

    for candidate_stem in stem_list:
        for ext in _IMAGE_EXTS:
            p = directory / f"{candidate_stem}{ext}"
            if p.is_file():
                return p

    try:
        entries = [e for e in directory.iterdir() if e.is_file() and e.suffix.lower() in _IMAGE_EXTS]
    except OSError:
        return None
    if not entries:
        return None

    exact_low = {s.lower() for s in stem_list}
    slugs = [_slugify_for_lookup(s) for s in stem_list]
    slugs = [s for s in slugs if s]

    for entry in entries:
        if entry.stem.lower() in exact_low:
            return entry

    best: Optional[Path] = None
    for entry in entries:
        entry_slug = _slugify_for_lookup(entry.stem)
        if not entry_slug:
            continue
        if entry_slug in slugs:
            return entry
        if best is None:
            for s in slugs:
                if len(s) >= 4 and (entry_slug.startswith(s) or s.startswith(entry_slug)):
                    best = entry
                    break
    return best


def _find_named_file_in_port(port_dir: Path, filenames: Tuple[str, ...]) -> Optional[Path]:
    """Check port_dir root and up to 1 nested folder level for named PortMaster art files."""
    if not port_dir.is_dir():
        return None
    for fname in filenames:
        p = port_dir / fname
        if p.is_file():
            return p
    # Case-insensitive scan on root + 1-level subdirs (e.g. ports/game/gamedata/cover.png)
    wanted_low = {f.lower(): i for i, f in enumerate(filenames)}
    best_rank = len(filenames) + 1
    best_path: Optional[Path] = None
    try:
        roots = [port_dir] + [d for d in sorted(port_dir.iterdir()) if d.is_dir() and not d.name.startswith(".")]
    except OSError:
        return None
    for parent in roots:
        try:
            for item in parent.iterdir():
                if not item.is_file():
                    continue
                rank = wanted_low.get(item.name.lower())
                if rank is not None and rank < best_rank:
                    best_rank = rank
                    best_path = item
        except OSError:
            continue
    return best_path


def find_portmaster_source_image(
    port_dir: Path,
    prefer_screenshot: bool = False,
) -> Tuple[Optional[Path], str]:
    """Return ``(image_path, kind)`` checking ``cover.png`` first or falling back to ``screenshot.png``."""
    if not port_dir or not port_dir.is_dir():
        return None, ""
    if prefer_screenshot:
        ss = _find_named_file_in_port(port_dir, _PORT_SCREENSHOT_NAMES)
        if ss is not None:
            return ss, "screenshot"
        cov = _find_named_file_in_port(port_dir, _PORT_COVER_NAMES)
        if cov is not None:
            return cov, "cover"
        return None, ""

    cov = _find_named_file_in_port(port_dir, _PORT_COVER_NAMES)
    if cov is not None:
        return cov, "cover"

    # Also honor cover/image metadata in port.json if present
    port_json = port_dir / "port.json"
    if port_json.is_file():
        try:
            raw = json.loads(port_json.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                attr = raw.get("attr") if isinstance(raw.get("attr"), dict) else {}
                for key in ("image", "cover", "boxart"):
                    val = attr.get(key) or raw.get(key)
                    if isinstance(val, str) and val.strip():
                        cand = port_dir / val.strip()
                        if cand.is_file() and cand.suffix.lower() in _IMAGE_EXTS:
                            return cand, "cover"
        except (OSError, json.JSONDecodeError):
            pass

    ss = _find_named_file_in_port(port_dir, _PORT_SCREENSHOT_NAMES)
    if ss is not None:
        return ss, "screenshot"

    extra = _find_named_file_in_port(port_dir, _PORT_EXTRA_NAMES)
    if extra is not None:
        return extra, "logo"
    return None, ""


def _discover_port_installations(paths: ChroniclePaths) -> List[Tuple[str, str, Path]]:
    """Return ``[(slug, launch_script_stem, port_dir), ...]`` across all PortMaster roots."""
    gamedir_re = re.compile(r'(?:ports|PORTS)/([A-Za-z0-9_.-]+)')
    script_by_slug: Dict[str, str] = {}
    port_dirs_by_slug: Dict[str, Path] = {}

    for base in paths.portmaster_dirs:
        if not base.is_dir():
            continue
        for sh in sorted(base.glob("*.sh")):
            stem = sh.stem.strip()
            slug_key = _compact_slug(stem)
            if slug_key:
                script_by_slug.setdefault(slug_key, stem)
            try:
                txt = sh.read_text(encoding="utf-8", errors="ignore")[:16384]
                for m in gamedir_re.finditer(txt):
                    folder_slug = m.group(1).lower().strip()
                    if folder_slug and folder_slug not in ("common", "portmaster"):
                        script_by_slug[folder_slug] = stem
            except OSError:
                continue

        for child in sorted(base.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            low = child.name.lower().strip()
            if low in ("common", "portmaster"):
                continue
            port_dirs_by_slug.setdefault(low, child)

    results: List[Tuple[str, str, Path]] = []
    for slug, pdir in port_dirs_by_slug.items():
        compact = _compact_slug(slug)
        script_stem = script_by_slug.get(slug) or script_by_slug.get(compact) or ""
        if not script_stem:
            port_json = pdir / "port.json"
            if port_json.is_file():
                try:
                    raw = json.loads(port_json.read_text(encoding="utf-8"))
                    t = (raw.get("attr") or {}).get("title") or raw.get("title") if isinstance(raw, dict) else None
                    if isinstance(t, str) and t.strip():
                        script_stem = t.strip()
                except (OSError, json.JSONDecodeError):
                    pass
        if not script_stem:
            script_stem = pdir.name
        results.append((slug, script_stem, pdir))
    return results


def resolve_portmaster_catalogue_dir(paths: ChroniclePaths) -> Path:
    """Resolve the muOS ``MUOS/info/catalogue/<External - Ports>`` directory."""
    cat_roots = list(paths.catalogue_dirs) if paths.catalogue_dirs else (
        [paths.sd1_root / "MUOS" / "info" / "catalogue"]
        + ([paths.sd2_root / "MUOS" / "info" / "catalogue"] if paths.sd2_root else [])
    )
    preferred_names = ("External - Ports", "Ports", "PORTS", "PortMaster")
    for cat_root in cat_roots:
        for name in preferred_names:
            cand = cat_root / name
            if cand.is_dir():
                return cand
    for cat_root in cat_roots:
        if cat_root.is_dir():
            return cat_root / "External - Ports"
    return cat_roots[0] / "External - Ports"


def resize_image_to_catalogue_png(
    src_path: Path,
    dst_path: Path,
    target_size: Tuple[int, int] = (320, 240),
) -> bool:
    """Convert and resize any image to an aspect-preserved ``target_size`` RGBA PNG."""
    tw = max(16, int(target_size[0]))
    th = max(16, int(target_size[1]))
    if not src_path.is_file():
        return False

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst_path.with_suffix(".tmp.png")

    # 1. Pillow path (fastest high-quality Lanczos for PNG/JPG/WebP)
    try:
        from PIL import Image  # type: ignore

        with Image.open(src_path) as im:
            im = im.convert("RGBA")
            sw, sh = im.size
            if sw <= 0 or sh <= 0:
                return False
            scale = min(tw / sw, th / sh)
            nw = max(1, int(round(sw * scale)))
            nh = max(1, int(round(sh * scale)))
            resampler = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
            resized = im.resize((nw, nh), resampler)
            canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            canvas.paste(resized, ((tw - nw) // 2, (th - nh) // 2), resized)
            canvas.save(tmp_path, "PNG")
        tmp_path.replace(dst_path)
        return True
    except ImportError:
        pass
    except Exception:
        pass

    # 2. Pure-Python + PySDL2 fallback (no Pillow required on muOS handhelds)
    try:
        from .ui import sdl_backend

        loaded = sdl_backend.image.load(src_path)
        sw, sh = loaded.get_width(), loaded.get_height()
        if sw <= 0 or sh <= 0:
            return False
        scale = min(tw / sw, th / sh)
        nw = max(1, int(round(sw * scale)))
        nh = max(1, int(round(sh * scale)))
        scaled = sdl_backend.transform.scale(loaded, (nw, nh))
        src_rgba = scaled._ensure_rgba_bytes()

        canvas = bytearray(tw * th * 4)
        ox = (tw - nw) // 2
        oy = (th - nh) // 2
        row_bytes = nw * 4
        for y in range(nh):
            dst_off = ((oy + y) * tw + ox) * 4
            src_off = y * row_bytes
            canvas[dst_off : dst_off + row_bytes] = src_rgba[src_off : src_off + row_bytes]

        sdl_backend._write_png_rgba(tmp_path, tw, th, bytes(canvas))
        tmp_path.replace(dst_path)
        return True
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        return False


def export_single_portmaster_artwork(
    paths: ChroniclePaths,
    game_name: str,
    port_dir: Optional[Path] = None,
    target_size: Tuple[int, int] = (320, 240),
    overwrite: bool = True,
) -> Tuple[bool, str]:
    """Convert one PortMaster port's cover.png (fallback screenshot.png) into muOS catalogue box/."""
    installs = _discover_port_installations(paths)
    compact_target = _compact_slug(game_name)
    matched_dir = port_dir if (port_dir and port_dir.is_dir()) else None
    script_stem = game_name

    for slug, st_name, pdir in installs:
        if matched_dir is not None and pdir.resolve() == matched_dir.resolve():
            script_stem = st_name
            break
        if compact_target and compact_target in (_compact_slug(slug), _compact_slug(st_name)):
            matched_dir = pdir
            script_stem = st_name
            break

    if matched_dir is None:
        return False, f"Port folder not found for {game_name}"

    src_img, kind = find_portmaster_source_image(matched_dir)
    if src_img is None:
        return False, f"No cover.png or screenshot.png in {matched_dir.name}"

    cat_dir = resolve_portmaster_catalogue_dir(paths)
    box_dst = cat_dir / "box" / f"{script_stem}.png"
    if box_dst.is_file() and not overwrite:
        return False, f"Catalogue art already exists: {box_dst.name}"

    ok = resize_image_to_catalogue_png(src_img, box_dst, target_size=target_size)
    if not ok:
        return False, f"Failed to convert {src_img.name}"

    # Also populate preview/ from screenshot if available
    ss_img, _ = find_portmaster_source_image(matched_dir, prefer_screenshot=True)
    if ss_img is not None:
        prev_dst = cat_dir / "preview" / f"{script_stem}.png"
        if overwrite or not prev_dst.is_file():
            resize_image_to_catalogue_png(ss_img, prev_dst, target_size=target_size)

    return True, f"Saved {target_size[0]}x{target_size[1]} ({kind}) -> {box_dst.parent.parent.name}/box/{box_dst.name}"


def sync_portmaster_catalogue_artwork(
    paths: ChroniclePaths,
    target_size: Tuple[int, int] = (320, 240),
    overwrite: bool = False,
) -> Tuple[int, int]:
    """Convert PortMaster cover/screenshot images into muOS info/catalogue/External - Ports/box/."""
    cat_dir = resolve_portmaster_catalogue_dir(paths)
    box_dir = cat_dir / "box"
    preview_dir = cat_dir / "preview"

    converted = 0
    skipped = 0
    for _slug, script_stem, port_dir in _discover_port_installations(paths):
        src_img, _ = find_portmaster_source_image(port_dir)
        if src_img is None:
            continue

        box_dst = box_dir / f"{script_stem}.png"
        did_any = False
        if overwrite or not box_dst.is_file():
            if resize_image_to_catalogue_png(src_img, box_dst, target_size=target_size):
                did_any = True
        else:
            skipped += 1

        ss_img, _ = find_portmaster_source_image(port_dir, prefer_screenshot=True)
        if ss_img is not None:
            prev_dst = preview_dir / f"{script_stem}.png"
            if overwrite or not prev_dst.is_file():
                resize_image_to_catalogue_png(ss_img, prev_dst, target_size=target_size)

        if did_any:
            converted += 1

    return converted, skipped


class BoxArtFinder:
    """Finds and caches box art / cover image paths for RetroArch and PortMaster games."""

    def __init__(self, paths: ChroniclePaths) -> None:
        self.paths = paths
        self._cache: Dict[str, Optional[Path]] = {}
        self._pm_index: Optional[Dict[str, Tuple[Path, str]]] = None

    def _catalogue_roots(self) -> List[Path]:
        if self.paths.catalogue_dirs:
            return list(self.paths.catalogue_dirs)
        roots = [self.paths.sd1_root]
        if self.paths.sd2_root:
            roots.append(self.paths.sd2_root)
        return [r / "MUOS" / "info" / "catalogue" for r in roots]

    def _ensure_pm_index(self) -> Dict[str, Tuple[Path, str]]:
        if self._pm_index is not None:
            return self._pm_index
        idx: Dict[str, Tuple[Path, str]] = {}
        for slug, script_stem, port_dir in _discover_port_installations(self.paths):
            idx.setdefault(slug.lower(), (port_dir, script_stem))
            compact = _compact_slug(slug)
            if compact:
                idx.setdefault(compact, (port_dir, script_stem))
            sc = _compact_slug(script_stem)
            if sc:
                idx.setdefault(sc, (port_dir, script_stem))
        self._pm_index = idx
        return idx

    def _matching_sys_dirs(self, cat_root: Path, system: str) -> List[Path]:
        sys_code = system.upper()
        known_names = _SYSTEM_CATALOGUE_NAMES.get(sys_code, [system])
        dirs: List[Path] = []
        seen: set[Path] = set()

        for name in known_names:
            cand = cat_root / name
            if cand.is_dir() and cand not in seen:
                seen.add(cand)
                dirs.append(cand)

        # Fallback: inspect actual folders under MUOS/info/catalogue/ and normalize their names
        try:
            for child in sorted(cat_root.iterdir()):
                if child.is_dir() and child not in seen:
                    if infer_system_from_core(child.name).upper() == sys_code:
                        seen.add(child)
                        dirs.append(child)
        except OSError:
            pass
        return dirs

    def find_retroarch(self, game_name: str, system: str, rom_stem: str = "") -> Optional[Path]:
        """Look up box art in ``MUOS/info/catalogue/<SystemFolder>/box/<GameName>.*``."""
        stems = [s for s in (rom_stem, game_name) if s]
        for cat_root in self._catalogue_roots():
            if not cat_root.is_dir():
                continue
            for sys_dir in self._matching_sys_dirs(cat_root, system):
                for subdir in _BOX_SUBDIRS:
                    search_dir = sys_dir / subdir if subdir else sys_dir
                    hit = _find_image_in_dir(search_dir, stems)
                    if hit:
                        return hit
        return None

    def find_portmaster(
        self,
        game_name: str,
        port_dir: Optional[Path] = None,
        script_stem: str = "",
    ) -> Optional[Path]:
        """Look up artwork for a PortMaster game.

        Priority:
          1. ``<port_dir>/cover.*`` (port folder cover art)
          2. ``MUOS/info/catalogue/{External - Ports,Ports,PORTS}/box/<Name>.*``
          3. ``<port_dir>/screenshot.*`` (port folder screenshot fallback)
          4. ``MUOS/info/catalogue/{External - Ports,Ports,PORTS}/preview/<Name>.*``
          5. ``<port_dir>/{logo,game}.png`` or legacy ``<slug>/cover|screenshot.png``
        """
        pm_idx = self._ensure_pm_index()
        compact = _compact_slug(game_name)
        if port_dir is None or not script_stem:
            hit_entry = pm_idx.get(game_name.lower()) or pm_idx.get(compact)
            if hit_entry:
                if port_dir is None:
                    port_dir = hit_entry[0]
                if not script_stem:
                    script_stem = hit_entry[1]

        # 1. Port folder cover art
        if port_dir and port_dir.is_dir():
            cov = _find_named_file_in_port(port_dir, _PORT_COVER_NAMES)
            if cov is not None:
                return cov

        stems = [s for s in (script_stem, game_name, compact) if s]
        port_cat_names = _SYSTEM_CATALOGUE_NAMES["PORTMASTER"]

        # 2. muOS catalogue box/ folders
        for cat_root in self._catalogue_roots():
            if not cat_root.is_dir():
                continue
            for cat_name in port_cat_names:
                pdir = cat_root / cat_name
                if not pdir.is_dir():
                    continue
                for sub in ("box", "box_art", "boxart", "cover", "covers"):
                    hit = _find_image_in_dir(pdir / sub, stems)
                    if hit is not None:
                        return hit

        # 3. Port folder screenshot fallback
        if port_dir and port_dir.is_dir():
            ss = _find_named_file_in_port(port_dir, _PORT_SCREENSHOT_NAMES)
            if ss is not None:
                return ss

        # 4. muOS catalogue preview/ folders
        for cat_root in self._catalogue_roots():
            if not cat_root.is_dir():
                continue
            for cat_name in port_cat_names:
                pdir = cat_root / cat_name
                if not pdir.is_dir():
                    continue
                for sub in ("preview", "previews", ""):
                    hit = _find_image_in_dir(pdir / sub if sub else pdir, stems)
                    if hit is not None:
                        return hit

        # 5. Port extra fallback (logo/game) & per-slug subfolders in catalogue
        if port_dir and port_dir.is_dir():
            extra = _find_named_file_in_port(port_dir, _PORT_EXTRA_NAMES)
            if extra is not None:
                return extra

        for cat_root in self._catalogue_roots():
            for cat_name in port_cat_names:
                pdir = cat_root / cat_name
                if not pdir.is_dir():
                    continue
                try:
                    for child in pdir.iterdir():
                        if child.is_dir() and _compact_slug(child.name) == compact:
                            img, _ = find_portmaster_source_image(child)
                            if img is not None:
                                return img
                except OSError:
                    continue
        return None

    def find(
        self,
        game_id: str,
        game_name: str,
        system: str,
        is_portmaster: bool = False,
        port_dir: Optional[Path] = None,
        rom_stem: str = "",
    ) -> Optional[Path]:
        """Return a cached artwork Path (or None) for the given game."""
        if game_id in self._cache:
            return self._cache[game_id]

        if is_portmaster or system == "PORTMASTER":
            result = self.find_portmaster(game_name, port_dir=port_dir, script_stem=rom_stem)
        else:
            result = self.find_retroarch(game_name, system, rom_stem=rom_stem)

        self._cache[game_id] = result
        return result

    def invalidate(self, game_id: Optional[str] = None) -> None:
        """Clear cached lookups and port installation index."""
        if game_id is None:
            self._cache.clear()
            self._pm_index = None
        else:
            self._cache.pop(game_id, None)


def load_image_surface(pygame, image_path: Path, target_w: int, target_h: int):
    """Load and proportionally scale an artwork image for Pygame or PySDL2."""
    try:
        try:
            surf = pygame.image.load(str(image_path))
        except Exception:
            buf = io.BytesIO(image_path.read_bytes())
            surf = pygame.image.load(buf)
        if surf is None:
            return None
        src_w, src_h = surf.get_width(), surf.get_height()
        if src_w <= 0 or src_h <= 0:
            return None
        scale = min(target_w / src_w, target_h / src_h)
        new_w = max(1, int(src_w * scale))
        new_h = max(1, int(src_h * scale))
        try:
            if hasattr(pygame.transform, "smoothscale"):
                scaled = pygame.transform.smoothscale(surf, (new_w, new_h))
            else:
                scaled = pygame.transform.scale(surf, (new_w, new_h))
        except Exception:
            scaled = pygame.transform.scale(surf, (new_w, new_h))
        if hasattr(scaled, "_tex_key"):
            scaled._tex_key = ("boxart", str(image_path), new_w, new_h)
        return scaled
    except Exception:
        return None
