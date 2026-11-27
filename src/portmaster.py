"""PortMaster game detector, save folder scanner, and .tar.gz snapshot bundler."""

from __future__ import annotations

import json
import os
import re
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import ChroniclePaths
from .scanner import SaveItem, slugify_game_id

DEFAULT_SAVE_SUBDIRS = [
    "savedata",
    "saves",
    "save",
    "conf",
    "gamedata/saves",
    "gamedata/Saves",
    "config",
    "userdata",
    ".config",
    ".local/share",
]

_MIXED_ASSET_SUBDIRS = {".", "assets", "gamedata"}
_MAX_MIXED_SAVE_BYTES = 8 * 1024 * 1024
_NON_SAVE_EXTS = {
    ".so", ".dll", ".exe", ".aarch64", ".armhf", ".x86_64", ".sh", ".py", ".pyc", ".lua",
    ".pck", ".droid", ".win", ".ios", ".wad", ".pak", ".zip", ".tar", ".gz", ".xz", ".7z",
    ".ogg", ".mp3", ".wav", ".flac", ".mp4", ".webm", ".png", ".jpg", ".jpeg", ".bmp",
    ".ttf", ".otf", ".glsl", ".vert", ".frag",
}
_PORT_META_FILES = {
    "port.json", "gameinfo.xml", "control.txt", "readme.txt", "readme.md",
    "license", "license.txt", "manifest.json", "gmloader.json",
}
_SAVE_LIKE_EXTS = {
    ".sav", ".srm", ".dat", ".bin", ".json", ".ini", ".cfg", ".xml", ".sol",
    ".jkr", ".db", ".sqlite", ".save", ".state", ".nv", ".his", ".hi", ".celeste",
}
_SAVE_NAME_HINTS = (
    "save", "profile", "progress", "slot", "record", "hiscore",
    "highscore", "user", "player", "options", "settings", "prefs",
)


@dataclass
class PortMasterGame:
    slug: str
    display_name: str
    port_dir: Path
    save_roots: List[Path] = field(default_factory=list)
    save_files: List[Path] = field(default_factory=list)
    latest_mtime: float = 0.0
    total_size_bytes: int = 0


def load_portmaster_registry(registry_path: Path) -> Tuple[Dict[str, dict], List[str]]:
    ports: Dict[str, dict] = {}
    default_subdirs = list(DEFAULT_SAVE_SUBDIRS)
    if registry_path.is_file():
        try:
            raw = json.loads(registry_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                ports = raw.get("ports", {}) or {}
                if isinstance(raw.get("default_save_subdirs"), list):
                    default_subdirs = [str(s) for s in raw["default_save_subdirs"]]
        except (OSError, json.JSONDecodeError):
            pass
    return ports, default_subdirs


def _build_alias_index(registry_ports: Dict[str, dict]) -> Dict[str, Tuple[str, dict]]:
    index: Dict[str, Tuple[str, dict]] = {}
    for slug, info in registry_ports.items():
        index[slug.lower()] = (slug, info)
        for alias in info.get("aliases", []):
            low = str(alias).lower().strip()
            if low:
                index.setdefault(low, (slug, info))
                compact = re.sub(r"[^a-z0-9]+", "", low)
                if compact:
                    index.setdefault(compact, (slug, info))
    return index


def _match_registry_entry(
    folder_name: str,
    registry_ports: Dict[str, dict],
    alias_index: Optional[Dict[str, Tuple[str, dict]]] = None,
) -> Tuple[str, Optional[dict]]:
    low = folder_name.lower().strip()
    if low in registry_ports:
        return low, registry_ports[low]
    compact = re.sub(r"[^a-z0-9]+", "", low)
    if alias_index is not None:
        hit = alias_index.get(low) or alias_index.get(compact)
        if hit:
            return hit
        return low, None
    for slug, info in registry_ports.items():
        aliases = [a.lower() for a in info.get("aliases", [])]
        if low in aliases or compact == slug:
            return slug, info
    return low, None


def _is_save_candidate_in_mixed_dir(path: Path, size: int) -> bool:
    """Filter out binaries/assets when scanning '.' or mixed 'assets'/'gamedata' dirs."""
    if size <= 0 or size > _MAX_MIXED_SAVE_BYTES:
        return False
    name_low = path.name.lower()
    if name_low in _PORT_META_FILES or name_low.endswith(".so") or ".so." in name_low:
        return False
    ext = path.suffix.lower()
    if ext in _NON_SAVE_EXTS:
        return False
    if ext in _SAVE_LIKE_EXTS:
        return True
    return any(hint in name_low for hint in _SAVE_NAME_HINTS)


def _collect_files(target: Path, mixed_dir: bool = False, non_recursive: bool = False) -> Tuple[List[Path], float, int]:
    files: List[Path] = []
    latest_mtime = 0.0
    total_size = 0
    if target.is_file():
        try:
            st = target.stat()
            if mixed_dir and not _is_save_candidate_in_mixed_dir(target, st.st_size):
                return [], 0.0, 0
            return [target], st.st_mtime, st.st_size
        except OSError:
            return [], 0.0, 0
    if not target.is_dir():
        return [], 0.0, 0
    iterator = target.iterdir() if non_recursive else target.rglob("*")
    for p in iterator:
        if p.is_file():
            try:
                st = p.stat()
                if mixed_dir and not _is_save_candidate_in_mixed_dir(p, st.st_size):
                    continue
                files.append(p)
                total_size += st.st_size
                if st.st_mtime > latest_mtime:
                    latest_mtime = st.st_mtime
            except OSError:
                continue
    return files, latest_mtime, total_size


_STRONG_FALLBACK_EXTS = {
    ".sav", ".srm", ".save", ".jkr", ".sol", ".celeste", ".mcr", ".mcd", ".dsv",
}
_SKIP_SEARCH_DIRS = {
    "lib", "libs", "libs.aarch64", "libs.armhf", "bin", "runtime", "runtimes",
    "audio", "music", "sfx", "sound", "sounds", "font", "fonts", "shader", "shaders",
    "sprite", "sprites", "texture", "textures", "image", "images", "img", "gfx",
    "video", "videos", "movie", "movies", "locale", "locales", "lang", "translations",
    "__pycache__", ".git",
}


def _scan_launch_script_hints(
    portmaster_dirs: List[Path],
) -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    """Scan PortMaster *.sh launch scripts for display names and $GAMEDIR save-dir overrides."""
    names: Dict[str, str] = {}
    save_dirs: Dict[str, List[str]] = {}
    gamedir_re = re.compile(r'(?:ports|PORTS)/([A-Za-z0-9_.-]+)')
    var_dir_re = re.compile(
        r'(?:CONFDIR|SAVEDIR|XDG_DATA_HOME|XDG_CONFIG_HOME|HOME)\s*=\s*["\']?\$GAMEDIR/([^"\'\s;]+)'
    )
    bind_re = re.compile(
        r'bind_directories\s+[^"\']*(?:"[^"]*"|\'[^\']*\'|\S+)\s+["\']?\$GAMEDIR/([^"\'\s;]+)'
    )

    def _add_dir(key: str, rel: str) -> None:
        clean = rel.strip().strip('"').strip("'").rstrip("/")
        if clean and "$" not in clean and clean not in save_dirs.setdefault(key, []):
            save_dirs[key].append(clean)

    for base in portmaster_dirs:
        if not base.is_dir():
            continue
        for script in sorted(base.glob("*.sh")):
            display = script.stem.replace("_", " ").strip()
            slug_key = re.sub(r"[^a-z0-9]+", "", script.stem.lower())
            if slug_key:
                names.setdefault(slug_key, display)
            try:
                text = script.read_text(encoding="utf-8", errors="ignore")[:16384]
            except OSError:
                continue
            matched_keys: List[str] = [slug_key] if slug_key else []
            for m in gamedir_re.finditer(text):
                folder_slug = m.group(1).lower().strip()
                if folder_slug and folder_slug not in ("common", "portmaster"):
                    names[folder_slug] = display
                    if folder_slug not in matched_keys:
                        matched_keys.append(folder_slug)
            for pat in (var_dir_re, bind_re):
                for m in pat.finditer(text):
                    rel = m.group(1)
                    for k in matched_keys:
                        _add_dir(k, rel)
    return names, save_dirs


def _inspect_unofficial_port_metadata(port_dir: Path) -> Tuple[Optional[str], List[str]]:
    """Inspect port.json, gmloader.json, and local *.sh scripts inside an unofficial port folder."""
    title: Optional[str] = None
    extra_paths: List[str] = []

    port_json = port_dir / "port.json"
    if port_json.is_file():
        try:
            raw = json.loads(port_json.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                t = (raw.get("attr") or {}).get("title") or raw.get("title")
                if isinstance(t, str) and t.strip():
                    title = t.strip()
        except (OSError, json.JSONDecodeError):
            pass

    for gm_path in [port_dir / "gmloader.json"] + sorted(port_dir.glob("*/gmloader.json"))[:3]:
        if gm_path.is_file():
            try:
                gm = json.loads(gm_path.read_text(encoding="utf-8"))
                save_dir = gm.get("save_dir") if isinstance(gm, dict) else None
                if isinstance(save_dir, str) and save_dir.strip():
                    rel_prefix = gm_path.parent.relative_to(port_dir).as_posix()
                    candidate = save_dir.strip().lstrip("./")
                    if rel_prefix != ".":
                        candidate = f"{rel_prefix}/{candidate}" if candidate else rel_prefix
                    if candidate and candidate not in extra_paths:
                        extra_paths.append(candidate)
            except (OSError, json.JSONDecodeError, ValueError):
                pass

    var_dir_re = re.compile(
        r'(?:CONFDIR|SAVEDIR|XDG_DATA_HOME|XDG_CONFIG_HOME|HOME)\s*=\s*["\']?\$GAMEDIR/([^"\'\s;]+)'
    )
    bind_re = re.compile(
        r'bind_directories\s+[^"\']*(?:"[^"]*"|\'[^\']*\'|\S+)\s+["\']?\$GAMEDIR/([^"\'\s;]+)'
    )
    for sh_path in sorted(port_dir.glob("*.sh"))[:4]:
        try:
            text = sh_path.read_text(encoding="utf-8", errors="ignore")[:16384]
        except OSError:
            continue
        for pat in (var_dir_re, bind_re):
            for m in pat.finditer(text):
                rel = m.group(1).strip().rstrip("/")
                if rel and "$" not in rel and rel not in extra_paths:
                    extra_paths.append(rel)

    return title, extra_paths


def _resolve_case_insensitive_rel(base_dir: Path, rel: str) -> Optional[Path]:
    """Resolve a relative path, supporting case differences on case-sensitive Linux ext4."""
    direct = base_dir / rel
    if direct.exists():
        return direct
    cur = base_dir
    for part in Path(rel).parts:
        if part in ("", "."):
            continue
        exact = cur / part
        if exact.exists():
            cur = exact
            continue
        if not cur.is_dir():
            return None
        target_low = part.lower()
        match = None
        try:
            for entry in cur.iterdir():
                if entry.name.lower() == target_low:
                    match = entry
                    break
        except OSError:
            return None
        if match is None:
            return None
        cur = match
    return cur


def _fallback_search_save_files(port_dir: Path, max_depth: int = 3) -> List[Path]:
    """Last-resort save-file search for unofficial ports outside standard save directories."""
    found: List[Path] = []

    def _walk(cur: Path, depth: int) -> None:
        try:
            entries = sorted(cur.iterdir())
        except OSError:
            return
        for entry in entries:
            name_low = entry.name.lower()
            if entry.is_dir():
                if depth < max_depth and not name_low.startswith(".") and name_low not in _SKIP_SEARCH_DIRS:
                    _walk(entry, depth + 1)
                continue
            if not entry.is_file():
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if not _is_save_candidate_in_mixed_dir(entry, st.st_size):
                continue
            ext = entry.suffix.lower()
            if depth == 0 or ext in _STRONG_FALLBACK_EXTS or any(h in name_low for h in _SAVE_NAME_HINTS):
                found.append(entry)

    _walk(port_dir, 0)
    return found


def detect_portmaster_games(paths: ChroniclePaths) -> List[PortMasterGame]:
    """Auto-detect installed PortMaster games & save directories across SD1 and SD2."""
    registry_ports, default_subdirs = load_portmaster_registry(paths.portmaster_registry)
    alias_index = _build_alias_index(registry_ports)
    launch_names, launch_save_dirs = _scan_launch_script_hints(paths.portmaster_dirs)
    found: Dict[str, PortMasterGame] = {}

    for base in paths.portmaster_dirs:
        if not base.is_dir():
            continue
        # Only inspect actual port folders (directories containing game data)
        for child in sorted(base.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            slug, reg_entry = _match_registry_entry(child.name, registry_ports, alias_index=alias_index)
            folder_key = child.name.lower().strip()
            compact_key = re.sub(r"[^a-z0-9]+", "", folder_key)
            meta_title, meta_paths = _inspect_unofficial_port_metadata(child)
            display_name = (
                reg_entry.get("display_name")
                if reg_entry and reg_entry.get("display_name")
                else launch_names.get(folder_key)
                or launch_names.get(compact_key)
                or meta_title
                or child.name.replace("_", " ").replace("-", " ").title()
            )

            candidate_rel_paths: List[str] = []
            if reg_entry and isinstance(reg_entry.get("save_paths"), list):
                candidate_rel_paths.extend(reg_entry["save_paths"])
            for rel_hint in (launch_save_dirs.get(folder_key, []) + launch_save_dirs.get(compact_key, []) + meta_paths):
                if rel_hint not in candidate_rel_paths:
                    candidate_rel_paths.append(rel_hint)
            for d in default_subdirs:
                if d not in candidate_rel_paths:
                    candidate_rel_paths.append(d)

            seen_roots: List[Path] = []
            seen_files: set[Path] = set()
            all_files: List[Path] = []
            latest_mtime = 0.0
            total_size = 0

            for rel in candidate_rel_paths:
                norm_rel = rel.strip().rstrip("/") or "."
                if norm_rel.startswith("$HOME/"):
                    sub = norm_rel[len("$HOME/"):].strip("/")
                    # Guard against generic system dirs without a game-specific subpath
                    if sub in ("", ".local", ".local/share", ".config"):
                        continue
                    target = Path.home() / sub
                elif norm_rel == ".":
                    target = child
                else:
                    target = _resolve_case_insensitive_rel(child, norm_rel)
                if target is None or not target.exists():
                    continue

                is_root_dot = norm_rel == "."
                is_mixed = norm_rel in _MIXED_ASSET_SUBDIRS
                resolved = target.resolve()
                if not is_root_dot and any(resolved == prev or prev in resolved.parents for prev in seen_roots):
                    continue

                files, _, _ = _collect_files(target, mixed_dir=is_mixed, non_recursive=is_root_dot)
                new_files = [f for f in files if f.resolve() not in seen_files]
                if new_files:
                    if not is_root_dot:
                        seen_roots.append(resolved)
                    for f in new_files:
                        try:
                            st = f.stat()
                        except OSError:
                            continue
                        seen_files.add(f.resolve())
                        all_files.append(f)
                        total_size += st.st_size
                        if st.st_mtime > latest_mtime:
                            latest_mtime = st.st_mtime

            # Last-resort fallback search for unofficial ports with non-standard save layouts
            if not all_files:
                for f in _fallback_search_save_files(child):
                    try:
                        st = f.stat()
                    except OSError:
                        continue
                    resolved_f = f.resolve()
                    if resolved_f not in seen_files:
                        seen_files.add(resolved_f)
                        all_files.append(f)
                        total_size += st.st_size
                        if st.st_mtime > latest_mtime:
                            latest_mtime = st.st_mtime

            if not all_files:
                continue

            existing = found.get(slug)
            if existing is None or latest_mtime > existing.latest_mtime:
                found[slug] = PortMasterGame(
                    slug=slug,
                    display_name=display_name,
                    port_dir=child,
                    save_roots=seen_roots,
                    save_files=all_files,
                    latest_mtime=latest_mtime,
                    total_size_bytes=total_size,
                )

    return sorted(found.values(), key=lambda g: g.latest_mtime, reverse=True)


def scan_portmaster_saves(paths: ChroniclePaths) -> List[SaveItem]:
    """Return detected PortMaster games as unified SaveItem records."""
    games = detect_portmaster_games(paths)
    items: List[SaveItem] = []
    for g in games:
        primary_root = g.save_roots[0] if g.save_roots else g.port_dir
        items.append(
            SaveItem(
                game_id=slugify_game_id(g.display_name, "PORTMASTER"),
                game_name=g.display_name,
                system="PORTMASTER",
                save_type="portmaster",
                path=g.port_dir,
                mtime=g.latest_mtime,
                size_bytes=g.total_size_bytes,
                is_portmaster=True,
                extra_files=g.save_files,
            )
        )
    return items


def bundle_portmaster_save(save_item: SaveItem, output_tar_gz: Path) -> Path:
    """Package multi-file PortMaster save folders into a clean .tar.gz preserving structure & permissions."""
    output_tar_gz.parent.mkdir(parents=True, exist_ok=True)
    port_root = save_item.path.resolve()
    files = save_item.extra_files or [p for p in port_root.rglob("*") if p.is_file()]

    with tarfile.open(output_tar_gz, "w:gz") as tf:
        for file_path in files:
            resolved = file_path.resolve()
            try:
                arcname = resolved.relative_to(port_root).as_posix()
            except ValueError:
                arcname = f"external/{resolved.name}"
            tf.add(resolved, arcname=arcname, recursive=False)
    return output_tar_gz


def restore_portmaster_bundle(archive_path: Path, target_port_dir: Path) -> List[Path]:
    """Safely extract a PortMaster .tar.gz save bundle back into its port folder."""
    target_port_dir = target_port_dir.resolve()
    target_port_dir.mkdir(parents=True, exist_ok=True)
    restored: List[Path] = []

    with tarfile.open(archive_path, "r:gz") as tf:
        for member in tf.getmembers():
            # Prevent path traversal attacks
            member_path = (target_port_dir / member.name).resolve()
            if not str(member_path).startswith(str(target_port_dir)):
                raise ValueError(f"Unsafe archive member path: {member.name}")
            if member.isdir():
                member_path.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                member_path.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is not None:
                    member_path.write_bytes(src.read())
                    try:
                        os.chmod(member_path, member.mode & 0o777)
                    except OSError:
                        pass
                    restored.append(member_path)
    return restored
