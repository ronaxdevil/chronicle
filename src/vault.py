"""Local Save Historian: versioned backup vault & safe restore for RetroArch and PortMaster."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from .config import ChroniclePaths
from .portmaster import bundle_portmaster_save, restore_portmaster_bundle
from .scanner import SaveItem


@dataclass
class VaultVersion:
    game_id: str
    game_name: str
    system: str
    is_portmaster: bool
    timestamp: float
    created_label: str
    archive_path: Path
    original_path: Path
    size_bytes: int
    sha256: str


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class LocalVault:
    def __init__(self, paths: ChroniclePaths, max_versions: int = 3) -> None:
        self.paths = paths
        self.max_versions = max(1, int(max_versions))
        self.retroarch_dir = paths.vault_dir / "retroarch"
        self.portmaster_dir = paths.vault_dir / "portmaster"

    def _game_vault_dir(self, game_id: str, is_portmaster: bool) -> Path:
        base = self.portmaster_dir if is_portmaster else self.retroarch_dir
        return base / game_id

    def backup_save(self, item: SaveItem) -> VaultVersion:
        """Create a timestamped local vault snapshot and prune older versions beyond max_versions."""
        now = time.time()
        stamp = f"{datetime.fromtimestamp(now).strftime('%Y%m%d_%H%M%S')}_{int((now % 1) * 1000):03d}"
        target_dir = self._game_vault_dir(item.game_id, item.is_portmaster)
        target_dir.mkdir(parents=True, exist_ok=True)

        if item.is_portmaster:
            archive_name = f"{stamp}_{item.game_id}.tar.gz"
            archive_path = target_dir / archive_name
            bundle_portmaster_save(item, archive_path)
        else:
            ext = item.path.suffix or ".sav"
            archive_name = f"{stamp}_{item.path.stem}{ext}"
            archive_path = target_dir / archive_name
            shutil.copy2(item.path, archive_path)

        size_bytes = archive_path.stat().st_size
        digest = _sha256_file(archive_path)

        version = VaultVersion(
            game_id=item.game_id,
            game_name=item.game_name,
            system=item.system,
            is_portmaster=item.is_portmaster,
            timestamp=now,
            created_label=datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
            archive_path=archive_path,
            original_path=item.path,
            size_bytes=size_bytes,
            sha256=digest,
        )

        meta_path = archive_path.with_suffix(archive_path.suffix + ".meta.json")
        meta_payload = {
            "game_id": version.game_id,
            "game_name": version.game_name,
            "system": version.system,
            "is_portmaster": version.is_portmaster,
            "timestamp": version.timestamp,
            "created_label": version.created_label,
            "archive_name": archive_path.name,
            "original_path": str(item.path),
            "size_bytes": size_bytes,
            "sha256": digest,
        }
        meta_path.write_text(json.dumps(meta_payload, indent=2), encoding="utf-8")

        self._prune_versions(target_dir)
        return version

    def _prune_versions(self, game_dir: Path) -> None:
        versions = self._read_dir_versions(game_dir)
        if len(versions) <= self.max_versions:
            return
        for stale in versions[self.max_versions:]:
            try:
                if stale.archive_path.exists():
                    stale.archive_path.unlink()
                meta = stale.archive_path.with_suffix(stale.archive_path.suffix + ".meta.json")
                if meta.exists():
                    meta.unlink()
            except OSError:
                pass

    def _read_dir_versions(self, game_dir: Path) -> List[VaultVersion]:
        if not game_dir.is_dir():
            return []
        versions: List[VaultVersion] = []
        for meta_path in game_dir.glob("*.meta.json"):
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
                archive_path = game_dir / data["archive_name"]
                if not archive_path.is_file():
                    continue
                versions.append(
                    VaultVersion(
                        game_id=str(data["game_id"]),
                        game_name=str(data["game_name"]),
                        system=str(data["system"]),
                        is_portmaster=bool(data.get("is_portmaster", False)),
                        timestamp=float(data.get("timestamp", archive_path.stat().st_mtime)),
                        created_label=str(data.get("created_label", "")),
                        archive_path=archive_path,
                        original_path=Path(str(data["original_path"])),
                        size_bytes=int(data.get("size_bytes", archive_path.stat().st_size)),
                        sha256=str(data.get("sha256", "")),
                    )
                )
            except (OSError, KeyError, json.JSONDecodeError):
                continue
        versions.sort(key=lambda v: v.timestamp, reverse=True)
        return versions

    def list_versions(self, game_id: str, is_portmaster: bool = False) -> List[VaultVersion]:
        return self._read_dir_versions(self._game_vault_dir(game_id, is_portmaster))

    def restore_version(self, version: VaultVersion, destination_override: Optional[Path] = None) -> Path:
        """Restore a saved snapshot back to its active location."""
        target = destination_override or version.original_path
        if version.is_portmaster:
            restore_portmaster_bundle(version.archive_path, target)
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(version.archive_path, target)
        return target

    def count_backups(self) -> Tuple[int, int]:
        """Return (retroarch_backup_count, portmaster_backup_count)."""
        ra = 0
        pm = 0
        if self.retroarch_dir.is_dir():
            for d in self.retroarch_dir.iterdir():
                if d.is_dir():
                    ra += len(self._read_dir_versions(d))
        if self.portmaster_dir.is_dir():
            for d in self.portmaster_dir.iterdir():
                if d.is_dir():
                    pm += len(self._read_dir_versions(d))
        return ra, pm
