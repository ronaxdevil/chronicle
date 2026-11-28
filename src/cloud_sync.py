"""On-demand rclone cloud sync wrapper with auto-remote detection, conflict protection, and offline queue."""

from __future__ import annotations

import configparser
import json
import re
import socket
import subprocess
import threading
import time
import urllib.parse
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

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


@dataclass
class TransferProgress:
    direction: str  # "upload" | "download"
    game_name: str
    system: str = ""
    stage: str = "Preparing..."
    ratio: float = 0.0
    bytes_done: int = 0
    bytes_total: int = 0
    detail: str = ""
    current_index: int = 1
    total_items: int = 1
    done: bool = False
    ok: bool = True
    cancelled: bool = False


_SIZE_UNITS = {
    "B": 1,
    "K": 1024,
    "KB": 1000,
    "KIB": 1024,
    "M": 1024 ** 2,
    "MB": 1000 ** 2,
    "MIB": 1024 ** 2,
    "G": 1024 ** 3,
    "GB": 1000 ** 3,
    "GIB": 1024 ** 3,
}
_RCLONE_PROG_RE = re.compile(
    r"([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?i?B)\s*/\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?i?B)\s*,\s*(\d{1,3})%(?:,\s*([^,]+))?(?:,\s*ETA\s*([^\s,]+))?",
    re.IGNORECASE,
)


def _parse_size_bytes(num_str: str, unit_str: str) -> int:
    try:
        val = float(num_str)
    except ValueError:
        return 0
    mult = _SIZE_UNITS.get(unit_str.upper(), 1)
    return max(0, int(val * mult))


def parse_rclone_progress_line(line: str) -> Optional[Tuple[float, int, int, str]]:
    """Parse an rclone --stats-one-line output line into (ratio, done_bytes, total_bytes, detail)."""
    m = _RCLONE_PROG_RE.search(line)
    if not m:
        return None
    done_num, done_unit, tot_num, tot_unit, pct_str, speed, eta = m.groups()
    done_b = _parse_size_bytes(done_num, done_unit)
    tot_b = _parse_size_bytes(tot_num, tot_unit)
    pct = max(0, min(100, int(pct_str)))
    ratio = (done_b / tot_b) if tot_b > 0 else (pct / 100.0)
    parts = [f"{done_num} {done_unit} / {tot_num} {tot_unit}"]
    if speed:
        parts.append(speed.strip())
    if eta and eta != "-":
        parts.append(f"ETA {eta.strip()}")
    return max(0.0, min(1.0, ratio)), done_b, tot_b, " • ".join(parts)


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
        self._remotes_cache: List[str] = []
        self._remotes_mtime_ns: Optional[int] = None
        self._remotes_size: Optional[int] = None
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

    def invalidate_remotes_cache(self) -> None:
        """Force the next detect_remotes() call to re-query rclone / re-parse the conf."""
        self._remotes_cache = []
        self._remotes_mtime_ns = None
        self._remotes_size = None

    def detect_remotes(self, force: bool = False) -> List[str]:
        """Auto-detect configured remotes via `rclone listremotes` (cached by rclone.conf stat).

        The result is cached by (mtime_ns, size) so that repeated render-loop calls
        (up to 30/s) never spawn a subprocess — rclone is only invoked when rclone.conf
        actually changes on disk.
        """
        try:
            st = self.paths.rclone_conf.stat()
        except OSError:
            self.invalidate_remotes_cache()
            return []

        if (
            not force
            and self._remotes_mtime_ns == st.st_mtime_ns
            and self._remotes_size == st.st_size
        ):
            return list(self._remotes_cache)

        remotes: List[str] = []
        if self.paths.rclone_bin:
            code, stdout, _ = self._run_rclone(["listremotes"], timeout=10)
            if code == 0:
                remotes = [line.strip() for line in stdout.splitlines() if line.strip().endswith(":")]
                self._remotes_cache = remotes
                self._remotes_mtime_ns = st.st_mtime_ns
                self._remotes_size = st.st_size
                return list(remotes)

        # Fallback INI parser when rclone binary is not installed (e.g. desktop --dev preview)
        try:
            for line in self.paths.rclone_conf.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s.startswith("[") and s.endswith("]") and len(s) > 2:
                    remotes.append(f"{s[1:-1]}:")
        except OSError:
            pass
        self._remotes_cache = remotes
        self._remotes_mtime_ns = st.st_mtime_ns
        self._remotes_size = st.st_size
        return list(remotes)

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

    def _run_rclone_with_progress(
        self,
        args: List[str],
        timeout: int = 90,
        on_progress: Optional[Callable[[float, int, int, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[int, str, str]:
        if not self.paths.rclone_bin:
            return 127, "", "rclone binary not found (run bin/fetch_rclone.sh)"
        cmd = [str(self.paths.rclone_bin), "--config", str(self.paths.rclone_conf)] + args
        if on_progress is not None:
            cmd.extend(["--stats", "0.2s", "--stats-one-line", "--stats-log-level", "NOTICE"])
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            return 1, "", str(exc)

        lines: List[str] = []

        def _reader() -> None:
            assert proc.stdout is not None
            for raw_line in iter(proc.stdout.readline, ""):
                line = raw_line.strip()
                if not line:
                    continue
                lines.append(line)
                if on_progress is not None:
                    parsed = parse_rclone_progress_line(line)
                    if parsed:
                        on_progress(*parsed)

        reader_t = threading.Thread(target=_reader, daemon=True)
        reader_t.start()
        deadline = time.time() + timeout
        cancelled = False
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                proc.terminate()
                break
            if time.time() > deadline:
                proc.terminate()
                reader_t.join(timeout=1.5)
                return 124, "", "rclone command timed out"
            time.sleep(0.05)

        if cancelled:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
            reader_t.join(timeout=1)
            return 130, "", "Transfer cancelled"

        reader_t.join(timeout=2)
        joined = "\n".join(lines)
        return proc.returncode or 0, joined, joined

    def push_rom(
        self,
        rom_path: Path,
        game_name: str,
        system: str,
        remote: Optional[str] = None,
        online_override: Optional[bool] = None,
        progress_cb: Optional[Callable[[TransferProgress], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[bool, str]:
        """Upload a game ROM file to cloud storage under ``<cloud_root>/ROMs/<system>/``."""
        def _emit(
            ratio: float,
            stage: str,
            done_b: int = 0,
            tot_b: int = 0,
            detail: str = "",
            done: bool = False,
            ok: bool = True,
            cancelled: bool = False,
        ) -> None:
            if progress_cb is not None:
                progress_cb(
                    TransferProgress(
                        direction="upload",
                        game_name=game_name,
                        system=system,
                        stage=stage,
                        ratio=max(0.0, min(1.0, ratio)),
                        bytes_done=done_b,
                        bytes_total=tot_b,
                        detail=detail,
                        done=done,
                        ok=ok,
                        cancelled=cancelled,
                    )
                )

        if not rom_path.is_file():
            _emit(1.0, "ROM file not found", done=True, ok=False)
            return False, f"ROM file not found: {rom_path}"

        file_size = rom_path.stat().st_size
        _emit(0.05, "Checking cloud remote...", 0, file_size)
        resolved_remote = remote or self.active_remote()
        if not resolved_remote:
            _emit(1.0, "No cloud remote configured", done=True, ok=False)
            return False, "No cloud remote configured"

        if online_override is not None:
            online = online_override
        else:
            online = is_online() or _remote_endpoint_reachable(self.paths.rclone_conf, resolved_remote)
        if not online and not self.paths.dev_mode:
            _emit(1.0, "Offline — cannot upload ROM", done=True, ok=False)
            return False, "Offline — connect to Wi-Fi to back up ROMs"

        if self.paths.dev_mode and not self.paths.rclone_bin:
            if progress_cb is not None:
                for step in (0.20, 0.45, 0.70, 0.92):
                    if cancel_event is not None and cancel_event.is_set():
                        _emit(step, "ROM upload cancelled", done=True, ok=False, cancelled=True)
                        return False, "ROM upload cancelled"
                    done_b = int(file_size * step)
                    _emit(
                        step,
                        "Uploading ROM to cloud (dev)...",
                        done_b,
                        file_size,
                        f"{max(1, done_b // 1024)} KB / {max(1, file_size // 1024)} KB",
                    )
                    time.sleep(0.06)
            elif cancel_event is not None and cancel_event.is_set():
                return False, "ROM upload cancelled"
            self.last_sync_ts = time.time()
            self._save_queue()
            _emit(1.0, "ROM upload complete", file_size, file_size, done=True, ok=True)
            return True, f"[DEV] ROM '{game_name}' uploaded to {resolved_remote}{self.cloud_root}/ROMs/{system}/"

        dest = f"{self._remote_subpath(resolved_remote, 'ROMs')}/{system}"
        _emit(0.12, f"Uploading ROM to {resolved_remote}...", 0, file_size)

        def _on_prog(ratio: float, done_b: int, tot_b: int, detail: str) -> None:
            _emit(0.12 + ratio * 0.85, f"Uploading ROM to {resolved_remote}...", done_b, tot_b or file_size, detail)

        code, _, stderr = self._run_rclone_with_progress(
            ["copy", str(rom_path), dest],
            timeout=900,
            on_progress=_on_prog if progress_cb is not None else None,
            cancel_event=cancel_event,
        )
        if code == 0:
            self.last_sync_ts = time.time()
            self._save_queue()
            _emit(1.0, "ROM upload complete", file_size, file_size, done=True, ok=True)
            return True, f"ROM '{game_name}' backed up to {resolved_remote}{self.cloud_root}/ROMs/{system}/"
        if code == 130:
            _emit(0.0, "ROM upload cancelled", done=True, ok=False, cancelled=True)
            return False, "ROM upload cancelled"

        _emit(1.0, "ROM upload failed", done=True, ok=False)
        return False, stderr.strip() or "ROM upload failed"

    def push_all_roms(
        self,
        roms: List[Tuple[Path, str, str]],
        remote: Optional[str] = None,
        online_override: Optional[bool] = None,
        progress_cb: Optional[Callable[[TransferProgress], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[int, int, str]:
        """Batch-upload discovered ROM files to ``<cloud_root>/ROMs/<system>/``."""
        if not roms:
            return 0, 0, "No ROM files found on SD1/SD2"
        total = len(roms)
        ok = 0
        fail = 0
        for idx, (rom_path, game_name, system) in enumerate(roms):
            if cancel_event is not None and cancel_event.is_set():
                if progress_cb is not None:
                    progress_cb(
                        TransferProgress(
                            "upload",
                            game_name,
                            system,
                            "ROM backup cancelled",
                            idx / max(1, total),
                            current_index=idx + 1,
                            total_items=total,
                            done=True,
                            ok=False,
                            cancelled=True,
                        )
                    )
                return ok, fail, f"Cancelled after {ok} ROM(s)"

            def _item_cb(tp: TransferProgress, i=idx, g=game_name, s=system) -> None:
                if progress_cb is not None and not tp.done:
                    progress_cb(
                        TransferProgress(
                            direction="upload",
                            game_name=g,
                            system=s,
                            stage=tp.stage,
                            ratio=(i + tp.ratio) / max(1, total),
                            bytes_done=tp.bytes_done,
                            bytes_total=tp.bytes_total,
                            detail=tp.detail,
                            current_index=i + 1,
                            total_items=total,
                        )
                    )

            success, _ = self.push_rom(
                rom_path,
                game_name,
                system,
                remote=remote,
                online_override=online_override,
                progress_cb=_item_cb if progress_cb is not None else None,
                cancel_event=cancel_event,
            )
            if success:
                ok += 1
            else:
                fail += 1

        if progress_cb is not None:
            progress_cb(
                TransferProgress(
                    direction="upload",
                    game_name="All Game ROMs",
                    system="CLOUD",
                    stage="ROM backup complete",
                    ratio=1.0,
                    current_index=total,
                    total_items=total,
                    done=True,
                    ok=(fail == 0),
                )
            )
        return ok, fail, f"Backed up {ok} ROM(s)" + (f", {fail} failed" if fail else "")

    def push_save(
        self,
        item: SaveItem,
        remote: Optional[str] = None,
        force: bool = False,
        online_override: Optional[bool] = None,
        progress_cb: Optional[Callable[[TransferProgress], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[bool, str]:
        """Push a RetroArch save or bundled PortMaster archive to cloud with versioned --backup-dir."""
        def _emit(ratio: float, stage: str, done_b: int = 0, tot_b: int = 0, detail: str = "", done: bool = False, ok: bool = True, cancelled: bool = False) -> None:
            if progress_cb is not None:
                progress_cb(
                    TransferProgress(
                        direction="upload",
                        game_name=item.game_name,
                        system=item.system,
                        stage=stage,
                        ratio=max(0.0, min(1.0, ratio)),
                        bytes_done=done_b,
                        bytes_total=tot_b,
                        detail=detail,
                        done=done,
                        ok=ok,
                        cancelled=cancelled,
                    )
                )

        _emit(0.05, "Checking cloud remote...")
        resolved_remote = remote or self.active_remote()
        if not resolved_remote:
            self.queue_save(item)
            _emit(1.0, "No remote configured", done=True, ok=False)
            return False, "No cloud remote configured (queued offline)"

        if online_override is not None:
            online = online_override
        else:
            online = is_online() or _remote_endpoint_reachable(self.paths.rclone_conf, resolved_remote)
        if not online and not self.paths.dev_mode:
            self.queue_save(item)
            _emit(1.0, "Offline — queued for sync", done=True, ok=False)
            return False, "Offline — queued for sync"

        staging_file = item.path
        category = "RetroArch"
        if item.is_portmaster:
            category = "PortMaster"
            _emit(0.14, "Bundling PortMaster save archive...")
            staging_dir = self.paths.vault_dir / "_cloud_stage"
            staging_dir.mkdir(parents=True, exist_ok=True)
            staging_file = staging_dir / f"{item.game_id}.tar.gz"
            bundle_portmaster_save(item, staging_file)

        file_size = staging_file.stat().st_size if staging_file.is_file() else item.size_bytes

        if self.paths.dev_mode and not self.paths.rclone_bin:
            if progress_cb is not None:
                for step in (0.25, 0.50, 0.75, 0.95):
                    if cancel_event is not None and cancel_event.is_set():
                        _emit(step, "Upload cancelled", done=True, ok=False, cancelled=True)
                        return False, "Upload cancelled"
                    done_b = int(file_size * step)
                    _emit(step, "Uploading to cloud (dev)...", done_b, file_size, f"{max(1, done_b // 1024)} KB / {max(1, file_size // 1024)} KB")
                    time.sleep(0.08)
            self.last_sync_ts = time.time()
            self.clear_from_queue(item.game_id)
            self._save_queue()
            _emit(1.0, "Upload complete", file_size, file_size, done=True, ok=True)
            return True, f"[DEV] Pushed {item.game_name} to {resolved_remote}{self.cloud_root}/{category}/"

        if not force:
            _emit(0.20, "Checking cloud timestamp...")
            rel_remote = f"{category}/{item.system}/{staging_file.name}"
            remote_mtime = self.get_remote_mtime(resolved_remote, rel_remote)
            report = check_conflict(item.mtime, remote_mtime)
            if report.status == "pull_safe":
                _emit(1.0, "Cloud save is newer", done=True, ok=False)
                return False, f"Cloud save is newer ({report.message}). Use force push or pull."

        _emit(0.25, f"Uploading to {resolved_remote}...", 0, file_size)
        dest = f"{self._remote_subpath(resolved_remote, category)}/{item.system}"
        args = [
            "copy",
            str(staging_file),
            dest,
            "--backup-dir",
            self._archive_dir(resolved_remote),
        ]

        def _on_rclone_prog(ratio: float, done_b: int, tot_b: int, detail: str) -> None:
            _emit(0.25 + ratio * 0.72, f"Uploading to {resolved_remote}...", done_b, tot_b or file_size, detail)

        code, _, stderr = self._run_rclone_with_progress(
            args,
            timeout=90,
            on_progress=_on_rclone_prog if progress_cb is not None else None,
            cancel_event=cancel_event,
        )
        if code == 0:
            self.last_sync_ts = time.time()
            self.clear_from_queue(item.game_id)
            self._save_queue()
            _emit(1.0, "Upload complete", file_size, file_size, done=True, ok=True)
            return True, f"Synced {item.game_name} to {resolved_remote}"
        if code == 130:
            _emit(0.0, "Upload cancelled", done=True, ok=False, cancelled=True)
            return False, "Upload cancelled"

        self.queue_save(item)
        _emit(1.0, "Sync failed — queued offline", done=True, ok=False)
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

    def pull_save(
        self,
        item: SaveItem,
        remote: Optional[str] = None,
        progress_cb: Optional[Callable[[TransferProgress], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[bool, str]:
        def _emit(ratio: float, stage: str, done_b: int = 0, tot_b: int = 0, detail: str = "", done: bool = False, ok: bool = True, cancelled: bool = False) -> None:
            if progress_cb is not None:
                progress_cb(
                    TransferProgress(
                        direction="download",
                        game_name=item.game_name,
                        system=item.system,
                        stage=stage,
                        ratio=max(0.0, min(1.0, ratio)),
                        bytes_done=done_b,
                        bytes_total=tot_b,
                        detail=detail,
                        done=done,
                        ok=ok,
                        cancelled=cancelled,
                    )
                )

        _emit(0.05, "Connecting to cloud remote...")
        resolved_remote = remote or self.active_remote()
        if not resolved_remote:
            _emit(1.0, "No cloud remote configured", done=True, ok=False)
            return False, "No cloud remote configured"
        if self.paths.dev_mode and not self.paths.rclone_bin:
            if progress_cb is not None:
                for step in (0.25, 0.55, 0.80, 0.95):
                    if cancel_event is not None and cancel_event.is_set():
                        _emit(step, "Download cancelled", done=True, ok=False, cancelled=True)
                        return False, "Download cancelled"
                    done_b = int(item.size_bytes * step)
                    _emit(step, "Downloading save (dev)...", done_b, item.size_bytes, f"{max(1, done_b // 1024)} KB / {max(1, item.size_bytes // 1024)} KB")
                    time.sleep(0.08)
            _emit(1.0, "Download complete", item.size_bytes, item.size_bytes, done=True, ok=True)
            return True, f"[DEV] Pulled {item.game_name} from {resolved_remote}"

        category = "PortMaster" if item.is_portmaster else "RetroArch"
        filename = f"{item.game_id}.tar.gz" if item.is_portmaster else item.path.name
        src = f"{self._remote_subpath(resolved_remote, category)}/{item.system}/{filename}"
        dest_dir = (self.paths.vault_dir / "_cloud_pull") if item.is_portmaster else item.path.parent
        dest_dir.mkdir(parents=True, exist_ok=True)
        _emit(0.15, f"Downloading from {resolved_remote}...")

        def _on_rclone_prog(ratio: float, done_b: int, tot_b: int, detail: str) -> None:
            _emit(0.15 + ratio * 0.75, f"Downloading from {resolved_remote}...", done_b, tot_b, detail)

        code, _, stderr = self._run_rclone_with_progress(
            ["copy", src, str(dest_dir)],
            timeout=90,
            on_progress=_on_rclone_prog if progress_cb is not None else None,
            cancel_event=cancel_event,
        )
        if code == 130:
            _emit(0.0, "Download cancelled", done=True, ok=False, cancelled=True)
            return False, "Download cancelled"
        if code != 0:
            _emit(1.0, "Download failed", done=True, ok=False)
            return False, stderr.strip() or "Pull failed"
        if item.is_portmaster:
            _emit(0.92, "Extracting PortMaster save bundle...")
            from .portmaster import restore_portmaster_bundle
            pulled = dest_dir / filename
            if pulled.is_file():
                restore_portmaster_bundle(pulled, item.path)
        _emit(1.0, "Download complete", done=True, ok=True)
        return True, f"Pulled {item.game_name} from {resolved_remote}"

    def sync_all_pending(
        self,
        all_saves: List[SaveItem],
        remote: Optional[str] = None,
        progress_cb: Optional[Callable[[TransferProgress], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[int, int, str]:
        """Batch-upload all pending saves plus journal.json. Returns (ok_count, fail_count, summary)."""
        save_map = {s.game_id: s for s in all_saves}
        targets = [save_map[gid] for gid in list(self._queue.keys()) if gid in save_map]
        if not targets:
            targets = all_saves[:5]

        total = len(targets) + 1  # +1 for journal.json
        ok = 0
        fail = 0
        for idx, item in enumerate(targets):
            if cancel_event is not None and cancel_event.is_set():
                if progress_cb is not None:
                    progress_cb(TransferProgress("upload", item.game_name, item.system, "Batch sync cancelled", idx / max(1, total), current_index=idx + 1, total_items=total, done=True, ok=False, cancelled=True))
                return ok, fail, f"Cancelled after {ok} save(s)"

            def _item_cb(tp: TransferProgress, i=idx, cur_item=item) -> None:
                if progress_cb is not None and not tp.done:
                    overall = (i + tp.ratio) / max(1, total)
                    progress_cb(
                        TransferProgress(
                            direction="upload",
                            game_name=cur_item.game_name,
                            system=cur_item.system,
                            stage=tp.stage,
                            ratio=overall,
                            bytes_done=tp.bytes_done,
                            bytes_total=tp.bytes_total,
                            detail=tp.detail,
                            current_index=i + 1,
                            total_items=total,
                        )
                    )

            success, _ = self.push_save(
                item,
                remote=remote,
                progress_cb=_item_cb if progress_cb is not None else None,
                cancel_event=cancel_event,
            )
            if success:
                ok += 1
            else:
                fail += 1

        if progress_cb is not None:
            progress_cb(
                TransferProgress(
                    direction="upload",
                    game_name="journal.json",
                    system="JOURNAL",
                    stage="Syncing journal.json...",
                    ratio=(len(targets)) / max(1, total),
                    current_index=total,
                    total_items=total,
                )
            )
        self.push_journal(remote=remote)
        if progress_cb is not None:
            progress_cb(
                TransferProgress(
                    direction="upload",
                    game_name="All Saves",
                    system="CLOUD",
                    stage="Sync complete",
                    ratio=1.0,
                    current_index=total,
                    total_items=total,
                    done=True,
                    ok=(fail == 0),
                )
            )
        return ok, fail, f"Synced {ok} save(s)" + (f", {fail} pending" if fail else "")
