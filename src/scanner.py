"""RetroArch & muOS save file and play activity log scanner."""

from __future__ import annotations

import csv
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .config import ChroniclePaths

SAVE_EXTENSIONS = {".srm", ".sav", ".eep", ".fla", ".sra", ".mcr", ".mcd", ".dsv"}
STATE_PATTERN = re.compile(r"\.state(\d*|auto)$", re.IGNORECASE)

CORE_TO_SYSTEM: Dict[str, str] = {
    # GBA / GB
    "mgba": "GBA",
    "gpsp": "GBA",
    "vba": "GBA",
    "gambatte": "GBC",
    "sameboy": "GB",
    "tgbdual": "GBC",
    # SNES
    "snes9x": "SNES",
    "bsnes": "SNES",
    "mednafen_snes": "SNES",
    # NES
    "fceumm": "NES",
    "nestopia": "NES",
    "mesen": "NES",
    # PlayStation
    "pcsx": "PS1",
    "swanstation": "PS1",
    "duckstation": "PS1",
    "mednafen_psx": "PS1",
    "pcsx2": "PS2",
    "play": "PS2",
    # Sega
    "genesis": "MD",
    "picodrive": "MD",
    "genesis_plus_gx": "MD",
    "pico_drive": "MD",
    "mednafen_segacd": "SEGACD",
    "flycast": "DC",
    # N64
    "mupen64": "N64",
    "parallel_n64": "N64",
    "mupen64plus": "N64",
    # PSP
    "ppsspp": "PSP",
    # NDS
    "melonds": "NDS",
    "desmume": "NDS",
    "drastic": "NDS",
    # Arcade / MAME
    "fbneo": "ARCADE",
    "mame": "ARCADE",
    "mame2003": "ARCADE",
    "mame2010": "ARCADE",
    "fbalpha": "ARCADE",
    # NEC / SNK / Other
    "mednafen_pce": "PCE",
    "mednafen_pcfx": "PCFX",
    "mednafen_ngp": "NGP",
    "mednafen_wswan": "WS",
    "mednafen_vb": "VB",
    "beetle_vb": "VB",
    "atari800": "A800",
    "stella": "A2600",
    "prosystem": "A7800",
    "handy": "LYNX",
    "o2em": "ODYSSEY",
    "bluemsx": "MSX",
    "fmsx": "MSX",
    # GBA ports of ports
    "portmaster": "PORTMASTER",
    "ports": "PORTMASTER",
}

# Human-readable labels for system badges shown in the UI
SYSTEM_DISPLAY_NAMES: Dict[str, str] = {
    "GBA": "GBA",
    "GBC": "GBC",
    "GB": "GB",
    "SNES": "SNES",
    "NES": "NES",
    "PS1": "PS1",
    "PS2": "PS2",
    "MD": "GENESIS",
    "SEGACD": "SEGA CD",
    "DC": "DREAMCAST",
    "N64": "N64",
    "PSP": "PSP",
    "NDS": "NDS",
    "ARCADE": "ARCADE",
    "PCE": "PC ENGINE",
    "PCFX": "PC-FX",
    "NGP": "NEO GEO PKT",
    "WS": "WONDERSWAN",
    "VB": "VIRTUAL BOY",
    "A2600": "ATARI 2600",
    "A7800": "ATARI 7800",
    "A800": "ATARI 800",
    "LYNX": "ATARI LYNX",
    "MSX": "MSX",
    "PORTMASTER": "PORTMASTER",
    "RETRO": "RETRO",
}


@dataclass
class SaveItem:
    game_id: str
    game_name: str
    system: str
    save_type: str  # "retroarch_save", "retroarch_state", "portmaster"
    path: Path
    mtime: float
    size_bytes: int
    is_portmaster: bool = False
    extra_files: List[Path] = field(default_factory=list)


@dataclass
class ActivityEntry:
    game_id: str
    game_name: str
    system: str
    last_played: float
    total_seconds: int = 0
    last_session_seconds: int = 0
    launch_count: int = 1
    is_portmaster: bool = False
    latest_save: Optional[SaveItem] = None


def slugify_game_id(name: str, system: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    sys_clean = re.sub(r"[^a-z0-9]+", "_", system.lower()).strip("_")
    return f"{sys_clean}__{clean}" if sys_clean else clean


def system_display_name(system_code: str) -> str:
    """Return a clean, human-readable badge label for a system code."""
    return SYSTEM_DISPLAY_NAMES.get(system_code.upper(), system_code.upper())


# muOS ROM folder name → system code (case-insensitive substring match)
_FOLDER_ALIASES: Dict[str, str] = {
    # Nintendo
    "gba": "GBA",
    "gameboy advance": "GBA",
    "gbadvance": "GBA",
    "gameboyadvance": "GBA",
    "gbc": "GBC",
    "gameboycolor": "GBC",
    "gameboy color": "GBC",
    "gb": "GB",
    "gameboy": "GB",
    "nds": "NDS",
    "nintendo ds": "NDS",
    "nintendods": "NDS",
    "n64": "N64",
    "nintendo64": "N64",
    "nintendo 64": "N64",
    "snes": "SNES",
    "super nintendo": "SNES",
    "supernintendo": "SNES",
    "nes": "NES",
    "nintendo": "NES",
    # PlayStation
    "ps1": "PS1",
    "ps2": "PS2",
    "psx": "PS1",
    "playstation": "PS1",
    "psp": "PSP",
    # Sega
    "genesis": "MD",
    "megadrive": "MD",
    "mega drive": "MD",
    "md": "MD",
    "sega": "MD",
    "segacd": "SEGACD",
    "sega cd": "SEGACD",
    "dreamcast": "DC",
    "dc": "DC",
    # Atari
    "atari2600": "A2600",
    "atari 2600": "A2600",
    "atari7800": "A7800",
    "atari800": "A800",
    "lynx": "LYNX",
    # NEC / SNK / Other
    "pce": "PCE",
    "pcengine": "PCE",
    "pc engine": "PCE",
    "ngp": "NGP",
    "neogeopocket": "NGP",
    "wswan": "WS",
    "wonderswan": "WS",
    "arcade": "ARCADE",
    "mame": "ARCADE",
    "fbneo": "ARCADE",
    "msx": "MSX",
    "vb": "VB",
    "virtuboy": "VB",
    "virtual boy": "VB",
    # PortMaster
    "portmaster": "PORTMASTER",
    "ports": "PORTMASTER",
}


def infer_system_from_core(folder_name: str) -> str:
    low = folder_name.lower().strip()
    # 1. Direct CORE_TO_SYSTEM key match (fastest)
    for key, sys_name in CORE_TO_SYSTEM.items():
        if key in low:
            return sys_name
    # 2. Folder alias table (handles muOS ROM folder names like "Nintendo GBA")
    compact = re.sub(r"[^a-z0-9]+", "", low)
    for alias, sys_name in _FOLDER_ALIASES.items():
        alias_compact = re.sub(r"[^a-z0-9]+", "", alias)
        if alias_compact and (alias_compact in compact or compact in alias_compact):
            return sys_name
    # 3. Last resort: clean up the raw folder name so it's readable, not garbled
    cleaned = re.sub(r"[^A-Za-z0-9/]+", " ", folder_name).strip().upper()
    return cleaned[:12] or "RETRO"


def clean_game_title(filename: str) -> str:
    stem = Path(filename).stem
    # Strip trailing .stateN or region tags like (USA)
    stem = re.sub(r"\.state\d*$", "", stem, flags=re.IGNORECASE)
    stem = re.sub(r"\s*[\(\[].*?[\)\]]", "", stem).strip()
    return stem or Path(filename).stem


def is_retroarch_state(path: Path) -> bool:
    return bool(STATE_PATTERN.search(path.name))


def scan_retroarch_saves(paths: ChroniclePaths) -> List[SaveItem]:
    """Scan MUOS/save/file and MUOS/save/state across SD1 and SD2."""
    items: List[SaveItem] = []

    def _walk(dirs: Iterable[Path], save_type: str) -> None:
        for base in dirs:
            if not base.is_dir():
                continue
            for file_path in base.rglob("*"):
                if not file_path.is_file():
                    continue
                ext = file_path.suffix.lower()
                if save_type == "retroarch_save" and ext not in SAVE_EXTENSIONS:
                    continue
                if save_type == "retroarch_state" and not is_retroarch_state(file_path):
                    continue
                try:
                    st = file_path.stat()
                except OSError:
                    continue
                rel_parts = file_path.relative_to(base).parts
                core_folder = rel_parts[0] if len(rel_parts) > 1 else "RETRO"
                system = infer_system_from_core(core_folder)
                title = clean_game_title(file_path.name)
                items.append(
                    SaveItem(
                        game_id=slugify_game_id(title, system),
                        game_name=title,
                        system=system,
                        save_type=save_type,
                        path=file_path,
                        mtime=st.st_mtime,
                        size_bytes=st.st_size,
                        is_portmaster=False,
                    )
                )

    _walk(paths.save_file_dirs, "retroarch_save")
    _walk(paths.save_state_dirs, "retroarch_state")
    items.sort(key=lambda s: s.mtime, reverse=True)
    return items


def _infer_activity_system(rec: dict, raw_path: str) -> str:
    runtime = str(rec.get("last_runtime") or rec.get("runtime") or "").lower()
    core = str(rec.get("last_core") or rec.get("core") or "").strip()
    sys_raw = str(rec.get("system") or "").strip()
    low_path = raw_path.lower()

    if "port" in runtime or "port" in core.lower() or "port" in sys_raw.lower() or "/ports/" in low_path:
        return "PORTMASTER"
    if sys_raw:
        return infer_system_from_core(sys_raw) if len(sys_raw) > 8 else sys_raw.upper()
    if core:
        return infer_system_from_core(core)
    if raw_path:
        parts = [p for p in Path(raw_path).parts if p not in ("/", "\\")]
        if len(parts) >= 2:
            parent = parts[-2]
            if parent.lower() not in ("roms", "rom", "mmc", "sdcard", "mnt"):
                return infer_system_from_core(parent)
    return "RETRO"


def _parse_activity_json(path: Path) -> List[ActivityEntry]:
    entries: List[ActivityEntry] = []
    if path.name.lower() == "daily.json" or path.name.startswith("."):
        return entries
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return entries

    # Support:
    # 1. List of record dicts (playtime_data.json list format)
    # 2. Single mutrack.c record dict (MUOS/info/track/<8hex>.json)
    # 3. Dict keyed by ROM path -> record dict (legacy playtime_data.json dict format)
    records: List[Tuple[str, dict]] = []
    if isinstance(raw, list):
        for rec in raw:
            if isinstance(rec, dict):
                records.append((str(rec.get("path") or ""), rec))
    elif isinstance(raw, dict):
        if any(k in raw for k in ("name", "title", "game", "path", "total_time", "launches")):
            records.append((str(raw.get("path") or ""), raw))
        else:
            for key, rec in raw.items():
                if isinstance(rec, dict):
                    records.append((str(rec.get("path") or key), rec))

    for key_path, rec in records:
        runtime = str(rec.get("last_runtime") or rec.get("runtime") or "").lower()
        if runtime == "app":
            continue
        raw_path = str(rec.get("path") or key_path or "")
        name = str(rec.get("name") or rec.get("title") or rec.get("game") or "").strip()
        if not name and raw_path:
            name = Path(raw_path).stem
        if not name:
            continue
        system = _infer_activity_system(rec, raw_path)
        last_played = float(rec.get("last_played") or rec.get("timestamp") or rec.get("start_time") or 0)
        total_time = int(rec.get("total_time") or rec.get("playtime") or 0)
        last_session = int(rec.get("last_session") or rec.get("duration") or 0)
        launches = int(rec.get("launch_count") or rec.get("launches") or 1)
        clean_name = clean_game_title(name)
        entries.append(
            ActivityEntry(
                game_id=slugify_game_id(clean_name, system),
                game_name=clean_name,
                system=system,
                last_played=last_played,
                total_seconds=total_time,
                last_session_seconds=last_session,
                launch_count=launches,
                is_portmaster=(system == "PORTMASTER"),
            )
        )
    return entries


def _parse_activity_csv(path: Path) -> List[ActivityEntry]:
    entries: List[ActivityEntry] = []
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            reader = csv.DictReader(f)
            for row in reader:
                name = (row.get("name") or row.get("game") or row.get("title") or "").strip()
                if not name:
                    continue
                sys_raw = (row.get("system") or row.get("core") or "RETRO").strip()
                system = "PORTMASTER" if "port" in sys_raw.lower() else infer_system_from_core(sys_raw)
                last_played = float(row.get("last_played") or row.get("timestamp") or 0)
                total_time = int(float(row.get("total_time") or row.get("duration") or 0))
                clean_name = clean_game_title(name)
                entries.append(
                    ActivityEntry(
                        game_id=slugify_game_id(clean_name, system),
                        game_name=clean_name,
                        system=system,
                        last_played=last_played,
                        total_seconds=total_time,
                        last_session_seconds=int(float(row.get("last_session") or 0)),
                        launch_count=int(float(row.get("launches") or 1)),
                        is_portmaster=(system == "PORTMASTER"),
                    )
                )
    except (OSError, ValueError):
        pass
    return entries


def scan_activity_logs(paths: ChroniclePaths) -> List[ActivityEntry]:
    """Parse muOS play activity logs (JSON and CSV formats)."""
    merged: Dict[str, ActivityEntry] = {}
    for base in paths.activity_dirs:
        if not base.is_dir():
            continue
        for file_path in sorted(base.rglob("*")):
            if not file_path.is_file():
                continue
            parsed: List[ActivityEntry] = []
            if file_path.suffix.lower() == ".json":
                parsed = _parse_activity_json(file_path)
            elif file_path.suffix.lower() == ".csv":
                parsed = _parse_activity_csv(file_path)
            for entry in parsed:
                existing = merged.get(entry.game_id)
                if existing is None:
                    merged[entry.game_id] = entry
                else:
                    existing.last_played = max(existing.last_played, entry.last_played)
                    existing.total_seconds = max(existing.total_seconds, entry.total_seconds)
                    existing.last_session_seconds = max(
                        existing.last_session_seconds, entry.last_session_seconds
                    )
                    existing.launch_count = max(existing.launch_count, entry.launch_count)
    return sorted(merged.values(), key=lambda e: e.last_played, reverse=True)


def build_unified_timeline(
    activity_entries: List[ActivityEntry],
    all_saves: List[SaveItem],
) -> List[ActivityEntry]:
    """Merge RetroArch/muOS activity logs with RetroArch & PortMaster save timestamps."""
    by_id: Dict[str, ActivityEntry] = {e.game_id: e for e in activity_entries}

    for save in all_saves:
        entry = by_id.get(save.game_id)
        if entry is None:
            entry = ActivityEntry(
                game_id=save.game_id,
                game_name=save.game_name,
                system=save.system,
                last_played=save.mtime,
                total_seconds=0,
                last_session_seconds=0,
                launch_count=1,
                is_portmaster=save.is_portmaster,
                latest_save=save,
            )
            by_id[save.game_id] = entry
        else:
            if save.mtime > entry.last_played:
                entry.last_played = save.mtime
            if entry.latest_save is None or save.mtime > entry.latest_save.mtime:
                entry.latest_save = save
            if save.is_portmaster:
                entry.is_portmaster = True
                entry.system = "PORTMASTER"

    return sorted(by_id.values(), key=lambda e: e.last_played, reverse=True)


def compute_statistics(
    timeline: List[ActivityEntry],
    all_saves: List[SaveItem],
    vault_counts: Tuple[int, int],
    journal_counts: Dict[str, int],
) -> Dict[str, object]:
    """Compute unified offline statistics across RetroArch systems and PortMaster."""
    total_seconds = sum(e.total_seconds for e in timeline)
    by_system: Dict[str, int] = {}
    games_by_system: Dict[str, int] = {}
    for e in timeline:
        by_system[e.system] = by_system.get(e.system, 0) + e.total_seconds
        games_by_system[e.system] = games_by_system.get(e.system, 0) + 1

    top_systems = sorted(
        [
            {
                "system": sys_name,
                "seconds": secs,
                "games": games_by_system.get(sys_name, 0),
            }
            for sys_name, secs in by_system.items()
        ],
        key=lambda x: (x["seconds"], x["games"]),
        reverse=True,
    )

    ra_backups, pm_backups = vault_counts
    total_journal = sum(journal_counts.values())
    completed = journal_counts.get("Completed", 0)
    completion_pct = int(round((completed / total_journal) * 100)) if total_journal > 0 else 0

    return {
        "total_seconds": total_seconds,
        "total_games": len(timeline),
        "total_saves_detected": len(all_saves),
        "retroarch_backups": ra_backups,
        "portmaster_backups": pm_backups,
        "total_backups": ra_backups + pm_backups,
        "top_systems": top_systems,
        "journal_counts": journal_counts,
        "completion_pct": completion_pct,
    }


def format_duration(seconds: int) -> str:
    if seconds <= 0:
        return "--"
    hours = seconds // 3600
    mins = (seconds % 3600) // 60
    if hours > 0:
        return f"{hours}h {mins:02d}m"
    if mins > 0:
        return f"{mins}m"
    return f"{seconds}s"


def format_time_ago(timestamp: float, now: Optional[float] = None) -> str:
    if timestamp <= 0:
        return "unknown"
    ref = now if now is not None else time.time()
    delta = max(0, int(ref - timestamp))
    if delta < 60:
        return f"{delta}s ago"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    days = delta // 86400
    return f"{days}d ago"
