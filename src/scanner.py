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
    "vbam": "GBA",
    "vba_next": "GBA",
    "vba-m": "GBA",
    "gambatte": "GBC",
    "tgbdual": "GBC",
    "sameboy": "GB",
    "gearboy": "GB",
    # SNES
    "snes9x": "SNES",
    "bsnes": "SNES",
    "mesen_s": "SNES",
    "mesen-s": "SNES",
    "mednafen_snes": "SNES",
    # NES
    "fceumm": "NES",
    "nestopia": "NES",
    "mesen": "NES",
    "quicknes": "NES",
    # PlayStation
    "pcsx2": "PS2",
    "pcsx": "PS1",
    "swanstation": "PS1",
    "duckstation": "PS1",
    "mednafen_psx": "PS1",
    "beetle_psx": "PS1",
    "ppsspp": "PSP",
    # Sega
    "genesis_plus_gx": "MD",
    "picodrive": "MD",
    "blastem": "MD",
    "genesis": "MD",
    "mednafen_segacd": "SEGACD",
    "gearsystem": "GG",
    "smsplus": "SMS",
    "yabause": "SATURN",
    "yabasanshiro": "SATURN",
    "kronos": "SATURN",
    "mednafen_saturn": "SATURN",
    "flycast": "DC",
    "reicast": "DC",
    # Nintendo 64 / DS / 3DS / GC
    "mupen64plus": "N64",
    "mupen64": "N64",
    "parallel_n64": "N64",
    "melonds": "NDS",
    "desmume": "NDS",
    "drastic": "NDS",
    "citra": "3DS",
    "dolphin": "GC",
    # Arcade / MAME / Neo Geo
    "fbneo": "ARCADE",
    "fbalpha": "ARCADE",
    "mame": "ARCADE",
    "gngeo": "NEOGEO",
    "geolith": "NEOGEO",
    "neocd": "NEOCD",
    # NEC / SNK / Bandai / Atari / Home Computers
    "mednafen_pcfx": "PCFX",
    "mednafen_pce": "PCE",
    "mednafen_supergrafx": "PCE",
    "mednafen_ngp": "NGP",
    "mednafen_wswan": "WS",
    "mednafen_vb": "VB",
    "beetle_vb": "VB",
    "atari800": "A800",
    "stella": "A2600",
    "a5200": "A5200",
    "prosystem": "A7800",
    "handy": "LYNX",
    "o2em": "ODYSSEY",
    "bluemsx": "MSX",
    "fmsx": "MSX",
    "vice": "C64",
    "puae": "AMIGA",
    "scummvm": "SCUMMVM",
    "dosbox": "DOS",
    "fake08": "PICO8",
    "pico8": "PICO8",
    "tic80": "TIC80",
    "easyrpg": "EASYRPG",
    "bluemsx_coleco": "COLECO",
    "freeintv": "INTV",
    # PortMaster
    "portmaster": "PORTMASTER",
    "external_ports": "PORTMASTER",
}

# Human-readable labels for system badges shown in the UI
SYSTEM_DISPLAY_NAMES: Dict[str, str] = {
    "GBA": "Nintendo GBA",
    "GBC": "Nintendo GBC",
    "GB": "Nintendo GB",
    "SNES": "Super Nintendo",
    "NES": "Nintendo NES",
    "N64": "Nintendo 64",
    "NDS": "Nintendo DS",
    "3DS": "Nintendo 3DS",
    "GC": "GameCube",
    "PS1": "PlayStation",
    "PS2": "PlayStation 2",
    "PSP": "Sony PSP",
    "MD": "Sega Genesis",
    "SMS": "Master System",
    "GG": "Game Gear",
    "SEGACD": "Sega CD",
    "32X": "Sega 32X",
    "SATURN": "Sega Saturn",
    "DC": "Dreamcast",
    "ARCADE": "Arcade",
    "NEOGEO": "Neo Geo",
    "NEOCD": "Neo Geo CD",
    "PCE": "PC Engine",
    "PCFX": "PC-FX",
    "NGP": "Neo Geo Pocket",
    "WS": "WonderSwan",
    "VB": "Virtual Boy",
    "A2600": "Atari 2600",
    "A5200": "Atari 5200",
    "A7800": "Atari 7800",
    "A800": "Atari 800",
    "LYNX": "Atari Lynx",
    "MSX": "MSX",
    "C64": "Commodore 64",
    "AMIGA": "Amiga",
    "SCUMMVM": "ScummVM",
    "DOS": "DOS",
    "PICO8": "PICO-8",
    "TIC80": "TIC-80",
    "EASYRPG": "EasyRPG",
    "COLECO": "ColecoVision",
    "INTV": "Intellivision",
    "ODYSSEY": "Odyssey 2",
    "PORTMASTER": "PortMaster",
    "RETRO": "RetroArch",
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
    file_stem: str = ""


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
    rom_path: Optional[Path] = None
    rom_stem: str = ""


def slugify_game_id(name: str, system: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    sys_clean = re.sub(r"[^a-z0-9]+", "_", system.lower()).strip("_")
    return f"{sys_clean}__{clean}" if sys_clean else clean


def system_display_name(system_code: str) -> str:
    """Return a clean, complete human-readable label for a system code."""
    raw = str(system_code or "").strip()
    if not raw:
        return "RetroArch"
    upper = raw.upper()
    if upper in SYSTEM_DISPLAY_NAMES:
        return SYSTEM_DISPLAY_NAMES[upper]
    # Try resolving long/unnormalized folder strings gracefully
    resolved = infer_system_from_core(raw).upper()
    if resolved in SYSTEM_DISPLAY_NAMES:
        return SYSTEM_DISPLAY_NAMES[resolved]
    return raw


# Canonical short tokens (matched against whole words so 'gb' never matches 'gba' and 'nes' never matches 'snes')
_TOKEN_SYSTEM_MAP: Dict[str, str] = {
    "gba": "GBA",
    "gbc": "GBC",
    "gb": "GB",
    "snes": "SNES",
    "sfc": "SNES",
    "nes": "NES",
    "fc": "NES",
    "n64": "N64",
    "nds": "NDS",
    "ds": "NDS",
    "3ds": "3DS",
    "gc": "GC",
    "ps1": "PS1",
    "psx": "PS1",
    "ps2": "PS2",
    "psp": "PSP",
    "md": "MD",
    "sms": "SMS",
    "gg": "GG",
    "segacd": "SEGACD",
    "32x": "32X",
    "saturn": "SATURN",
    "dc": "DC",
    "pce": "PCE",
    "pcecd": "PCE",
    "tg16": "PCE",
    "pcfx": "PCFX",
    "ngp": "NGP",
    "ngc": "NGP",
    "ws": "WS",
    "wsc": "WS",
    "vb": "VB",
    "a2600": "A2600",
    "a5200": "A5200",
    "a7800": "A7800",
    "a800": "A800",
    "lynx": "LYNX",
    "msx": "MSX",
    "c64": "C64",
    "amiga": "AMIGA",
    "dos": "DOS",
    "arcade": "ARCADE",
    "neogeo": "NEOGEO",
    "neocd": "NEOCD",
    "ports": "PORTMASTER",
    "portmaster": "PORTMASTER",
}

# Longer phrase aliases (matched longest-first against compact/normalized folder names)
_PHRASE_ALIASES: List[Tuple[str, str]] = sorted(
    [
        ("game boy advance", "GBA"),
        ("gameboy advance", "GBA"),
        ("nintendo gba", "GBA"),
        ("nitendo gba", "GBA"),
        ("game boy color", "GBC"),
        ("gameboy color", "GBC"),
        ("nintendo gbc", "GBC"),
        ("nitendo gbc", "GBC"),
        ("game boy", "GB"),
        ("gameboy", "GB"),
        ("nintendo gb", "GB"),
        ("super nintendo entertainment system", "SNES"),
        ("super nintendo", "SNES"),
        ("super famicom", "SNES"),
        ("nintendo snes", "SNES"),
        ("nintendo entertainment system", "NES"),
        ("famicom disk system", "NES"),
        ("famicom", "NES"),
        ("nintendo 64", "N64"),
        ("nintendo ds", "NDS"),
        ("nintendo 3ds", "3DS"),
        ("nintendo gamecube", "GC"),
        ("gamecube", "GC"),
        ("playstation portable", "PSP"),
        ("playstation 2", "PS2"),
        ("sony playstation", "PS1"),
        ("playstation", "PS1"),
        ("sega mega drive", "MD"),
        ("mega drive", "MD"),
        ("sega genesis", "MD"),
        ("genesis", "MD"),
        ("master system", "SMS"),
        ("game gear", "GG"),
        ("sega cd", "SEGACD"),
        ("mega cd", "SEGACD"),
        ("sega 32x", "32X"),
        ("sega saturn", "SATURN"),
        ("dreamcast", "DC"),
        ("pc engine", "PCE"),
        ("turbografx", "PCE"),
        ("pc fx", "PCFX"),
        ("neo geo pocket", "NGP"),
        ("neo geo cd", "NEOCD"),
        ("neo geo", "NEOGEO"),
        ("wonderswan", "WS"),
        ("virtual boy", "VB"),
        ("atari 2600", "A2600"),
        ("atari 5200", "A5200"),
        ("atari 7800", "A7800"),
        ("atari 800", "A800"),
        ("atari lynx", "LYNX"),
        ("commodore 64", "C64"),
        ("commodore amiga", "AMIGA"),
        ("scummvm", "SCUMMVM"),
        ("pico 8", "PICO8"),
        ("tic 80", "TIC80"),
        ("easyrpg", "EASYRPG"),
        ("colecovision", "COLECO"),
        ("intellivision", "INTV"),
        ("odyssey", "ODYSSEY"),
        ("external ports", "PORTMASTER"),
        ("port master", "PORTMASTER"),
        ("vba", "GBA"),
    ],
    key=lambda kv: len(kv[0].replace(" ", "")),
    reverse=True,
)


def infer_system_from_core(folder_name: str) -> str:
    raw = str(folder_name or "").strip()
    if not raw:
        return "RETRO"
    low = raw.lower()
    tokens = re.findall(r"[a-z0-9]+", low)
    spaced = " ".join(tokens)
    compact = "".join(tokens)

    # 1. Whole-token canonical match (handles "NES", "GBA", "GB", "Nitendo GBA", etc.)
    for tok in tokens:
        if tok in _TOKEN_SYSTEM_MAP:
            return _TOKEN_SYSTEM_MAP[tok]

    # 2. Longest-first muOS system phrase match ("Game Boy Advance", "Sony PlayStation", etc.)
    for phrase, sys_name in _PHRASE_ALIASES:
        phrase_compact = phrase.replace(" ", "")
        if phrase in spaced or phrase_compact in compact:
            return sys_name

    # 3. RetroArch libretro core substring match (longer keys first)
    for key in sorted(CORE_TO_SYSTEM.keys(), key=len, reverse=True):
        if key in low:
            return CORE_TO_SYSTEM[key]

    # 4. Special handling for generic Nintendo folder
    if "nintendo" in compact or "nitendo" in compact:
        return "NES"

    # 5. Last resort: keep complete cleaned name instead of mid-word truncation
    cleaned = re.sub(r"[_/\\-]+", " ", raw).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:24].upper() or "RETRO"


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
                raw_stem = re.sub(r"\.state\d*$", "", Path(file_path.name).stem, flags=re.IGNORECASE)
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
                        file_stem=raw_stem,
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
    low_path = raw_path.replace("\\", "/").lower()

    if "port" in runtime or "port" in core.lower() or "port" in sys_raw.lower() or "/ports/" in low_path:
        return "PORTMASTER"
    if sys_raw:
        return infer_system_from_core(sys_raw)
    if core:
        return infer_system_from_core(core)
    if raw_path:
        parts = [p for p in Path(raw_path.replace("\\", "/")).parts if p not in ("/", "\\")]
        for i, p in enumerate(parts):
            if p.lower() in ("roms", "rom") and i + 1 < len(parts) - 1:
                return infer_system_from_core(parts[i + 1])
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
        rom_stem = Path(raw_path).stem if raw_path else clean_name
        rom_path_obj: Optional[Path] = Path(raw_path) if raw_path else None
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
                rom_path=rom_path_obj,
                rom_stem=rom_stem,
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
                    if existing.rom_path is None and entry.rom_path is not None:
                        existing.rom_path = entry.rom_path
                    if not existing.rom_stem and entry.rom_stem:
                        existing.rom_stem = entry.rom_stem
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
                rom_stem=save.file_stem or save.game_name,
            )
            by_id[save.game_id] = entry
        else:
            if save.mtime > entry.last_played:
                entry.last_played = save.mtime
            if entry.latest_save is None or save.mtime > entry.latest_save.mtime:
                entry.latest_save = save
            if not entry.rom_stem and save.file_stem:
                entry.rom_stem = save.file_stem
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


ROM_EXTENSIONS = {
    ".gba", ".gbc", ".gb", ".sfc", ".smc", ".nes", ".fds", ".unf",
    ".n64", ".z64", ".v64", ".nds", ".3ds", ".cci", ".cia",
    ".iso", ".cue", ".bin", ".pbp", ".chd", ".cso", ".rvz", ".gcm", ".m3u",
    ".md", ".smd", ".gen", ".32x", ".sms", ".gg", ".cdi", ".gdi",
    ".pce", ".ngp", ".ngc", ".ws", ".wsc", ".vb",
    ".a26", ".a52", ".a78", ".atr", ".xex", ".lnx",
    ".d64", ".prg", ".adf", ".msx", ".rom", ".mx1", ".mx2", ".col", ".int",
    ".zip", ".7z", ".p8",
}

_ROM_SYS_DIR_HINTS: Dict[str, List[str]] = {
    "GBA": ["GBA", "Nintendo GBA", "Nintendo Game Boy Advance", "Game Boy Advance", "Nitendo GBA"],
    "GBC": ["GBC", "Nintendo GBC", "Nintendo Game Boy Color", "Game Boy Color"],
    "GB": ["GB", "Nintendo GB", "Nintendo Game Boy", "Game Boy"],
    "SNES": ["SNES", "SFC", "Super Nintendo", "Super Famicom", "Nintendo SNES - SFC"],
    "NES": ["NES", "FC", "Famicom", "Nintendo Entertainment System", "Nintendo NES - Famicom"],
    "N64": ["N64", "Nintendo N64", "Nintendo 64"],
    "NDS": ["NDS", "Nintendo DS", "Nintendo NDS"],
    "3DS": ["3DS", "Nintendo 3DS"],
    "GC": ["GC", "GameCube", "Nintendo GameCube"],
    "PS1": ["PS1", "PSX", "Sony PlayStation", "PlayStation"],
    "PS2": ["PS2", "Sony PlayStation 2", "PlayStation 2"],
    "PSP": ["PSP", "Sony PlayStation Portable", "PlayStation Portable"],
    "MD": ["MD", "GENESIS", "Genesis", "Mega Drive", "Sega Mega Drive - Genesis"],
    "SMS": ["SMS", "Master System", "Sega Master System"],
    "GG": ["GG", "Game Gear", "Sega Game Gear"],
    "SEGACD": ["SEGACD", "Sega CD", "Sega Mega-CD - Sega CD"],
    "SATURN": ["SATURN", "Sega Saturn", "Saturn"],
    "DC": ["DC", "Dreamcast", "Sega Dreamcast"],
    "ARCADE": ["ARCADE", "Arcade", "MAME", "FBNeo", "FBNeo - Arcade Games"],
    "NEOGEO": ["NEOGEO", "Neo Geo", "SNK Neo Geo"],
    "PCE": ["PCE", "PC Engine", "NEC PC Engine", "TurboGrafx"],
    "NGP": ["NGP", "Neo Geo Pocket"],
    "WS": ["WS", "WonderSwan"],
}


def _slug_compact(name: str) -> str:
    stripped = re.sub(r"\s*[\(\[].*?[\)\]]", "", name)
    return re.sub(r"[^a-z0-9]+", "", stripped.lower())


def _iter_rom_sys_dirs(paths: ChroniclePaths, target_system: Optional[str] = None) -> List[Path]:
    roots = [paths.sd1_root] + ([paths.sd2_root] if paths.sd2_root else [])
    dirs: List[Path] = []
    seen: set[Path] = set()
    sys_upper = target_system.upper() if target_system else None
    hints = _ROM_SYS_DIR_HINTS.get(sys_upper, [sys_upper]) if sys_upper else []

    for root in roots:
        # 1. Explicit hints under ROMs/Roms/roms first for fast direct hits
        if sys_upper:
            for rom_base_name in ("ROMS", "Roms", "roms"):
                rom_base = root / rom_base_name
                if not rom_base.is_dir():
                    continue
                for hint in hints:
                    cand = rom_base / hint
                    if cand.is_dir():
                        res = cand.resolve()
                        if res not in seen:
                            seen.add(res)
                            dirs.append(cand)
        # 2. Scan all system folders under ROMS/Roms/roms (catches custom names like "Nitendo GBA")
        for rom_base_name in ("ROMS", "Roms", "roms"):
            rom_base = root / rom_base_name
            if not rom_base.is_dir():
                continue
            try:
                for child in sorted(rom_base.iterdir()):
                    if not child.is_dir() or child.name.startswith("."):
                        continue
                    low = child.name.lower()
                    if low in ("ports", "portmaster", "external - ports", "apps", "applications"):
                        continue
                    if sys_upper and infer_system_from_core(child.name).upper() != sys_upper:
                        continue
                    res = child.resolve()
                    if res not in seen:
                        seen.add(res)
                        dirs.append(child)
            except OSError:
                continue
    return dirs


def find_rom_for_entry(paths: ChroniclePaths, entry: ActivityEntry) -> Optional[Path]:
    """Locate the ROM file on SD1/SD2 corresponding to an emulated ActivityEntry."""
    if entry.is_portmaster or entry.system == "PORTMASTER":
        return None

    # 1. Exact path from muOS activity tracker (also translate /mnt/mmc or /mnt/sdcard if custom root)
    if entry.rom_path is not None:
        if entry.rom_path.is_file() and entry.rom_path.suffix.lower() in ROM_EXTENSIONS:
            return entry.rom_path
        raw_posix = str(entry.rom_path).replace("\\", "/")
        for prefix, root in (("/mnt/mmc/", paths.sd1_root), ("/mnt/sdcard/", paths.sd2_root or paths.sd1_root)):
            if raw_posix.startswith(prefix):
                cand = root / raw_posix[len(prefix):]
                if cand.is_file() and cand.suffix.lower() in ROM_EXTENSIONS:
                    return cand

    wanted_raw = {s.lower() for s in (entry.rom_stem, entry.game_name) if s}
    wanted_slug = _slug_compact(entry.game_name)
    best_partial: Optional[Path] = None

    for sys_dir in _iter_rom_sys_dirs(paths, target_system=entry.system):
        try:
            candidates = list(sys_dir.rglob("*"))
        except OSError:
            continue
        for f in candidates:
            if not f.is_file() or f.suffix.lower() not in ROM_EXTENSIONS:
                continue
            if f.stem.lower() in wanted_raw:
                return f
            f_slug = _slug_compact(f.stem)
            if f_slug == wanted_slug and wanted_slug:
                return f
            if best_partial is None and len(wanted_slug) >= 5 and f_slug:
                if f_slug.startswith(wanted_slug) or wanted_slug.startswith(f_slug):
                    best_partial = f
    return best_partial


def discover_all_roms(paths: ChroniclePaths) -> List[Tuple[Path, str, str]]:
    """Discover all emulated ROM files across SD1/SD2 as ``(rom_path, game_name, system)``."""
    found: List[Tuple[Path, str, str]] = []
    seen: set[Path] = set()
    for sys_dir in _iter_rom_sys_dirs(paths, target_system=None):
        sys_code = infer_system_from_core(sys_dir.name)
        if sys_code == "PORTMASTER":
            continue
        try:
            files = sorted(sys_dir.rglob("*"))
        except OSError:
            continue
        for f in files:
            if not f.is_file() or f.suffix.lower() not in ROM_EXTENSIONS:
                continue
            res = f.resolve()
            if res in seen:
                continue
            seen.add(res)
            found.append((f, clean_game_title(f.name), sys_code))
    return found
