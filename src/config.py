"""Dynamic muOS path detection, settings management, and --dev simulation bootstrap."""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class ChroniclePaths:
    app_dir: Path
    sd1_root: Path
    sd2_root: Optional[Path]
    config_dir: Path
    bin_dir: Path
    assets_dir: Path
    save_file_dirs: List[Path]
    save_state_dirs: List[Path]
    activity_dirs: List[Path]
    portmaster_dirs: List[Path]
    vault_dir: Path
    screenshot_dir: Path
    journal_file: Path
    settings_file: Path
    rclone_conf: Path
    sync_queue_file: Path
    portmaster_registry: Path
    rclone_bin: Optional[Path]
    dev_mode: bool = False
    # Derived convenience: catalogue roots for box art lookup
    catalogue_dirs: List[Path] = field(default_factory=list)


DEFAULT_SETTINGS: Dict[str, Any] = {
    "remote_name": "",
    "cloud_root": "Chronicle_Backup",
    "max_local_versions": 3,
    "web_setup_port": 8080,
    "auto_scan_on_start": True,
    "theme_variant": "dark",
    "portmaster_boxart_size": [320, 240],
    "auto_sync_portmaster_art": True,
}


def _is_mounted_dir(path: Path) -> bool:
    if not path.is_dir():
        return False
    try:
        return any(path.iterdir())
    except OSError:
        return False


def _detect_rclone_binary(bin_dir: Path) -> Optional[Path]:
    # Only prefer a native executable for the current host OS (Linux ARM64 ELF on muOS)
    if os.name == "nt":
        win_bundled = bin_dir / "rclone.exe"
        if win_bundled.is_file():
            return win_bundled
        system_bin = shutil.which("rclone")
        return Path(system_bin) if system_bin else None

    bundled = bin_dir / "rclone"
    if bundled.is_file():
        return bundled
    system_bin = shutil.which("rclone")
    if system_bin:
        return Path(system_bin)
    return None


def _seed_dev_boxart(sd1: Path, sd2: Path) -> None:
    """Seed sample RetroArch catalogue box art & PortMaster cover/screenshot for --dev preview."""
    import struct
    import zlib

    def _seed_png(out_p: Path, w: int, h: int, c1: tuple, c2: tuple) -> None:
        if out_p.exists():
            return
        out_p.parent.mkdir(parents=True, exist_ok=True)
        rows = bytearray()
        for py in range(h):
            rows.append(0)
            t = py / max(1, h - 1)
            r = int(c1[0] * (1 - t) + c2[0] * t)
            g = int(c1[1] * (1 - t) + c2[1] * t)
            b = int(c1[2] * (1 - t) + c2[2] * t)
            rows.extend(bytes((r, g, b, 255)) * w)

        def _chk(tag: bytes, payload: bytes) -> bytes:
            return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

        ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
        idat = zlib.compress(bytes(rows), level=3)
        out_p.write_bytes(b"\x89PNG\r\n\x1a\n" + _chk(b"IHDR", ihdr) + _chk(b"IDAT", idat) + _chk(b"IEND", b""))

    _seed_png(
        sd1 / "MUOS" / "info" / "catalogue" / "Nintendo Game Boy Advance" / "box" / "Pokemon - Emerald Version.png",
        96, 96, (16, 145, 75), (8, 64, 38),
    )
    _seed_png(
        sd1 / "MUOS" / "info" / "catalogue" / "Super Nintendo" / "box" / "Chrono Trigger.png",
        96, 128, (37, 99, 235), (17, 24, 39),
    )
    _seed_png(sd2 / "ports" / "stardewvalley" / "cover.png", 120, 160, (217, 119, 6), (80, 45, 12))
    _seed_png(sd2 / "ports" / "celeste" / "screenshot.png", 640, 480, (56, 189, 248), (190, 24, 93))


def _seed_dev_roms(sd1: Path, sd2: Path) -> None:
    """Seed small dummy ROM files in dev sandbox for ROM cloud backup testing."""
    sample_roms = [
        (sd1 / "ROMS" / "GBA" / "Pokemon - Emerald Version.gba", b"GBA_MOCK_ROM_EMERALD" * 256),
        (sd1 / "ROMS" / "SNES" / "Chrono Trigger.sfc", b"SNES_MOCK_ROM_CHRONO" * 256),
        (sd2 / "ROMS" / "PS1" / "Final Fantasy VII.chd", b"PS1_MOCK_CHD_FF7" * 512),
    ]
    for p, data in sample_roms:
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)


def _bootstrap_dev_sandbox(sandbox_root: Path) -> None:
    """Create realistic mock muOS SD1/SD2 layout for desktop --dev testing."""
    sd1 = sandbox_root / "sd1"
    sd2 = sandbox_root / "sd2"
    if (sd1 / "MUOS" / "save" / "file").exists() and (sd2 / "ports" / "stardewvalley").exists():
        _seed_dev_boxart(sd1, sd2)
        _seed_dev_roms(sd1, sd2)
        return

    now = time.time()

    # RetroArch saves & states
    ra_saves = [
        (sd1 / "MUOS/save/file/mGBA/Pokemon - Emerald Version.srm", b"EMERALD_SAVE_DATA_V1" * 120, now - 120),
        (sd1 / "MUOS/save/file/Snes9x/Chrono Trigger.srm", b"CHRONO_TRIGGER_SRM" * 96, now - 7200),
        (sd1 / "MUOS/save/file/Snes9x/Super Metroid.srm", b"SUPER_METROID_SRM" * 64, now - 86400 * 2),
        (sd1 / "MUOS/save/file/mGBA/Castlevania - Aria of Sorrow.sav", b"ARIA_OF_SORROW_SAV" * 80, now - 86400 * 5),
        (sd1 / "MUOS/save/file/PCSX-ReARMed/Final Fantasy VII.srm", b"FF7_MEMCARD_DATA" * 200, now - 86400 * 7),
        (sd1 / "MUOS/save/state/mGBA/Pokemon - Emerald Version.state0", b"EMERALD_STATE0" * 512, now - 180),
        (sd1 / "MUOS/save/state/Snes9x/Chrono Trigger.state0", b"CHRONO_STATE0" * 420, now - 7100),
    ]
    for path, content, mtime in ra_saves:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        os.utime(path, (mtime, mtime))

    # PortMaster games on SD2 (multi-file folders + launch scripts)
    ports_meta = [
        ("stardewvalley", "Stardew Valley.sh", "savedata/Saves/Farmer_12345/Farmer_12345", b"<SaveGame><player>Farmer</player><day>14</day></SaveGame>" * 40, now - 900),
        ("stardewvalley", "Stardew Valley.sh", "savedata/Saves/Farmer_12345/SaveGameInfo", b"<Farmer><name>Farmer</name><season>summer</season></Farmer>" * 12, now - 900),
        ("celeste", "Celeste.sh", "savedata/0.celeste", b"<SaveData><Deaths>412</Deaths><Strawberries>87</Strawberries></SaveData>" * 20, now - 14400),
        ("celeste", "Celeste.sh", "savedata/settings.celeste", b"<Settings><Fullscreen>true</Fullscreen></Settings>", now - 14400),
        ("balatro", "Balatro.sh", "savedata/profile.jkr", b"BALATRO_PROFILE_DATA" * 60, now - 43200),
        ("shovelknight", "Shovel Knight.sh", "savedata/profile.bin", b"SHOVEL_KNIGHT_SAVE" * 45, now - 86400 * 3),
    ]
    for port_slug, launch_script, rel_save, content, mtime in ports_meta:
        script_path = sd2 / "Roms" / "PORTS" / launch_script
        script_path.parent.mkdir(parents=True, exist_ok=True)
        if not script_path.exists():
            script_path.write_text(f"#!/bin/sh\n# PortMaster launch script for {port_slug}\n", encoding="utf-8")
        save_path = sd2 / "ports" / port_slug / rel_save
        save_path.parent.mkdir(parents=True, exist_ok=True)
        save_path.write_bytes(content)
        os.utime(save_path, (mtime, mtime))

    # Mock muOS activity logs
    activity_dir = sd1 / "MUOS" / "info" / "activity"
    activity_dir.mkdir(parents=True, exist_ok=True)
    activity_records = [
        {
            "name": "Pokemon - Emerald Version",
            "system": "GBA",
            "last_played": int(now - 120),
            "total_time": 24 * 3600 + 12 * 60,
            "last_session": 72 * 60,
            "launch_count": 19,
        },
        {
            "name": "Stardew Valley",
            "system": "PORTMASTER",
            "last_played": int(now - 900),
            "total_time": 18 * 3600 + 40 * 60,
            "last_session": 55 * 60,
            "launch_count": 14,
        },
        {
            "name": "Chrono Trigger",
            "system": "SNES",
            "last_played": int(now - 7200),
            "total_time": 15 * 3600 + 30 * 60,
            "last_session": 90 * 60,
            "launch_count": 11,
        },
        {
            "name": "Celeste",
            "system": "PORTMASTER",
            "last_played": int(now - 14400),
            "total_time": 9 * 3600 + 15 * 60,
            "last_session": 42 * 60,
            "launch_count": 8,
        },
        {
            "name": "Balatro",
            "system": "PORTMASTER",
            "last_played": int(now - 43200),
            "total_time": 12 * 3600 + 5 * 60,
            "last_session": 65 * 60,
            "launch_count": 16,
        },
        {
            "name": "Super Metroid",
            "system": "SNES",
            "last_played": int(now - 86400 * 2),
            "total_time": 7 * 3600 + 50 * 60,
            "last_session": 48 * 60,
            "launch_count": 6,
        },
        {
            "name": "Shovel Knight",
            "system": "PORTMASTER",
            "last_played": int(now - 86400 * 3),
            "total_time": 6 * 3600 + 20 * 60,
            "last_session": 35 * 60,
            "launch_count": 5,
        },
    ]
    (activity_dir / "playtime_data.json").write_text(
        json.dumps(activity_records, indent=2), encoding="utf-8"
    )

    # Ensure backup & screenshot dirs exist
    (sd2 / "MUOS" / "backup" / "Chronicle").mkdir(parents=True, exist_ok=True)
    (sd1 / "MUOS" / "screenshot").mkdir(parents=True, exist_ok=True)

    _seed_dev_boxart(sd1, sd2)
    _seed_dev_roms(sd1, sd2)


def detect_paths(app_dir: Optional[Path] = None, dev_mode: bool = False) -> ChroniclePaths:
    """Dynamically detect SD1/SD2 and muOS paths without hardcoding."""
    resolved_app = Path(
        app_dir or os.environ.get("CHRONICLE_APP_DIR") or Path(__file__).resolve().parent.parent
    ).resolve()

    config_dir = resolved_app / "config"
    bin_dir = resolved_app / "bin"
    assets_dir = resolved_app / "assets"
    config_dir.mkdir(parents=True, exist_ok=True)

    if dev_mode:
        sandbox = resolved_app / "dev_sandbox"
        _bootstrap_dev_sandbox(sandbox)
        sd1_root = sandbox / "sd1"
        sd2_root: Optional[Path] = sandbox / "sd2"
    else:
        sd1_env = os.environ.get("MUOS_SD1") or os.environ.get("SD1_ROOT") or "/mnt/mmc"
        sd2_env = os.environ.get("MUOS_SD2") or os.environ.get("SD2_ROOT") or "/mnt/sdcard"
        sd1_root = Path(sd1_env)
        candidate_sd2 = Path(sd2_env)
        sd2_root = candidate_sd2 if _is_mounted_dir(candidate_sd2) else None

        # Fallback to local sandbox if neither /mnt/mmc nor /mnt/sdcard exists
        if not sd1_root.exists():
            sd1_root = resolved_app / "local_data"
            sd1_root.mkdir(parents=True, exist_ok=True)

    roots = [sd1_root] + ([sd2_root] if sd2_root else [])

    save_file_dirs = [r / "MUOS" / "save" / "file" for r in roots]
    save_state_dirs = [r / "MUOS" / "save" / "state" for r in roots]
    activity_dirs = (
        [r / "MUOS" / "info" / "track" for r in roots]
        + [r / "MUOS" / "info" / "activity" for r in roots]
        + [r / "MUOS" / "info" / "history" for r in roots]
    )

    portmaster_dirs: List[Path] = []
    for r in roots:
        portmaster_dirs.extend([
            r / "ports",
            r / "Roms" / "PORTS",
            r / "ROMS" / "PORTS",
            r / "MUOS" / "PortMaster" / "ports",
        ])

    # Prefer SD2 for local vault backups if mounted, fallback to SD1
    vault_base = sd2_root if (sd2_root and sd2_root.exists()) else sd1_root
    vault_dir = vault_base / "MUOS" / "backup" / "Chronicle"
    screenshot_dir = sd1_root / "MUOS" / "screenshot"

    return ChroniclePaths(
        app_dir=resolved_app,
        sd1_root=sd1_root,
        sd2_root=sd2_root,
        config_dir=config_dir,
        bin_dir=bin_dir,
        assets_dir=assets_dir,
        save_file_dirs=save_file_dirs,
        save_state_dirs=save_state_dirs,
        activity_dirs=activity_dirs,
        portmaster_dirs=portmaster_dirs,
        vault_dir=vault_dir,
        screenshot_dir=screenshot_dir,
        journal_file=config_dir / "journal.json",
        settings_file=config_dir / "settings.json",
        rclone_conf=config_dir / "rclone.conf",
        sync_queue_file=config_dir / "sync_queue.json",
        portmaster_registry=config_dir / "portmaster_paths.json",
        rclone_bin=_detect_rclone_binary(bin_dir),
        dev_mode=dev_mode,
        catalogue_dirs=[r / "MUOS" / "info" / "catalogue" for r in roots],
    )


def load_settings(settings_file: Path) -> Dict[str, Any]:
    data = dict(DEFAULT_SETTINGS)
    if settings_file.is_file():
        try:
            loaded = json.loads(settings_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        except (OSError, json.JSONDecodeError):
            pass
    return data


def save_settings(settings_file: Path, settings: Dict[str, Any]) -> None:
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = settings_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    tmp.replace(settings_file)
