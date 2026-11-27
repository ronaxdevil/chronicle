"""On-demand rclone cloud sync wrapper with auto-remote detection, conflict protection, and offline queue."""

from __future__ import annotations

import configparser
import json
import socket
import subprocess
import time
import urllib.parse
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import ChroniclePaths
from .portmaster import bundle_portmaster_save
from .scanner import SaveItem, format_time_ago


@dataclass
class ConflictReport:
    status: str  # "in_sync", "push_safe", "pull_safe", "conflict", "no_remote"
    local_mtime: float
    cloud_mtime: Optional[float]
    message: str


@dataclass
class PendingSyncItem:
    game_id: str
    game_name: str
    system: str
    is_portmaster: bool
    local_path: str
    mtime: float
    size_bytes: int
    queued_at: float


def check_conflict(
    local_mtime: float,
    cloud_mtime: Optional[float],
    last_synced_mtime: Optional[float] = None,
    tolerance_seconds: float = 5.0,
) -> ConflictReport:
    """Compare local vs. cloud timestamps to prevent accidental save overwrites."""
    if cloud_mtime is None or cloud_mtime <= 0:
        return ConflictReport(
            status="push_safe",
            local_mtime=local_mtime,
            cloud_mtime=None,
            message=f"Local: {format_time_ago(local_mtime)} | Cloud: none (safe to push)",
        )

    diff = local_mtime - cloud_mtime
    if abs(diff) <= tolerance_seconds:
        return ConflictReport(
            status="in_sync",
            local_mtime=local_mtime,
            cloud_mtime=cloud_mtime,
            message="Local and Cloud are in sync",
        )

    # Both changed independently since last sync -> true conflict
    if (
        last_synced_mtime is not None
        and local_mtime > last_synced_mtime + tolerance_seconds
        and cloud_mtime > last_synced_mtime + tolerance_seconds
    ):
        return ConflictReport(
            status="conflict",
            local_mtime=local_mtime,
            cloud_mtime=cloud_mtime,
            message=f"Conflict! Local: {format_time_ago(local_mtime)} vs Cloud: {format_time_ago(cloud_mtime)}",
        )

    if diff > 0:
        return ConflictReport(
            status="push_safe",
            local_mtime=local_mtime,
            cloud_mtime=cloud_mtime,
            message=f"Local newer ({format_time_ago(local_mtime)}) vs Cloud ({format_time_ago(cloud_mtime)})",
        )

    return ConflictReport(
        status="pull_safe",
        local_mtime=local_mtime,
        cloud_mtime=cloud_mtime,
        message=f"Cloud newer ({format_time_ago(cloud_mtime)}) vs Local ({format_time_ago(local_mtime)})",
    )


def is_online(host: str = "1.1.1.1", port: int = 53, timeout: float = 1.5) -> bool:
    """Quick non-blocking check for internet or LAN endpoint connectivity before running rclone."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _remote_endpoint_reachable(rclone_conf: Path, remote_name: str) -> bool:
    """Allow local-LAN WebDAV/S3 remotes to sync even without outbound internet."""
    if not rclone_conf.is_file():
        return False
    cp = configparser.ConfigParser()
    try:
        cp.read(rclone_conf, encoding="utf-8")
    except configparser.Error:
        return False
    sec = remote_name.rstrip(":")
    if not cp.has_section(sec):
        return False
    for key in ("url", "endpoint"):
        val = cp.get(sec, key, fallback="").strip()
        if not val:
            continue
        parsed = urllib.parse.urlparse(val if "://" in val else f"https://{val}")
        if parsed.hostname:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if is_online(parsed.hostname, port, timeout=1.5):
                return True
    return False


class CloudSyncManager:
    def __init__(self, paths: ChroniclePaths, cloud_root: str = "Chronicle_Backup") -> None:
        self.paths = paths
        self.cloud_root = cloud_root.strip("/")
        self.last_sync_ts: float = 0.0
        self._queue: Dict[str, PendingSyncItem] = {}
        self._load_queue()

    def _load_queue(self) -> None:
        self._queue.clear()
        if not self.paths.sync_queue_file.is_file():
            return
        try:
            raw = json.loads(self.paths.sync_queue_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.last_sync_ts = float(raw.get("last_sync_ts", 0.0))
                for gid, item in (raw.get("pending") or {}).items():
                    self._queue[gid] = PendingSyncItem(**item)
        except (OSError, json.JSONDecodeError, TypeError):
            pass

    def _save_queue(self) -> None:
        self.paths.sync_queue_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "last_sync_ts": self.last_sync_ts,
            "pending": {gid: asdict(item) for gid, item in self._queue.items()},
        }
        tmp = self.paths.sync_queue_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.paths.sync_queue_file)

    def pending_items(self) -> List[PendingSyncItem]:
        return list(self._queue.values())

    def pending_total_bytes(self) -> int:
        return sum(i.size_bytes for i in self._queue.values())

    def queue_save(self, item: SaveItem) -> None:
        self._queue[item.game_id] = PendingSyncItem(
            game_id=item.game_id,
            game_name=item.game_name,
            system=item.system,
            is_portmaster=item.is_portmaster,
            local_path=str(item.path),
            mtime=item.mtime,
            size_bytes=item.size_bytes,
            queued_at=time.time(),
        )
        self._save_queue()

    def clear_from_queue(self, game_id: str) -> None:
        if game_id in self._queue:
            del self._queue[game_id]
            self._save_queue()

    def _run_rclone(self, args: List[str], timeout: int = 60) -> Tuple[int, str, str]:
        if not self.paths.rclone_bin:
            return 127, "", "rclone binary not found (run bin/fetch_rclone.sh)"
        cmd = [str(self.paths.rclone_bin), "--config", str(self.paths.rclone_conf)] + args
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            return proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            return 124, "", "rclone command timed out"
        except OSError as exc:
            return 1, "", str(exc)

    def detect_remotes(self) -> List[str]:
        """Auto-detect configured remotes via `rclone listremotes` (never hardcode remote name)."""
        if not self.paths.rclone_conf.is_file():
            return []
        if self.paths.rclone_bin:
            code, stdout, _ = self._run_rclone(["listremotes"], timeout=10)
            if code == 0:
                return [line.strip() for line in stdout.splitlines() if line.strip().endswith(":")]
        # Fallback INI parser when rclone binary is not installed (e.g. desktop --dev preview)
        remotes: List[str] = []
        try:
            for line in self.paths.rclone_conf.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s.startswith("[") and s.endswith("]") and len(s) > 2:
                    remotes.append(f"{s[1:-1]}:")
        except OSError:
            pass
        return remotes

    def active_remote(self, preferred: str = "") -> Optional[str]:
        remotes = self.detect_remotes()
        if not remotes:
            return None
        if preferred:
            norm = preferred if preferred.endswith(":") else f"{preferred}:"
            if norm in remotes:
                return norm
        return remotes[0]

    def verify_remote(self, remote: str) -> Tuple[bool, str]:
        if self.paths.dev_mode and not self.paths.rclone_bin:
            return True, f"Simulated connection OK ({remote})"
        code, _, stderr = self._run_rclone(["lsd", remote, "--max-depth", "1"], timeout=20)
        if code == 0:
            return True, f"Connected to {remote}"
        return False, stderr.strip() or f"Failed to list {remote}"

    def _remote_subpath(self, remote: str, category: str) -> str:
        r = remote if remote.endswith(":") else f"{remote}:"
        return f"{r}{self.cloud_root}/{category}"

    def _archive_dir(self, remote: str) -> str:
        r = remote if remote.endswith(":") else f"{remote}:"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"{r}{self.cloud_root}/Archive/{stamp}"

    def get_remote_mtime(self, remote: str, remote_rel_path: str) -> Optional[float]:
        """Query cloud modification time for a specific file via `rclone lsjson`."""
        if self.paths.dev_mode and not self.paths.rclone_bin:
            return None
        r = remote if remote.endswith(":") else f"{remote}:"
        target = f"{r}{self.cloud_root}/{remote_rel_path.lstrip('/')}"
        code, stdout, _ = self._run_rclone(["lsjson", target], timeout=15)
        if code != 0 or not stdout.strip():
            return None
        try:
            entries = json.loads(stdout)
            if isinstance(entries, list) and entries:
                mod_str = entries[0].get("ModTime", "")
                if mod_str:
                    dt = datetime.fromisoformat(mod_str.replace("Z", "+00:00"))
                    return dt.timestamp()
        except (json.JSONDecodeError, ValueError):
            pass
        return None

    def push_save(
        self,
        item: SaveItem,
        remote: Optional[str] = None,
        force: bool = False,
        online_override: Optional[bool] = None,
    ) -> Tuple[bool, str]:
        """Push a RetroArch save or bundled PortMaster archive to cloud with versioned --backup-dir."""
        resolved_remote = remote or self.active_remote()
        if not resolved_remote:
            self.queue_save(item)
            return False, "No cloud remote configured (queued offline)"

        if online_override is not None:
            online = online_override
        else:
            online = is_online() or _remote_endpoint_reachable(self.paths.rclone_conf, resolved_remote)
        if not online and not self.paths.dev_mode:
            self.queue_save(item)
            return False, "Offline — queued for sync"

        staging_file = item.path
        category = "RetroArch"
        if item.is_portmaster:
            category = "PortMaster"
            staging_dir = self.paths.vault_dir / "_cloud_stage"
            staging_dir.mkdir(parents=True, exist_ok=True)
            staging_file = staging_dir / f"{item.game_id}.tar.gz"
            bundle_portmaster_save(item, staging_file)

        if self.paths.dev_mode and not self.paths.rclone_bin:
            self.last_sync_ts = time.time()
            self.clear_from_queue(item.game_id)
            self._save_queue()
            return True, f"[DEV] Pushed {item.game_name} to {resolved_remote}{self.cloud_root}/{category}/"

        if not force:
            rel_remote = f"{category}/{item.system}/{staging_file.name}"
            remote_mtime = self.get_remote_mtime(resolved_remote, rel_remote)
            report = check_conflict(item.mtime, remote_mtime)
            if report.status == "pull_safe":
                return False, f"Cloud save is newer ({report.message}). Use force push or pull."

        dest = f"{self._remote_subpath(resolved_remote, category)}/{item.system}"
        args = [
            "copy",
            str(staging_file),
            dest,
            "--backup-dir",
            self._archive_dir(resolved_remote),
        ]
        code, _, stderr = self._run_rclone(args, timeout=90)
        if code == 0:
            self.last_sync_ts = time.time()
            self.clear_from_queue(item.game_id)
            self._save_queue()
            return True, f"Synced {item.game_name} to {resolved_remote}"

        self.queue_save(item)
        return False, stderr.strip() or "Sync failed — queued offline"

    def push_journal(self, remote: Optional[str] = None) -> Tuple[bool, str]:
        resolved_remote = remote or self.active_remote()
        if not resolved_remote:
            return False, "No cloud remote configured"
        if not self.paths.journal_file.is_file():
            return False, "No journal.json to sync"
        if self.paths.dev_mode and not self.paths.rclone_bin:
            self.last_sync_ts = time.time()
            self._save_queue()
            return True, f"[DEV] Synced journal.json to {resolved_remote}{self.cloud_root}/Journal/"

        dest = self._remote_subpath(resolved_remote, "Journal")
        code, _, stderr = self._run_rclone(
            ["copy", str(self.paths.journal_file), dest, "--backup-dir", self._archive_dir(resolved_remote)],
            timeout=45,
        )
        if code == 0:
            self.last_sync_ts = time.time()
            self._save_queue()
            return True, "Synced journal.json"
        return False, stderr.strip() or "Journal sync failed"

    def pull_save(self, item: SaveItem, remote: Optional[str] = None) -> Tuple[bool, str]:
        resolved_remote = remote or self.active_remote()
        if not resolved_remote:
            return False, "No cloud remote configured"
        if self.paths.dev_mode and not self.paths.rclone_bin:
            return True, f"[DEV] Pulled {item.game_name} from {resolved_remote}"

        category = "PortMaster" if item.is_portmaster else "RetroArch"
        filename = f"{item.game_id}.tar.gz" if item.is_portmaster else item.path.name
        src = f"{self._remote_subpath(resolved_remote, category)}/{item.system}/{filename}"
        dest_dir = (self.paths.vault_dir / "_cloud_pull") if item.is_portmaster else item.path.parent
        dest_dir.mkdir(parents=True, exist_ok=True)
        code, _, stderr = self._run_rclone(["copy", src, str(dest_dir)], timeout=90)
        if code != 0:
            return False, stderr.strip() or "Pull failed"
        if item.is_portmaster:
            from .portmaster import restore_portmaster_bundle
            pulled = dest_dir / filename
            if pulled.is_file():
                restore_portmaster_bundle(pulled, item.path)
        return True, f"Pulled {item.game_name} from {resolved_remote}"

    def sync_all_pending(self, all_saves: List[SaveItem], remote: Optional[str] = None) -> Tuple[int, int, str]:
        """Batch-upload all pending saves plus journal.json. Returns (ok_count, fail_count, summary)."""
        save_map = {s.game_id: s for s in all_saves}
        targets = [save_map[gid] for gid in list(self._queue.keys()) if gid in save_map]
        if not targets:
            targets = all_saves[:5]

        ok = 0
        fail = 0
        for item in targets:
            success, _ = self.push_save(item, remote=remote)
            if success:
                ok += 1
            else:
                fail += 1
        self.push_journal(remote=remote)
        return ok, fail, f"Synced {ok} save(s)" + (f", {fail} pending" if fail else "")
