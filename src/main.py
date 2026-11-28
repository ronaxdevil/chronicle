#!/usr/bin/env python3
"""Chronicle — Main entry point & SDL2/Pygame handheld loop."""

from __future__ import annotations

import argparse
from collections import OrderedDict
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

# Ensure package imports work whether launched via `python3 src/main.py` or `python3 -m src.main`
APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from src.boxart import (
    BoxArtFinder,
    export_single_portmaster_artwork,
    load_image_surface,
    sync_portmaster_catalogue_artwork,
)
from src.card_export import export_completion_card
from src.cloud_sync import CloudSyncManager, TransferProgress, check_conflict
from src.config import ChroniclePaths, detect_paths, load_settings, save_settings
from src.journal import VALID_STATUSES, JournalStore
from src.portmaster import scan_portmaster_saves
from src.scanner import (
    ActivityEntry,
    SaveItem,
    build_unified_timeline,
    compute_statistics,
    discover_all_roms,
    find_rom_for_entry,
    format_duration,
    format_time_ago,
    scan_activity_logs,
    scan_retroarch_saves,
    system_display_name,
)
from src.ui.components import (
    draw_badge,
    draw_header,
    draw_modal_menu,
    draw_progress_bar,
    draw_qr_setup_screen,
    draw_sidebar,
    draw_status_and_footer,
    draw_transfer_progress_modal,
    truncate_text,
)
from src.ui.osk import OnScreenKeyboard
from src.ui.theme import PALETTE, FontBook, UIMetrics, get_graphics_backend
from src.vault import LocalVault
from src.web_setup import WebSetupServer, generate_qr_matrix

TABS = ["TIMELINE", "STATISTICS", "BACKLOG", "CLOUD SYNC"]
BACKLOG_FILTERS = ["All", "Playing", "Completed", "Backlog", "Abandoned"]


class ChronicleApp:
    def __init__(
        self,
        dev_mode: bool = False,
        width: int = 640,
        height: int = 480,
        backend: str = "auto",
        app_dir: Optional[Path] = None,
    ) -> None:
        self.dev_mode = dev_mode
        self.backend = backend
        self.paths: ChroniclePaths = detect_paths(app_dir or APP_ROOT, dev_mode=dev_mode)
        self.settings = load_settings(self.paths.settings_file)
        self.journal = JournalStore(self.paths.journal_file, seed_dev_defaults=dev_mode)
        self.vault = LocalVault(self.paths, max_versions=int(self.settings.get("max_local_versions", 3)))
        self.cloud = CloudSyncManager(self.paths, cloud_root=str(self.settings.get("cloud_root", "Chronicle_Backup")))
        self.boxart = BoxArtFinder(self.paths)
        self._art_surface_cache: "OrderedDict[Tuple[str, int, int], Optional[object]]" = OrderedDict()

        self.width = width
        self.height = height
        self.running = True
        self.active_tab = 0
        self.selected_idx = 0
        self.scroll_offset = 0
        self.backlog_filter_idx = 0

        self.timeline: List[ActivityEntry] = []
        self.all_saves: List[SaveItem] = []
        self.stats: dict = {}

        # Active overlays
        self.modal_title = ""
        self.modal_subtitle = ""
        self.modal_options: List[Tuple[str, Callable[[], None]]] = []
        self.modal_idx = 0
        self.osk: Optional[OnScreenKeyboard] = None
        self.osk_callback: Optional[Callable[[str], None]] = None
        self.qr_server: Optional[WebSetupServer] = None
        self.qr_matrix: List[List[bool]] = []
        self.qr_url: str = ""
        self._qr_connected_at: Optional[float] = None
        self._cached_remote: Optional[str] = None
        self._cached_remote_ts: float = 0.0

        self.toast_message = ""
        self.toast_until = 0.0

        # Active background cloud transfer state
        self._transfer_lock = threading.Lock()
        self.transfer_progress: Optional[TransferProgress] = None
        self._transfer_cancel: Optional[threading.Event] = None
        self._transfer_thread: Optional[threading.Thread] = None
        self._transfer_finish_cb: Optional[Callable[[], None]] = None
        self._transfer_finished: bool = False

        if self.settings.get("auto_scan_on_start", True):
            self.refresh_data()

    def set_toast(self, message: str, duration: float = 4.0) -> None:
        self.toast_message = message
        self.toast_until = time.time() + duration

    def _portmaster_boxart_size(self) -> Tuple[int, int]:
        raw = self.settings.get("portmaster_boxart_size", [320, 240])
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            try:
                return max(64, int(raw[0])), max(64, int(raw[1]))
            except (TypeError, ValueError):
                pass
        return 320, 240

    def refresh_data(self) -> None:
        if self.settings.get("auto_sync_portmaster_art", True):
            try:
                sync_portmaster_catalogue_artwork(
                    self.paths,
                    target_size=self._portmaster_boxart_size(),
                    overwrite=False,
                )
            except Exception:
                pass
        self.boxart.invalidate()
        self._art_surface_cache.clear()
        ra_saves = scan_retroarch_saves(self.paths)
        pm_saves = scan_portmaster_saves(self.paths)
        self.all_saves = sorted(ra_saves + pm_saves, key=lambda s: s.mtime, reverse=True)
        activity = scan_activity_logs(self.paths)
        self.timeline = build_unified_timeline(activity, self.all_saves)
        self.stats = compute_statistics(
            self.timeline,
            self.all_saves,
            self.vault.count_backups(),
            self.journal.status_counts(),
        )

    def _active_remote_label(self) -> Tuple[str, bool]:
        # Throttle: only call cloud.active_remote() (which may spawn rclone) every 2 s.
        # Between calls, the render loop reads the cached value at zero cost.
        now = time.time()
        if now - self._cached_remote_ts >= 2.0:
            self._cached_remote = self.cloud.active_remote(str(self.settings.get("remote_name", "")))
            self._cached_remote_ts = now
        remote = self._cached_remote
        if not remote:
            return "CLOUD: NOT CONFIGURED", False
        name = remote.rstrip(":").upper()
        if self.cloud.last_sync_ts > 0:
            return f"{name}: SYNCED ({format_time_ago(self.cloud.last_sync_ts)})", True
        return f"{name}: READY", True

    def _open_modal(self, title: str, subtitle: str, options: List[Tuple[str, Callable[[], None]]]) -> None:
        self.modal_title = title
        self.modal_subtitle = subtitle
        self.modal_options = options
        self.modal_idx = 0

    def _close_modal(self) -> None:
        self.modal_options = []
        self.modal_idx = 0

    def _start_qr_wizard(self) -> None:
        port = int(self.settings.get("web_setup_port", 8080))
        self.qr_server = WebSetupServer(self.paths, self.cloud, port=port)
        self.qr_url = self.qr_server.start()
        self.qr_matrix = generate_qr_matrix(self.qr_url)
        self._qr_connected_at = None
        self.set_toast(f"Phone QR Setup running at {self.qr_url}")

    def _stop_qr_wizard(self) -> None:
        if self.qr_server is not None:
            if self.qr_server.connected_remote:
                self.settings["remote_name"] = self.qr_server.connected_remote
                save_settings(self.paths.settings_file, self.settings)
                self.set_toast(f"Cloud remote configured: {self.qr_server.connected_remote}")
            self.qr_server.stop()
            self.qr_server = None
            self.qr_matrix = []
            self.qr_url = ""
            self._qr_connected_at = None
            # Force the header cache to refresh immediately so the new remote shows up
            self.cloud.invalidate_remotes_cache()
            self._cached_remote_ts = 0.0

    def _poll_qr_wizard(self) -> None:
        """Auto-close the QR HTTP server 1.5 s after a remote has connected."""
        if self.qr_server is not None and self.qr_server.connected_remote:
            if self._qr_connected_at is None:
                self._qr_connected_at = time.time()
            elif time.time() - self._qr_connected_at >= 1.5:
                self._stop_qr_wizard()

    def _find_save_for_entry(self, entry: ActivityEntry) -> Optional[SaveItem]:
        if entry.latest_save is not None:
            return entry.latest_save
        for s in self.all_saves:
            if s.game_id == entry.game_id:
                return s
        return None

    def _open_game_actions(self, entry: ActivityEntry) -> None:
        save_item = self._find_save_for_entry(entry)
        j_entry = self.journal.get(entry.game_id)
        options: List[Tuple[str, Callable[[], None]]] = []

        if save_item:
            def _do_backup():
                v = self.vault.backup_save(save_item)
                self.refresh_data()
                self.set_toast(f"Backed up {entry.game_name} ({v.size_bytes // 1024 or 1} KB)")

            options.append(("Local Backup to Vault", _do_backup))

            versions = self.vault.list_versions(entry.game_id, is_portmaster=save_item.is_portmaster)
            if versions:
                def _open_restore():
                    restore_opts = []
                    for ver in versions[:3]:
                        def _confirm_restore(v=ver):
                            self._open_modal(
                                f"Restore {entry.game_name}?",
                                f"Overwrite active save with snapshot from {v.created_label}",
                                [
                                    ("Confirm Restore", lambda: self._execute_restore(v)),
                                    ("Cancel", lambda: None),
                                ],
                            )
                        restore_opts.append((f"Restore {ver.created_label}", _confirm_restore))
                    restore_opts.append(("Cancel", lambda: None))
                    self._open_modal("Select Vault Snapshot", f"{len(versions)} version(s) kept", restore_opts)

                options.append((f"Restore Version ({len(versions)} saved)", _open_restore))

            def _do_push():
                remote = self.cloud.active_remote(str(self.settings.get("remote_name", "")))
                self._start_push_transfer(save_item, remote, force=False)

            def _do_pull():
                remote = self.cloud.active_remote(str(self.settings.get("remote_name", "")))
                self._pull_save(save_item, remote)

            options.append(("Cloud Push (Backup)", _do_push))
            options.append(("Cloud Pull (Download)", _do_pull))

        rom_path = find_rom_for_entry(self.paths, entry)
        if rom_path is not None and rom_path.is_file():
            try:
                rom_bytes = rom_path.stat().st_size
            except OSError:
                rom_bytes = 0
            if rom_bytes >= 1024 * 1024:
                sz_lbl = f"{rom_bytes / (1024 * 1024):.1f} MB"
            else:
                sz_lbl = f"{max(1, rom_bytes // 1024)} KB"
            ext_lbl = rom_path.suffix.lstrip(".").upper() or "ROM"

            def _do_backup_rom():
                remote = self.cloud.active_remote(str(self.settings.get("remote_name", "")))
                self._start_rom_backup_transfer(rom_path, entry.game_name, entry.system, remote)

            options.append((f"Backup ROM to Cloud ({ext_lbl}, {sz_lbl})", _do_backup_rom))

        def _edit_note():
            cur_note = j_entry.note if j_entry else ""
            self.osk = OnScreenKeyboard(initial_text=cur_note, title=f"Note: {entry.game_name[:28]}")
            def _save_note(new_text: str):
                self.journal.upsert(entry.game_id, entry.game_name, entry.system, note=new_text)
                self.refresh_data()
                self.set_toast("Journal note saved")
            self.osk_callback = _save_note

        def _cycle_rating():
            cur = j_entry.rating if j_entry else 0
            nxt = (cur % 5) + 1
            self.journal.upsert(entry.game_id, entry.game_name, entry.system, rating=nxt)
            self.refresh_data()
            self.set_toast(f"Rated {entry.game_name}: {nxt}/5 stars")

        def _export_card():
            je = self.journal.get(entry.game_id) or self.journal.upsert(
                entry.game_id, entry.game_name, entry.system, status="Completed"
            )
            art = self.boxart.find(
                entry.game_id,
                entry.game_name,
                entry.system,
                is_portmaster=entry.is_portmaster,
                port_dir=entry.latest_save.path if entry.latest_save else None,
                rom_stem=entry.rom_stem,
            )
            out = export_completion_card(
                je,
                entry.total_seconds,
                self.paths.screenshot_dir,
                cover_art_path=art,
                assets_dir=self.paths.assets_dir,
            )
            self.set_toast(f"Snap Card saved: {out.name}")

        if entry.is_portmaster or entry.system == "PORTMASTER":
            sz = self._portmaster_boxart_size()

            def _export_pm_art():
                ok, msg = export_single_portmaster_artwork(
                    self.paths,
                    entry.game_name,
                    port_dir=entry.latest_save.path if entry.latest_save else None,
                    target_size=sz,
                    overwrite=True,
                )
                self.boxart.invalidate(entry.game_id)
                self._art_surface_cache.clear()
                self.set_toast(msg)

            options.append((f"Export Cover Art to muOS Catalogue ({sz[0]}x{sz[1]})", _export_pm_art))

        options.append(("Edit Journal Note (OSK)", _edit_note))
        options.append((f"Rate Game ({j_entry.rating if j_entry else 0}/5 -> +1)", _cycle_rating))
        options.append(("Export Screen Snap Card (PNG)", _export_card))
        options.append(("Close", lambda: None))

        self._open_modal(entry.game_name, f"{system_display_name(entry.system)} | Playtime: {format_duration(entry.total_seconds)}", options)

    def _start_transfer(
        self,
        initial: TransferProgress,
        worker: Callable[[Callable[[TransferProgress], None], threading.Event], Callable[[], None]],
    ) -> None:
        with self._transfer_lock:
            if self._transfer_thread and self._transfer_thread.is_alive():
                return
            cancel_ev = threading.Event()
            self.transfer_progress = initial
            self._transfer_cancel = cancel_ev
            self._transfer_finish_cb = None
            self._transfer_finished = False

        def _on_prog(tp: TransferProgress) -> None:
            with self._transfer_lock:
                self.transfer_progress = tp

        def _run() -> None:
            finish_cb: Optional[Callable[[], None]] = None
            try:
                finish_cb = worker(_on_prog, cancel_ev)
            finally:
                with self._transfer_lock:
                    self._transfer_finish_cb = finish_cb
                    self._transfer_finished = True

        t = threading.Thread(target=_run, daemon=True)
        with self._transfer_lock:
            self._transfer_thread = t
        t.start()

    def _poll_transfer_completion(self) -> None:
        finish_cb: Optional[Callable[[], None]] = None
        with self._transfer_lock:
            if self._transfer_finished:
                finish_cb = self._transfer_finish_cb
                self._transfer_thread = None
                self._transfer_cancel = None
                self._transfer_finish_cb = None
                self._transfer_finished = False
                self.transfer_progress = None
        if finish_cb is not None:
            finish_cb()

    def _start_push_transfer(self, save_item: SaveItem, remote: Optional[str], force: bool = False) -> None:
        init_prog = TransferProgress(
            direction="upload",
            game_name=save_item.game_name,
            system=save_item.system,
            stage="Preparing upload...",
            ratio=0.05,
            bytes_total=save_item.size_bytes,
        )

        def _worker(prog_cb, cancel_ev):
            ok, msg = self.cloud.push_save(
                save_item,
                remote=remote,
                force=force,
                progress_cb=prog_cb,
                cancel_event=cancel_ev,
            )

            def _done() -> None:
                if not ok and "Cloud save is newer" in msg:
                    self._open_modal(
                        "Cloud Conflict Detected",
                        msg,
                        [
                            ("Overwrite Cloud (Force Push)", lambda: self._force_push(save_item, remote)),
                            ("Pull Cloud Save Instead", lambda: self._pull_save(save_item, remote)),
                            ("Cancel", lambda: None),
                        ],
                    )
                else:
                    self.set_toast(msg)

            return _done

        self._start_transfer(init_prog, _worker)

    def _start_sync_all_transfer(self, remote: Optional[str]) -> None:
        init_prog = TransferProgress(
            direction="upload",
            game_name="Pending Saves",
            system="CLOUD",
            stage="Preparing batch cloud sync...",
            ratio=0.02,
            total_items=max(1, len(self.cloud.pending_items()) or min(5, len(self.all_saves))),
        )

        def _worker(prog_cb, cancel_ev):
            _, _, msg = self.cloud.sync_all_pending(
                self.all_saves,
                remote=remote,
                progress_cb=prog_cb,
                cancel_event=cancel_ev,
            )

            def _done() -> None:
                self.refresh_data()
                self.set_toast(msg)

            return _done

        self._start_transfer(init_prog, _worker)

    def _execute_restore(self, version) -> None:
        self.vault.restore_version(version)
        self.refresh_data()
        self.set_toast(f"Restored {version.game_name} from {version.created_label}")

    def _force_push(self, save_item: SaveItem, remote: Optional[str]) -> None:
        self._start_push_transfer(save_item, remote=remote, force=True)

    def _pull_save(self, save_item: SaveItem, remote: Optional[str]) -> None:
        init_prog = TransferProgress(
            direction="download",
            game_name=save_item.game_name,
            system=save_item.system,
            stage="Preparing download...",
            ratio=0.05,
            bytes_total=save_item.size_bytes,
        )

        def _worker(prog_cb, cancel_ev):
            _, msg = self.cloud.pull_save(
                save_item,
                remote=remote,
                progress_cb=prog_cb,
                cancel_event=cancel_ev,
            )

            def _done() -> None:
                self.refresh_data()
                self.set_toast(msg)

            return _done

        self._start_transfer(init_prog, _worker)

    def _start_rom_backup_transfer(
        self,
        rom_path: Path,
        game_name: str,
        system: str,
        remote: Optional[str],
    ) -> None:
        try:
            rom_bytes = rom_path.stat().st_size
        except OSError:
            rom_bytes = 0
        init_prog = TransferProgress(
            direction="upload",
            game_name=game_name,
            system=system,
            stage=f"Preparing ROM upload ({rom_path.name})...",
            ratio=0.05,
            bytes_total=rom_bytes,
        )

        def _worker(prog_cb, cancel_ev):
            _, msg = self.cloud.push_rom(
                rom_path,
                game_name,
                system,
                remote=remote,
                progress_cb=prog_cb,
                cancel_event=cancel_ev,
            )

            def _done() -> None:
                self.set_toast(msg)

            return _done

        self._start_transfer(init_prog, _worker)

    def _start_backup_all_roms_transfer(self, remote: Optional[str]) -> None:
        roms = discover_all_roms(self.paths)
        if not roms:
            self.set_toast("No ROM files found on SD1/SD2")
            return
        init_prog = TransferProgress(
            direction="upload",
            game_name="All Game ROMs",
            system="CLOUD",
            stage=f"Preparing upload for {len(roms)} ROM(s)...",
            ratio=0.02,
            total_items=len(roms),
        )

        def _worker(prog_cb, cancel_ev):
            _, _, msg = self.cloud.push_all_roms(
                roms,
                remote=remote,
                progress_cb=prog_cb,
                cancel_event=cancel_ev,
            )

            def _done() -> None:
                self.set_toast(msg)

            return _done

        self._start_transfer(init_prog, _worker)

    def _open_settings_modal(self) -> None:
        remotes = self.cloud.detect_remotes()
        cur_remote = self.cloud.active_remote(str(self.settings.get("remote_name", ""))) or "None"
        sz = self._portmaster_boxart_size()

        def _sync_pm_art():
            conv, skip = sync_portmaster_catalogue_artwork(self.paths, target_size=sz, overwrite=False)
            self.boxart.invalidate()
            self._art_surface_cache.clear()
            self.set_toast(f"PortMaster Catalogue Art: {conv} created ({sz[0]}x{sz[1]}), {skip} existing")

        def _cycle_pm_art_size():
            presets = ([320, 240], [240, 180], [400, 300], [640, 480])
            cur = [sz[0], sz[1]]
            nxt = presets[(presets.index(cur) + 1) % len(presets)] if cur in presets else presets[0]
            self.settings["portmaster_boxart_size"] = nxt
            save_settings(self.paths.settings_file, self.settings)
            self.set_toast(f"PortMaster Box Art Size: {nxt[0]}x{nxt[1]}")

        def _backup_all_roms():
            remote = self.cloud.active_remote(str(self.settings.get("remote_name", "")))
            self._start_backup_all_roms_transfer(remote)

        opts: List[Tuple[str, Callable[[], None]]] = [
            ("Setup Cloud (Phone QR Wizard)", self._start_qr_wizard),
            ("Rescan Saves & Activity Logs", lambda: (self.refresh_data(), self.set_toast("Rescanned SD1/SD2 saves"))),
            ("Backup All Game ROMs to Cloud", _backup_all_roms),
            (f"Sync PortMaster Cover Art ({sz[0]}x{sz[1]})", _sync_pm_art),
            (f"PortMaster Box Art Size: {sz[0]}x{sz[1]} (Cycle)", _cycle_pm_art_size),
        ]
        for r in remotes:
            def _pick(rem=r):
                self.settings["remote_name"] = rem
                save_settings(self.paths.settings_file, self.settings)
                self._cached_remote_ts = 0.0
                self.set_toast(f"Active remote set to {rem}")
            opts.append((f"Use Remote: {r}", _pick))
        opts.append(("Close", lambda: None))
        self._open_modal("Chronicle Settings", f"Vault: {self.paths.vault_dir} | Remote: {cur_remote}", opts)

    def _open_help_modal(self) -> None:
        self._open_modal(
            "Chronicle v1.0 — muOS Andromeda",
            "D-Pad: Move | A: Select | B: Back | X: Sync All | Y: Status | L1/R1: Tabs",
            [("Close", lambda: None)],
        )

    def _current_list_len(self) -> int:
        if self.active_tab == 0:
            return len(self.timeline)
        if self.active_tab == 2:
            filt = BACKLOG_FILTERS[self.backlog_filter_idx]
            return len(self.journal.list_all(None if filt == "All" else filt))
        if self.active_tab == 3:
            return 1 + len(self.all_saves)  # Row 0 = Setup Cloud (Phone QR)
        return 0

    def handle_action(self, action: str) -> None:
        """Unified logical input handler for both SDL2 Gamepad and Keyboard (--dev)."""
        with self._transfer_lock:
            transfer_active = self.transfer_progress is not None
            cancel_ev = self._transfer_cancel
        if transfer_active:
            if action in ("B", "BACK") and cancel_ev is not None:
                cancel_ev.set()
                with self._transfer_lock:
                    if self.transfer_progress is not None:
                        self.transfer_progress.cancelled = True
                        self.transfer_progress.stage = "Cancelling..."
            return

        if self.qr_server is not None:
            if action in ("B", "BACK"):
                self._stop_qr_wizard()
            return

        if self.osk is not None:
            if action == "UP":
                self.osk.move(-1, 0)
            elif action == "DOWN":
                self.osk.move(1, 0)
            elif action == "LEFT":
                self.osk.move(0, -1)
            elif action == "RIGHT":
                self.osk.move(0, 1)
            elif action == "A":
                self.osk.press_confirm()
            elif action == "X":
                self.osk.backspace()
            elif action == "Y":
                self.osk.space()
            elif action == "START":
                self.osk.done = True
            elif action == "B":
                self.osk.cancelled = True

            if self.osk.done:
                text = self.osk.text
                cb = self.osk_callback
                self.osk = None
                self.osk_callback = None
                if cb:
                    cb(text)
            elif self.osk.cancelled:
                self.osk = None
                self.osk_callback = None
            return

        if self.modal_options:
            if action == "UP":
                self.modal_idx = (self.modal_idx - 1) % len(self.modal_options)
            elif action == "DOWN":
                self.modal_idx = (self.modal_idx + 1) % len(self.modal_options)
            elif action == "A":
                _, fn = self.modal_options[self.modal_idx]
                self._close_modal()
                fn()
            elif action == "B":
                self._close_modal()
            return

        # Global tab & utility hotkeys
        if action == "L1":
            self.active_tab = (self.active_tab - 1) % len(TABS)
            self.selected_idx = 0
            self.scroll_offset = 0
            return
        if action == "R1":
            self.active_tab = (self.active_tab + 1) % len(TABS)
            self.selected_idx = 0
            self.scroll_offset = 0
            return
        if action == "START":
            self._open_settings_modal()
            return
        if action == "SELECT":
            self._open_help_modal()
            return
        if action == "X":
            remote = self.cloud.active_remote(str(self.settings.get("remote_name", "")))
            self._start_sync_all_transfer(remote)
            return
        if action == "B":
            self.running = False
            return

        count = self._current_list_len()
        if action == "UP" and count > 0:
            self.selected_idx = (self.selected_idx - 1) % count
        elif action == "DOWN" and count > 0:
            self.selected_idx = (self.selected_idx + 1) % count
        elif action == "LEFT" and self.active_tab == 2:
            self.backlog_filter_idx = (self.backlog_filter_idx - 1) % len(BACKLOG_FILTERS)
            self.selected_idx = 0
        elif action == "RIGHT" and self.active_tab == 2:
            self.backlog_filter_idx = (self.backlog_filter_idx + 1) % len(BACKLOG_FILTERS)
            self.selected_idx = 0
        elif action == "Y":
            if self.active_tab == 0 and self.timeline:
                e = self.timeline[self.selected_idx]
                je = self.journal.cycle_status(e.game_id, e.game_name, e.system)
                self.refresh_data()
                self.set_toast(f"{e.game_name} marked: {je.status}")
            elif self.active_tab == 2:
                filt = BACKLOG_FILTERS[self.backlog_filter_idx]
                items = self.journal.list_all(None if filt == "All" else filt)
                if items:
                    je = items[min(self.selected_idx, len(items) - 1)]
                    updated = self.journal.cycle_status(je.game_id, je.game_name, je.system)
                    self.refresh_data()
                    self.set_toast(f"{je.game_name} -> {updated.status}")
        elif action == "A":
            if self.active_tab == 0 and self.timeline:
                self._open_game_actions(self.timeline[self.selected_idx])
            elif self.active_tab == 2:
                filt = BACKLOG_FILTERS[self.backlog_filter_idx]
                items = self.journal.list_all(None if filt == "All" else filt)
                if items:
                    je = items[min(self.selected_idx, len(items) - 1)]
                    matching = next((t for t in self.timeline if t.game_id == je.game_id), None)
                    entry = matching or ActivityEntry(je.game_id, je.game_name, je.system, 0.0, is_portmaster=(je.system == "PORTMASTER"))
                    self._open_game_actions(entry)
            elif self.active_tab == 3:
                if self.selected_idx == 0:
                    self._start_qr_wizard()
                elif self.all_saves:
                    s = self.all_saves[self.selected_idx - 1]
                    matching = next((t for t in self.timeline if t.game_id == s.game_id), None)
                    entry = matching or ActivityEntry(s.game_id, s.game_name, s.system, s.mtime, is_portmaster=s.is_portmaster, latest_save=s)
                    self._open_game_actions(entry)

    def render(self, pygame, surface, metrics: UIMetrics, fonts: FontBook) -> None:
        surface.fill(PALETTE.bg)
        cloud_lbl, cloud_ok = self._active_remote_label()
        draw_header(pygame, surface, metrics, fonts, cloud_lbl, cloud_ok)
        draw_sidebar(pygame, surface, metrics, fonts, TABS, self.active_tab)

        content_x = metrics.sidebar_w + metrics.pad
        content_y = metrics.header_h + metrics.pad
        content_w = metrics.w - content_x - metrics.pad
        content_h = metrics.h - metrics.header_h - metrics.footer_h - metrics.status_h - metrics.pad * 2

        if self.active_tab == 0:
            self._draw_timeline(pygame, surface, metrics, fonts, content_x, content_y, content_w, content_h)
        elif self.active_tab == 1:
            self._draw_statistics(pygame, surface, metrics, fonts, content_x, content_y, content_w, content_h)
        elif self.active_tab == 2:
            self._draw_backlog(pygame, surface, metrics, fonts, content_x, content_y, content_w, content_h)
        elif self.active_tab == 3:
            self._draw_cloud_sync(pygame, surface, metrics, fonts, content_x, content_y, content_w, content_h)

        # Bottom status strip
        if self.toast_message and time.time() < self.toast_until:
            status_line = f"• {self.toast_message}"
        elif self.cloud.pending_items():
            kb = max(1, self.cloud.pending_total_bytes() // 1024)
            status_line = f"SYNC STATUS: {len(self.cloud.pending_items())} save(s) pending upload ({kb} KB)"
        else:
            latest = self.journal.latest_entry()
            if latest and latest.note:
                status_line = f"LATEST JOURNAL: {latest.game_name} — \"{latest.note}\""
            else:
                status_line = f"PLAYED: {format_duration(self.stats.get('total_seconds', 0))} | BACKUPS: {self.stats.get('total_backups', 0)}"

        hints = [("X", "Sync All"), ("A", "Select"), ("Y", "Status"), ("L1/R1", "Tabs"), ("B", "Quit")]
        draw_status_and_footer(pygame, surface, metrics, fonts, status_line, hints)

        if self.modal_options:
            draw_modal_menu(
                pygame,
                surface,
                metrics,
                fonts,
                self.modal_title,
                self.modal_subtitle,
                [lbl for lbl, _ in self.modal_options],
                self.modal_idx,
            )
        if self.osk is not None:
            self.osk.draw(pygame, surface, metrics, fonts)
        if self.qr_server is not None:
            draw_qr_setup_screen(
                pygame,
                surface,
                metrics,
                fonts,
                self.qr_matrix,
                self.qr_url,
                self.qr_server.last_event,
                self.qr_server.connected_remote,
            )
        with self._transfer_lock:
            tp = self.transfer_progress
        if tp is not None:
            draw_transfer_progress_modal(pygame, surface, metrics, fonts, tp)

    def _get_cached_art_surface(self, pygame, art_path: Path, target_w: int, target_h: int):
        key = (str(art_path), target_w, target_h)
        if key in self._art_surface_cache:
            self._art_surface_cache.move_to_end(key)
            return self._art_surface_cache[key]
        surf = load_image_surface(pygame, art_path, target_w, target_h)
        self._art_surface_cache[key] = surf
        while len(self._art_surface_cache) > 96:
            self._art_surface_cache.popitem(last=False)
        return surf

    def _draw_row_boxart(
        self,
        pygame,
        surface,
        fonts: FontBook,
        rect,
        game_id: str,
        game_name: str,
        system: str,
        is_portmaster: bool,
        port_dir: Optional[Path] = None,
        rom_stem: str = "",
    ) -> int:
        """Draw cached box art thumbnail on the left edge of a list row card. Returns content x start."""
        thumb_h = max(24, rect.height - 8)
        thumb_w = max(24, int(thumb_h * 0.9))
        thumb_x = rect.x + 6
        thumb_y = rect.y + 4

        art_path = self.boxart.find(
            game_id,
            game_name,
            system,
            is_portmaster=is_portmaster,
            port_dir=port_dir,
            rom_stem=rom_stem,
        )
        art_surf = self._get_cached_art_surface(pygame, art_path, thumb_w, thumb_h) if art_path is not None else None
        if art_surf is not None:
            aw, ah = art_surf.get_width(), art_surf.get_height()
            surface.blit(art_surf, (thumb_x + (thumb_w - aw) // 2, thumb_y + (thumb_h - ah) // 2))
        else:
            ph_rect = pygame.Rect(thumb_x, thumb_y, thumb_w, thumb_h)
            pygame.draw.rect(surface, PALETTE.sidebar_bg, ph_rect, border_radius=4)
            pygame.draw.rect(surface, PALETTE.border, ph_rect, width=1, border_radius=4)
            tag = (system or "IMG")[:4].upper()
            ph_lbl = fonts.badge.render(tag, True, PALETTE.text_secondary)
            if ph_lbl.get_width() <= thumb_w - 4:
                surface.blit(
                    ph_lbl,
                    (thumb_x + (thumb_w - ph_lbl.get_width()) // 2, thumb_y + (thumb_h - ph_lbl.get_height()) // 2),
                )
        return rect.x + thumb_w + 12

    def _draw_timeline(self, pygame, surface, metrics, fonts, x, y, w, h) -> None:
        hdr = fonts.heading.render(f"ACTIVITY TIMELINE ({len(self.timeline)} GAMES)", True, PALETTE.text_secondary)
        surface.blit(hdr, (x, y))
        list_y = y + hdr.get_height() + 8
        row_h = metrics.row_h
        visible = max(1, (h - 28) // (row_h + 6))

        if self.selected_idx < self.scroll_offset:
            self.scroll_offset = self.selected_idx
        elif self.selected_idx >= self.scroll_offset + visible:
            self.scroll_offset = self.selected_idx - visible + 1

        if not self.timeline:
            empty = fonts.body.render("No games or saves detected yet. Press START to rescan.", True, PALETTE.text_secondary)
            surface.blit(empty, (x, list_y + 12))
            return

        for idx in range(self.scroll_offset, min(len(self.timeline), self.scroll_offset + visible)):
            entry = self.timeline[idx]
            ry = list_y + (idx - self.scroll_offset) * (row_h + 6)
            rect = pygame.Rect(x, ry, w, row_h)
            is_sel = idx == self.selected_idx
            pygame.draw.rect(surface, PALETTE.card_selected if is_sel else PALETTE.card_bg, rect, border_radius=metrics.radius)
            if is_sel:
                pygame.draw.rect(surface, PALETTE.border_active, rect, width=1, border_radius=metrics.radius)

            text_x = self._draw_row_boxart(
                pygame,
                surface,
                fonts,
                rect,
                entry.game_id,
                entry.game_name,
                entry.system,
                entry.is_portmaster,
                port_dir=entry.latest_save.path if entry.latest_save else None,
                rom_stem=entry.rom_stem,
            )
            avail_w = rect.right - text_x - 10

            badge_color = PALETTE.orange if entry.is_portmaster else PALETTE.accent
            badge_fg = PALETTE.white if entry.is_portmaster else PALETTE.text_dark
            bw = draw_badge(pygame, surface, fonts, system_display_name(entry.system), text_x, rect.y + 8, badge_color, badge_fg)

            title_x = text_x + bw + 6
            title = truncate_text(fonts.body_bold, entry.game_name, rect.right - title_x - 10)
            surface.blit(fonts.body_bold.render(title, True, PALETTE.white), (title_x, rect.y + 8))

            j = self.journal.get(entry.game_id)
            status_tag = f" | {j.status}" if j else ""
            sub = f"Last: {format_time_ago(entry.last_played)}  |  Played: {format_duration(entry.total_seconds)}{status_tag}"
            surface.blit(fonts.small.render(truncate_text(fonts.small, sub, avail_w), True, PALETTE.text_secondary), (text_x, rect.y + 32))

    def _draw_statistics(self, pygame, surface, metrics, fonts, x, y, w, h) -> None:
        hdr = fonts.heading.render("OFFLINE STATS DASHBOARD", True, PALETTE.text_secondary)
        surface.blit(hdr, (x, y))
        cy = y + hdr.get_height() + 8

        # KPI cards row
        card_w = (w - 16) // 3
        card_h = 62
        kpis = [
            ("TOTAL PLAYTIME", format_duration(self.stats.get("total_seconds", 0)), PALETTE.accent),
            ("SAVES BACKED UP", f"{self.stats.get('total_backups', 0)} (RA:{self.stats.get('retroarch_backups', 0)} PM:{self.stats.get('portmaster_backups', 0)})", PALETTE.green),
            ("BACKLOG BEATEN", f"{self.stats.get('completion_pct', 0)}%", PALETTE.amber),
        ]
        for i, (label, val, col) in enumerate(kpis):
            rx = x + i * (card_w + 8)
            pygame.draw.rect(surface, PALETTE.card_bg, (rx, cy, card_w, card_h), border_radius=8)
            surface.blit(fonts.badge.render(label, True, PALETTE.text_secondary), (rx + 8, cy + 8))
            surface.blit(fonts.body_bold.render(truncate_text(fonts.body_bold, val, card_w - 16), True, col), (rx + 8, cy + 30))

        # Backlog progress bar
        cy += card_h + 14
        surface.blit(fonts.small.render("Backlog Completion Progress", True, PALETTE.text_primary), (x, cy))
        cy += 20
        draw_progress_bar(pygame, surface, x, cy, w, 12, self.stats.get("completion_pct", 0) / 100.0, PALETTE.green)

        # Top systems breakdown (includes PORTMASTER)
        cy += 24
        surface.blit(fonts.heading.render("TOP SYSTEMS (RETROARCH + PORTMASTER)", True, PALETTE.text_secondary), (x, cy))
        cy += 24
        top_sys = self.stats.get("top_systems", [])[:5]
        max_sec = max((s["seconds"] for s in top_sys), default=1) or 1
        for item in top_sys:
            is_pm = item["system"] == "PORTMASTER"
            col = PALETTE.orange if is_pm else PALETTE.accent
            lbl = f"{system_display_name(item['system'])} ({item['games']})"
            surface.blit(fonts.small.render(lbl, True, PALETTE.text_primary), (x, cy))
            dur = format_duration(item["seconds"])
            dur_s = fonts.small.render(dur, True, PALETTE.text_secondary)
            surface.blit(dur_s, (x + w - dur_s.get_width(), cy))
            draw_progress_bar(pygame, surface, x, cy + 18, w, 8, item["seconds"] / max_sec, col)
            cy += 34

    def _draw_backlog(self, pygame, surface, metrics, fonts, x, y, w, h) -> None:
        filt = BACKLOG_FILTERS[self.backlog_filter_idx]
        hdr = fonts.heading.render(f"JOURNAL & BACKLOG  [< {filt} >]", True, PALETTE.text_secondary)
        surface.blit(hdr, (x, y))
        list_y = y + hdr.get_height() + 8
        items = self.journal.list_all(None if filt == "All" else filt)
        row_h = metrics.row_h
        visible = max(1, (h - 28) // (row_h + 6))

        if not items:
            surface.blit(fonts.body.render(f"No entries in '{filt}'. Press Y on Timeline games to track them.", True, PALETTE.text_secondary), (x, list_y + 10))
            return

        self.selected_idx = min(self.selected_idx, len(items) - 1)
        if self.selected_idx < self.scroll_offset:
            self.scroll_offset = self.selected_idx
        elif self.selected_idx >= self.scroll_offset + visible:
            self.scroll_offset = self.selected_idx - visible + 1

        timeline_map = {t.game_id: t for t in self.timeline}
        for idx in range(self.scroll_offset, min(len(items), self.scroll_offset + visible)):
            je = items[idx]
            ry = list_y + (idx - self.scroll_offset) * (row_h + 6)
            rect = pygame.Rect(x, ry, w, row_h)
            is_sel = idx == self.selected_idx
            pygame.draw.rect(surface, PALETTE.card_selected if is_sel else PALETTE.card_bg, rect, border_radius=metrics.radius)
            if is_sel:
                pygame.draw.rect(surface, PALETTE.border_active, rect, width=1, border_radius=metrics.radius)

            t_entry = timeline_map.get(je.game_id)
            text_x = self._draw_row_boxart(
                pygame,
                surface,
                fonts,
                rect,
                je.game_id,
                je.game_name,
                je.system,
                is_portmaster=(je.system == "PORTMASTER"),
                port_dir=t_entry.latest_save.path if (t_entry and t_entry.latest_save) else None,
                rom_stem=t_entry.rom_stem if t_entry else "",
            )
            avail_w = rect.right - text_x - 10

            st_color = PALETTE.green if je.status == "Completed" else (PALETTE.orange if je.system == "PORTMASTER" else PALETTE.accent)
            bw = draw_badge(pygame, surface, fonts, je.status.upper(), text_x, rect.y + 8, st_color, PALETTE.text_dark)
            stars = ("*" * je.rating) if je.rating else "unrated"
            st_surf = fonts.small.render(stars, True, PALETTE.amber)
            title = truncate_text(fonts.body_bold, f"{je.game_name}  [{system_display_name(je.system)}]", rect.right - text_x - bw - st_surf.get_width() - 22)
            surface.blit(fonts.body_bold.render(title, True, PALETTE.white), (text_x + bw + 6, rect.y + 8))
            surface.blit(st_surf, (rect.right - st_surf.get_width() - 10, rect.y + 8))

            note_line = je.note or (f"Completed {je.completion_date}" if je.completion_date else "Press A to add note or export card")
            surface.blit(fonts.small.render(truncate_text(fonts.small, note_line, avail_w), True, PALETTE.text_secondary), (text_x, rect.y + 32))

    def _draw_cloud_sync(self, pygame, surface, metrics, fonts, x, y, w, h) -> None:
        hdr = fonts.heading.render("CLOUD VAULT & PHONE QR SETUP", True, PALETTE.text_secondary)
        surface.blit(hdr, (x, y))
        list_y = y + hdr.get_height() + 8

        # Row 0: Setup Cloud (Phone QR) CTA card
        qr_h = 44
        qr_rect = pygame.Rect(x, list_y, w, qr_h)
        is_qr_sel = self.selected_idx == 0
        pygame.draw.rect(surface, PALETTE.orange if is_qr_sel else PALETTE.card_bg, qr_rect, border_radius=8)
        if not is_qr_sel:
            pygame.draw.rect(surface, PALETTE.orange, qr_rect, width=1, border_radius=8)
        cta = fonts.body_bold.render("Setup Cloud (Phone QR — No PC Required)", True, PALETTE.white)
        surface.blit(cta, (qr_rect.x + 12, qr_rect.y + (qr_h - cta.get_height()) // 2))

        saves_y = qr_rect.bottom + 10
        row_h = metrics.row_h
        visible = max(1, (h - qr_h - 42) // (row_h + 6))
        save_sel = self.selected_idx - 1

        if save_sel >= 0:
            if save_sel < self.scroll_offset:
                self.scroll_offset = save_sel
            elif save_sel >= self.scroll_offset + visible:
                self.scroll_offset = save_sel - visible + 1

        pending_ids = {p.game_id for p in self.cloud.pending_items()}
        for idx in range(self.scroll_offset, min(len(self.all_saves), self.scroll_offset + visible)):
            item = self.all_saves[idx]
            ry = saves_y + (idx - self.scroll_offset) * (row_h + 6)
            rect = pygame.Rect(x, ry, w, row_h)
            is_sel = idx == save_sel
            pygame.draw.rect(surface, PALETTE.card_selected if is_sel else PALETTE.card_bg, rect, border_radius=metrics.radius)
            if is_sel:
                pygame.draw.rect(surface, PALETTE.border_active, rect, width=1, border_radius=metrics.radius)

            text_x = self._draw_row_boxart(
                pygame,
                surface,
                fonts,
                rect,
                item.game_id,
                item.game_name,
                item.system,
                is_portmaster=item.is_portmaster,
                port_dir=item.path if item.is_portmaster else None,
                rom_stem=item.file_stem,
            )
            avail_w = rect.right - text_x - 10

            bcol = PALETTE.orange if item.is_portmaster else PALETTE.accent
            bfg = PALETTE.white if item.is_portmaster else PALETTE.text_dark
            bw = draw_badge(pygame, surface, fonts, system_display_name(item.system), text_x, rect.y + 8, bcol, bfg)
            title = truncate_text(fonts.body_bold, item.game_name, rect.right - text_x - bw - 16)
            surface.blit(fonts.body_bold.render(title, True, PALETTE.white), (text_x + bw + 6, rect.y + 8))

            state_lbl = "PENDING SYNC" if item.game_id in pending_ids else "READY"
            kb = max(1, item.size_bytes // 1024)
            sub = f"Local: {format_time_ago(item.mtime)} ({kb} KB)  |  [{state_lbl}]  [A] Push/Pull/Vault"
            surface.blit(fonts.small.render(truncate_text(fonts.small, sub, avail_w), True, PALETTE.text_secondary), (text_x, rect.y + 32))

    def run(self) -> int:
        os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
        gfx = get_graphics_backend(prefer_sdl2=(self.backend == "sdl2"))

        if hasattr(gfx, "display") and hasattr(gfx.display, "init") and hasattr(gfx, "font") and hasattr(gfx.font, "init"):
            gfx.display.init()
            gfx.font.init()
        else:
            gfx.init()
        gfx.joystick.init()
        joysticks = [gfx.joystick.Joystick(i) for i in range(gfx.joystick.get_count())]
        for js in joysticks:
            js.init()

        if self.dev_mode:
            screen = gfx.display.set_mode((self.width, self.height))
            gfx.display.set_caption("Chronicle — muOS Dev Simulation (640x480)")
        else:
            info = gfx.display.Info()
            env_w = os.environ.get("SCREEN_WIDTH", "")
            env_h = os.environ.get("SCREEN_HEIGHT", "")
            w = int(env_w) if env_w.isdigit() and int(env_w) >= 320 else (info.current_w if info.current_w >= 320 else self.width)
            h = int(env_h) if env_h.isdigit() and int(env_h) >= 240 else (info.current_h if info.current_h >= 240 else self.height)
            self.width, self.height = w, h
            screen = gfx.display.set_mode((w, h), gfx.FULLSCREEN)

        metrics = UIMetrics(self.width, self.height)
        fonts = FontBook(self.paths.assets_dir, metrics, backend=gfx)
        clock = gfx.time.Clock()

        key_map = {
            gfx.K_UP: "UP",
            gfx.K_DOWN: "DOWN",
            gfx.K_LEFT: "LEFT",
            gfx.K_RIGHT: "RIGHT",
            gfx.K_RETURN: "A",
            gfx.K_SPACE: "A",
            gfx.K_ESCAPE: "B",
            gfx.K_BACKSPACE: "B",
            gfx.K_x: "X",
            gfx.K_y: "Y",
            gfx.K_q: "L1",
            gfx.K_e: "R1",
            gfx.K_TAB: "R1",
            gfx.K_s: "START",
            gfx.K_h: "SELECT",
        }

        # Standard SDL2 / Anbernic / TrimUI gamepad button indices with safe fallback
        joy_btn_map = {
            0: "A",
            1: "B",
            2: "X",
            3: "Y",
            4: "L1",
            5: "R1",
            6: "SELECT",
            7: "START",
            11: "UP",
            12: "DOWN",
            13: "LEFT",
            14: "RIGHT",
        }
        joy_axis_event = getattr(gfx, "JOYAXISMOTION", None)
        axis_state = {}

        try:
            while self.running:
                for event in gfx.event.get():
                    if event.type == gfx.QUIT:
                        self.running = False
                    elif event.type == gfx.KEYDOWN:
                        if self.osk is not None and event.key not in (
                            gfx.K_UP, gfx.K_DOWN, gfx.K_LEFT, gfx.K_RIGHT,
                            gfx.K_RETURN, gfx.K_ESCAPE, gfx.K_BACKSPACE,
                        ):
                            if getattr(event, "unicode", ""):
                                self.osk.handle_unicode(event.unicode)
                                continue
                        if self.osk is not None and event.key == gfx.K_BACKSPACE:
                            self.osk.backspace()
                            continue
                        act = key_map.get(event.key)
                        if act:
                            self.handle_action(act)
                    elif event.type == gfx.JOYBUTTONDOWN:
                        act = joy_btn_map.get(event.button)
                        if act:
                            self.handle_action(act)
                    elif event.type == gfx.JOYHATMOTION:
                        hx, hy = event.value
                        if hy == 1:
                            self.handle_action("UP")
                        elif hy == -1:
                            self.handle_action("DOWN")
                        elif hx == -1:
                            self.handle_action("LEFT")
                        elif hx == 1:
                            self.handle_action("RIGHT")
                    elif joy_axis_event is not None and event.type == joy_axis_event:
                        axis = getattr(event, "axis", -1)
                        val = getattr(event, "value", 0.0)
                        if axis in (0, 1):
                            dir_val = 1 if val > 0.6 else (-1 if val < -0.6 else 0)
                            key = (getattr(event, "instance_id", 0), axis)
                            if dir_val != axis_state.get(key, 0):
                                axis_state[key] = dir_val
                                if axis == 0 and dir_val == -1:
                                    self.handle_action("LEFT")
                                elif axis == 0 and dir_val == 1:
                                    self.handle_action("RIGHT")
                                elif axis == 1 and dir_val == -1:
                                    self.handle_action("UP")
                                elif axis == 1 and dir_val == 1:
                                    self.handle_action("DOWN")

                self._poll_transfer_completion()
                self._poll_qr_wizard()
                self.render(gfx, screen, metrics, fonts)
                gfx.display.flip()
                clock.tick(30)
        finally:
            self._stop_qr_wizard()
            gfx.quit()
        return 0


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Chronicle — muOS Gaming Journal & Save Historian")
    parser.add_argument("--dev", action="store_true", help="Run desktop 640x480 simulation mode with mock saves")
    parser.add_argument("--width", type=int, default=640, help="Window width (default: 640)")
    parser.add_argument("--height", type=int, default=480, help="Window height (default: 480)")
    parser.add_argument(
        "--backend",
        choices=("auto", "pygame", "sdl2"),
        default="auto",
        help="Graphics backend (default: auto; falls back to bundled PySDL2 on muOS)",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    app = ChronicleApp(dev_mode=args.dev, width=args.width, height=args.height, backend=args.backend)
    return app.run()


if __name__ == "__main__":
    raise SystemExit(main())
