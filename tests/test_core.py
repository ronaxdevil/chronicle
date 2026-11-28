"""Unit & integration tests for Chronicle core modules (scanner, portmaster, vault, journal, cloud, web_setup, card_export)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from src.card_export import export_completion_card
from src.cloud_sync import CloudSyncManager, TransferProgress, check_conflict, parse_rclone_progress_line
from src.config import detect_paths
from src.journal import JournalStore
from src.portmaster import bundle_portmaster_save, detect_portmaster_games, restore_portmaster_bundle, scan_portmaster_saves
from src.scanner import (
    build_unified_timeline,
    compute_statistics,
    infer_system_from_core,
    scan_activity_logs,
    scan_retroarch_saves,
    system_display_name,
)
from src.ui.osk import OnScreenKeyboard
from src.vault import LocalVault
from src.web_setup import (
    WebSetupServer,
    extract_rclone_token_json,
    generate_qr_matrix,
    import_rclone_conf_text,
    write_rclone_oauth_config,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestChronicleCore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="chronicle_test_"))
        # Copy portmaster_paths.json into temp app config
        (self.tmp / "config").mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / "config" / "portmaster_paths.json", self.tmp / "config" / "portmaster_paths.json")
        self.paths = detect_paths(self.tmp, dev_mode=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_dev_scanner_and_portmaster_unified_timeline(self) -> None:
        ra_saves = scan_retroarch_saves(self.paths)
        pm_saves = scan_portmaster_saves(self.paths)
        self.assertGreaterEqual(len(ra_saves), 5)
        self.assertGreaterEqual(len(pm_saves), 4)
        self.assertTrue(any(s.game_name == "Stardew Valley" and s.system == "PORTMASTER" for s in pm_saves))
        self.assertTrue(any("Emerald" in s.game_name and s.system == "GBA" for s in ra_saves))

        activity = scan_activity_logs(self.paths)
        timeline = build_unified_timeline(activity, ra_saves + pm_saves)
        self.assertGreaterEqual(len(timeline), 6)
        self.assertTrue(any(e.is_portmaster for e in timeline))

        journal = JournalStore(self.paths.journal_file, seed_dev_defaults=True)
        stats = compute_statistics(timeline, ra_saves + pm_saves, (2, 1), journal.status_counts())
        self.assertGreater(stats["total_seconds"], 0)
        self.assertEqual(stats["total_backups"], 3)
        sys_names = [s["system"] for s in stats["top_systems"]]
        self.assertIn("PORTMASTER", sys_names)
        self.assertIn("GBA", sys_names)

    def test_portmaster_bundle_and_restore(self) -> None:
        pm_saves = scan_portmaster_saves(self.paths)
        stardew = next(s for s in pm_saves if s.game_name == "Stardew Valley")
        archive = self.tmp / "stardew_snap.tar.gz"
        bundle_portmaster_save(stardew, archive)
        self.assertTrue(archive.is_file())
        self.assertGreater(archive.stat().st_size, 0)

        restore_dir = self.tmp / "restored_stardew"
        restored = restore_portmaster_bundle(archive, restore_dir)
        self.assertGreaterEqual(len(restored), 2)
        self.assertTrue((restore_dir / "savedata/Saves/Farmer_12345/Farmer_12345").is_file())

    def test_local_vault_version_retention_and_restore(self) -> None:
        vault = LocalVault(self.paths, max_versions=3)
        ra_saves = scan_retroarch_saves(self.paths)
        target = next(s for s in ra_saves if "Chrono Trigger" in s.game_name and s.save_type == "retroarch_save")

        # Create 4 versions with distinct timestamps; only 3 should be retained
        for idx in range(4):
            target.path.write_bytes(f"CHRONO_SAVE_V{idx}".encode("utf-8"))
            vault.backup_save(target)
            time.sleep(0.02)

        versions = vault.list_versions(target.game_id, is_portmaster=False)
        self.assertEqual(len(versions), 3)

        # Overwrite active save and restore latest vault snapshot
        target.path.write_bytes(b"CORRUPTED")
        vault.restore_version(versions[0])
        self.assertEqual(target.path.read_bytes(), b"CHRONO_SAVE_V3")

        # Also verify PortMaster vault backup
        pm_saves = scan_portmaster_saves(self.paths)
        celeste = next(s for s in pm_saves if s.game_name == "Celeste")
        vault.backup_save(celeste)
        ra_count, pm_count = vault.count_backups()
        self.assertEqual(ra_count, 3)
        self.assertEqual(pm_count, 1)

    def test_journal_crud_and_card_export(self) -> None:
        journal = JournalStore(self.paths.journal_file)
        entry = journal.upsert(
            game_id="portmaster__celeste",
            game_name="Celeste",
            system="PORTMASTER",
            status="Completed",
            rating=5,
            note="Amazing platformer on handheld!",
        )
        self.assertEqual(entry.status, "Completed")
        self.assertEqual(entry.rating, 5)
        self.assertTrue(entry.completion_date)

        # Reload from disk
        reloaded = JournalStore(self.paths.journal_file)
        self.assertIsNotNone(reloaded.get("portmaster__celeste"))
        cycled = reloaded.cycle_status("portmaster__celeste", "Celeste", "PORTMASTER")
        self.assertEqual(cycled.status, "Backlog")

        # Export PNG card
        card_path = export_completion_card(entry, 33300, self.paths.screenshot_dir)
        self.assertTrue(card_path.is_file())
        self.assertGreater(card_path.stat().st_size, 1000)

    def test_conflict_protection_and_offline_queue(self) -> None:
        now = time.time()
        self.assertEqual(check_conflict(now, None).status, "push_safe")
        self.assertEqual(check_conflict(now, now + 2).status, "in_sync")
        self.assertEqual(check_conflict(now, now - 600).status, "push_safe")
        self.assertEqual(check_conflict(now - 600, now).status, "pull_safe")
        self.assertEqual(check_conflict(now - 10, now - 20, last_synced_mtime=now - 500).status, "conflict")

        cloud = CloudSyncManager(self.paths)
        ra_saves = scan_retroarch_saves(self.paths)
        ok, msg = cloud.push_save(ra_saves[0], online_override=False)
        self.assertFalse(ok)
        self.assertIn("queued", msg.lower())
        self.assertEqual(len(cloud.pending_items()), 1)

    def test_qr_matrix_and_web_setup_wizard(self) -> None:
        matrix = generate_qr_matrix("http://192.168.1.42:8080")
        size = len(matrix)
        self.assertIn(size, (21, 25, 29, 33, 37, 41))
        self.assertEqual(len(matrix[0]), size)
        # Verify top-left finder pattern outer dark border
        for i in range(7):
            self.assertTrue(matrix[0][i])
            self.assertTrue(matrix[i][0])

        # Verify token extractor
        sample_out = 'Paste the following into your remote machine --->\n{"access_token":"abc","token_type":"Bearer"}\n<---End paste'
        tok = extract_rclone_token_json(sample_out)
        self.assertIsNotNone(tok)
        self.assertIn("access_token", tok)

        # Start real HTTP wizard on ephemeral port (0)
        cloud = CloudSyncManager(self.paths)
        server = WebSetupServer(self.paths, cloud, port=0)
        url = server.start()
        try:
            # 1. GET wizard HTML
            with urllib.request.urlopen(url + "/", timeout=5) as resp:
                html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("CHRONICLE CLOUD", html)
            self.assertIn("Paste Redirect Link", html)

            # 2. POST OAuth start (dev mode)
            req = urllib.request.Request(
                url + "/api/oauth/start",
                data=json.dumps({"provider": "drive"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertTrue(data["auth_url"].startswith("https://"))

            # 3. POST OAuth complete (dev mode)
            req2 = urllib.request.Request(
                url + "/api/oauth/complete",
                data=json.dumps({
                    "provider": "drive",
                    "redirect_url": "http://127.0.0.1:53682/?state=dev&code=12345",
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req2, timeout=5) as resp:
                data2 = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data2["ok"])
            self.assertIn("chronicle_cloud:", cloud.detect_remotes())

            # 4. POST Direct non-OAuth (WebDAV)
            req3 = urllib.request.Request(
                url + "/api/direct",
                data=json.dumps({
                    "provider": "webdav",
                    "fields": {"url": "https://cloud.example.com/dav", "user": "player", "pass": "secret"},
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req3, timeout=5) as resp:
                data3 = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data3["ok"])

            # 5. Import rclone.conf
            ok, remotes, _ = import_rclone_conf_text(self.paths.rclone_conf, "[my_gdrive]\ntype = drive\n")
            self.assertTrue(ok)
            self.assertEqual(remotes, ["my_gdrive:"])
        finally:
            server.stop()

    def test_osk_navigation_and_input(self) -> None:
        osk = OnScreenKeyboard(initial_text="GG")
        osk.space()
        osk.handle_unicode("!")
        self.assertEqual(osk.text, "GG !")
        osk.backspace()
        self.assertEqual(osk.text, "GG ")
        osk.move(0, 1)
        osk.press_confirm()
        self.assertEqual(len(osk.text), 4)

    def test_muos_track_mutrack_records_and_portmaster_sh_hints(self) -> None:
        track_dir = self.paths.sd1_root / "MUOS" / "info" / "track"
        track_dir.mkdir(parents=True, exist_ok=True)
        now = time.time()
        # Real mutrack.c single-object JSON record + daily.json + app runtime record
        (track_dir / "1A2B3C4D.json").write_text(
            json.dumps({
                "version": 1,
                "path": "/mnt/sdcard/ROMS/GBA/Metroid - Zero Mission (USA).gba",
                "name": "",
                "launches": 4,
                "total_time": 5400,
                "last_played": int(now - 60),
                "last_session": 1200,
                "last_core": "mgba_libretro.so",
                "last_runtime": "retroarch",
            }),
            encoding="utf-8",
        )
        (track_dir / "daily.json").write_text(
            json.dumps({"version": 1, "days": {"2026-11-27": {"time": 5400, "launches": 4}}}),
            encoding="utf-8",
        )
        (track_dir / "DEADBEEF.json").write_text(
            json.dumps({
                "version": 1,
                "path": "application/Chronicle",
                "name": "Chronicle",
                "launches": 2,
                "total_time": 120,
                "last_played": int(now - 30),
                "last_runtime": "app",
            }),
            encoding="utf-8",
        )

        entries = scan_activity_logs(self.paths)
        names = [e.game_name for e in entries]
        self.assertIn("Metroid - Zero Mission", names)
        self.assertNotIn("Chronicle", names)
        self.assertNotIn("daily", names)

        # PortMaster .sh launch script mapping to custom folder slug
        pm_dir = self.paths.sd2_root / "ports" / "customslug" / "savedata"
        pm_dir.mkdir(parents=True, exist_ok=True)
        (pm_dir / "slot1.sav").write_bytes(b"CUSTOM_PM_SAVE")
        sh_path = self.paths.sd2_root / "Roms" / "PORTS" / "My Custom Adventure.sh"
        sh_path.parent.mkdir(parents=True, exist_ok=True)
        sh_path.write_text('#!/bin/sh\nGAMEDIR="$controlfolder/ports/customslug"\n', encoding="utf-8")

        games = detect_portmaster_games(self.paths)
        matched = [g for g in games if g.slug == "customslug"]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0].display_name, "My Custom Adventure")

    def test_app_controller_navigation_and_card_png_fallback(self) -> None:
        from src.main import ChronicleApp
        from src.ui import sdl_backend

        app = ChronicleApp(dev_mode=True)
        self.assertGreaterEqual(len(app.timeline), 6)
        app.handle_action("R1")
        self.assertEqual(app.active_tab, 1)
        app.handle_action("R1")
        self.assertEqual(app.active_tab, 2)
        app.handle_action("A")
        self.assertTrue(len(app.modal_options) > 0)
        app.handle_action("B")
        self.assertEqual(len(app.modal_options), 0)

        # Verify pure-Python PNG writer in sdl_backend produces valid PNG signature
        surf = sdl_backend.Surface((64, 48), sdl_backend.SRCALPHA)
        surf.fill((15, 23, 34))
        sdl_backend.draw.rect(surf, (56, 189, 248), (4, 4, 56, 40))
        out_png = self.tmp / "sdl_test.png"
        sdl_backend.image.save(surf, str(out_png))
        self.assertTrue(out_png.is_file())
        self.assertEqual(out_png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_merged_portmaster_audit_mixed_root_filtering_and_andromeda_svg(self) -> None:
        reg = json.loads((REPO_ROOT / "config" / "portmaster_paths.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(reg["ports"]), 1520)
        self.assertIn("save", reg["ports"]["undertale"]["save_paths"])
        self.assertIn("saves", reg["ports"]["balatro"]["save_paths"])
        self.assertIn(".", reg["ports"]["hollowknight"]["save_paths"])

        # Mixed '.' root port (like Hollow Knight) should capture save files while skipping binaries/assets
        hk_dir = self.paths.sd2_root / "ports" / "hollowknight"
        hk_dir.mkdir(parents=True, exist_ok=True)
        (hk_dir / "user1.dat").write_bytes(b"HK_SAVE_DATA")
        (hk_dir / "hollow_knight.x86_64").write_bytes(b"\x7fELF_FAKE_BINARY")
        (hk_dir / "game.pck").write_bytes(b"PCK_ARCHIVE")
        (hk_dir / "port.json").write_text('{"attr":{"title":"Hollow Knight"}}', encoding="utf-8")

        games = detect_portmaster_games(self.paths)
        hk = next((g for g in games if g.slug == "hollowknight"), None)
        self.assertIsNotNone(hk)
        names = {p.name for p in hk.save_files}
        self.assertIn("user1.dat", names)
        self.assertNotIn("hollow_knight.x86_64", names)
        self.assertNotIn("game.pck", names)
        self.assertNotIn("port.json", names)

        # Andromeda SVG glyph + grid icon + Ronax LICENSE/NOTICE/rclone license checks
        for folder in ("glyph", "grid"):
            svg_path = REPO_ROOT / folder / "chronicle.svg"
            png_path = REPO_ROOT / folder / "chronicle.png"
            self.assertTrue(svg_path.is_file(), f"Missing {folder}/chronicle.svg")
            self.assertTrue(png_path.is_file(), f"Missing {folder}/chronicle.png")
            svg_txt = svg_path.read_text(encoding="utf-8")
            self.assertIn("<svg", svg_txt)
            self.assertIn("viewBox=", svg_txt)
        self.assertIn("Ronax", (REPO_ROOT / "LICENSE").read_text(encoding="utf-8"))
        self.assertIn("Ronax", (REPO_ROOT / "NOTICE").read_text(encoding="utf-8"))
        self.assertTrue((REPO_ROOT / "licenses" / "rclone-MIT.txt").is_file())

    def test_unofficial_portmaster_fallbacks_and_save_file_search(self) -> None:
        # 1. Unofficial port configured via .sh CONFDIR="$GAMEDIR/custom_conf"
        p1 = self.paths.sd2_root / "ports" / "unofficial_sh_port" / "custom_conf"
        p1.mkdir(parents=True, exist_ok=True)
        (p1 / "progress.bin").write_bytes(b"SH_CONF_SAVE")
        sh1 = self.paths.sd2_root / "Roms" / "PORTS" / "Unofficial SH Game.sh"
        sh1.parent.mkdir(parents=True, exist_ok=True)
        sh1.write_text('#!/bin/sh\nCONFDIR="$GAMEDIR/custom_conf"\nGAMEDIR="$controlfolder/ports/unofficial_sh_port"\n', encoding="utf-8")

        # 2. Unofficial port with gmloader.json save_dir + port.json title
        p2_root = self.paths.sd2_root / "ports" / "unofficial_gm_port"
        (p2_root / "gm_custom_saves").mkdir(parents=True, exist_ok=True)
        (p2_root / "gmloader.json").write_text('{"save_dir": "gm_custom_saves"}', encoding="utf-8")
        (p2_root / "port.json").write_text('{"attr": {"title": "Unofficial GM Title"}}', encoding="utf-8")
        (p2_root / "gm_custom_saves" / "save0.ini").write_text("[save]\nlevel=3\n", encoding="utf-8")

        # 3. Unofficial port with non-standard path found only via Tier 4 fallback search
        p3_root = self.paths.sd2_root / "ports" / "unofficial_deep_port"
        (p3_root / "data" / "slots").mkdir(parents=True, exist_ok=True)
        (p3_root / "music").mkdir(parents=True, exist_ok=True)
        (p3_root / "libs").mkdir(parents=True, exist_ok=True)
        (p3_root / "data" / "slots" / "slot0.sav").write_bytes(b"DEEP_SAVE")
        (p3_root / "music" / "bgm.ogg").write_bytes(b"OGG_AUDIO")
        (p3_root / "libs" / "libfoo.so").write_bytes(b"ELF_SO")

        games = detect_portmaster_games(self.paths)
        by_slug = {g.slug: g for g in games}

        self.assertIn("unofficial_sh_port", by_slug)
        self.assertEqual(by_slug["unofficial_sh_port"].display_name, "Unofficial SH Game")
        self.assertEqual([f.name for f in by_slug["unofficial_sh_port"].save_files], ["progress.bin"])

        self.assertIn("unofficial_gm_port", by_slug)
        self.assertEqual(by_slug["unofficial_gm_port"].display_name, "Unofficial GM Title")
        self.assertEqual([f.name for f in by_slug["unofficial_gm_port"].save_files], ["save0.ini"])

        self.assertIn("unofficial_deep_port", by_slug)
        self.assertEqual([f.name for f in by_slug["unofficial_deep_port"].save_files], ["slot0.sav"])

    def test_upload_and_download_progress_tracking(self) -> None:
        import threading

        parsed = parse_rclone_progress_line(
            "NOTICE:   1.500 MiB / 3.000 MiB, 50%, 512.0 KiB/s, ETA 3s"
        )
        self.assertIsNotNone(parsed)
        ratio, done_b, tot_b, detail = parsed
        self.assertAlmostEqual(ratio, 0.5, places=2)
        self.assertGreater(tot_b, done_b)
        self.assertIn("512.0 KiB/s", detail)
        self.assertIn("ETA 3s", detail)

        self.paths.rclone_conf.write_text("[chronicle_cloud]\ntype = drive\n", encoding="utf-8")
        cloud = CloudSyncManager(self.paths)
        pm_saves = scan_portmaster_saves(self.paths)
        target = pm_saves[0]

        up_events = []
        ok_up, _ = cloud.push_save(target, remote="chronicle_cloud:", progress_cb=up_events.append)
        self.assertTrue(ok_up)
        self.assertGreaterEqual(len(up_events), 4)
        self.assertEqual(up_events[0].direction, "upload")
        self.assertTrue(up_events[-1].done)
        self.assertEqual(up_events[-1].ratio, 1.0)

        down_events = []
        ok_dn, _ = cloud.pull_save(target, remote="chronicle_cloud:", progress_cb=down_events.append)
        self.assertTrue(ok_dn)
        self.assertGreaterEqual(len(down_events), 4)
        self.assertEqual(down_events[0].direction, "download")
        self.assertTrue(down_events[-1].done)
        self.assertEqual(down_events[-1].ratio, 1.0)

        # Cancellation event stops dev transfer cleanly
        cancel_ev = threading.Event()
        cancel_ev.set()
        cancel_events = []
        ok_c, msg_c = cloud.push_save(target, remote="chronicle_cloud:", progress_cb=cancel_events.append, cancel_event=cancel_ev)
        self.assertFalse(ok_c)
        self.assertIn("cancelled", msg_c.lower())
        self.assertTrue(cancel_events[-1].cancelled)

        # Batch sync emits multi-item progress
        batch_events = []
        cloud.sync_all_pending(pm_saves[:2], remote="chronicle_cloud:", progress_cb=batch_events.append)
        self.assertTrue(any(e.total_items >= 2 for e in batch_events))
        self.assertTrue(batch_events[-1].done)
        self.assertEqual(batch_events[-1].ratio, 1.0)

    def test_system_name_resolution_and_display_labels(self) -> None:
        cases = {
            "Nitendo GBA": ("GBA", "Nintendo GBA"),
            "Nintendo Game Boy Advance": ("GBA", "Nintendo GBA"),
            "Nintendo GBA": ("GBA", "Nintendo GBA"),
            "Nintendo Game Boy Color": ("GBC", "Nintendo GBC"),
            "Game Boy": ("GB", "Nintendo GB"),
            "GB": ("GB", "Nintendo GB"),
            "Nintendo Entertainment System": ("NES", "Nintendo NES"),
            "NES": ("NES", "Nintendo NES"),
            "Super Nintendo Entertainment System": ("SNES", "Super Nintendo"),
            "SNES": ("SNES", "Super Nintendo"),
            "Nintendo 64": ("N64", "Nintendo 64"),
            "Nintendo DS": ("NDS", "Nintendo DS"),
            "Sony PlayStation": ("PS1", "PlayStation"),
            "Sony PlayStation Portable": ("PSP", "Sony PSP"),
            "Sega Mega Drive - Genesis": ("MD", "Sega Genesis"),
            "External - Ports": ("PORTMASTER", "PortMaster"),
        }
        for folder, (exp_code, exp_label) in cases.items():
            code = infer_system_from_core(folder)
            self.assertEqual(code, exp_code, f"folder={folder!r} resolved to {code!r}")
            self.assertEqual(system_display_name(code), exp_label)

        # Nested muOS track JSON ROM folder + long system folder name should resolve cleanly
        track_dir = self.paths.sd1_root / "MUOS" / "info" / "track"
        track_dir.mkdir(parents=True, exist_ok=True)
        (track_dir / "AABB1122.json").write_text(
            json.dumps({
                "path": "/mnt/sdcard/ROMS/Nintendo Game Boy Advance/Hacks/FireRed (USA).gba",
                "name": "",
                "total_time": 1200,
                "last_played": time.time(),
            }),
            encoding="utf-8",
        )
        entries = scan_activity_logs(self.paths)
        fr = next((e for e in entries if "FireRed" in e.game_name), None)
        self.assertIsNotNone(fr)
        self.assertEqual(fr.system, "GBA")
        self.assertEqual(fr.rom_stem, "FireRed (USA)")
        self.assertEqual(system_display_name(fr.system), "Nintendo GBA")

    def test_boxart_retroarch_portmaster_conversion_and_sdl_decode(self) -> None:
        import struct
        from src.boxart import (
            BoxArtFinder,
            export_single_portmaster_artwork,
            sync_portmaster_catalogue_artwork,
        )
        from src.ui import sdl_backend

        finder = BoxArtFinder(self.paths)

        # 1. RetroArch box art in MUOS/info/catalogue/<System>/box/
        gba_art = finder.find("gba__pokemon_emerald_version", "Pokemon - Emerald Version", "GBA")
        self.assertIsNotNone(gba_art)
        self.assertTrue(gba_art.is_file())

        # Region stem fallback + custom named catalogue dir ("Nitendo GBA")
        custom_art = self.paths.sd2_root / "MUOS" / "info" / "catalogue" / "Nitendo GBA" / "box" / "FireRed (USA).png"
        custom_art.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(gba_art, custom_art)
        finder.invalidate()
        self.assertEqual(
            finder.find("gba__firered", "FireRed", "GBA", rom_stem="FireRed (USA)"),
            custom_art,
        )

        # 2. PortMaster priority: cover.png preferred over screenshot.png; fallback screenshot.png
        sd_dir = self.paths.sd2_root / "ports" / "stardewvalley"
        (sd_dir / "screenshot.png").write_bytes(
            (self.paths.sd2_root / "ports" / "celeste" / "screenshot.png").read_bytes()
        )
        pm_cov = finder.find("portmaster__stardew_valley", "Stardew Valley", "PORTMASTER", is_portmaster=True, port_dir=sd_dir)
        self.assertIsNotNone(pm_cov)
        self.assertEqual(pm_cov.name, "cover.png")

        cel_dir = self.paths.sd2_root / "ports" / "celeste"
        pm_ss = finder.find("portmaster__celeste", "Celeste", "PORTMASTER", is_portmaster=True, port_dir=cel_dir)
        self.assertIsNotNone(pm_ss)
        self.assertEqual(pm_ss.name, "screenshot.png")

        # 3. Convert PortMaster cover/screenshot to 320x240 in MUOS/info/catalogue/External - Ports/box/
        converted, skipped = sync_portmaster_catalogue_artwork(self.paths, target_size=(320, 240), overwrite=True)
        self.assertGreaterEqual(converted, 2)
        cat_box_stardew = self.paths.sd1_root / "MUOS" / "info" / "catalogue" / "External - Ports" / "box" / "Stardew Valley.png"
        cat_box_celeste = self.paths.sd1_root / "MUOS" / "info" / "catalogue" / "External - Ports" / "box" / "Celeste.png"
        cat_prev_celeste = self.paths.sd1_root / "MUOS" / "info" / "catalogue" / "External - Ports" / "preview" / "Celeste.png"
        self.assertTrue(cat_box_stardew.is_file())
        self.assertTrue(cat_box_celeste.is_file())
        self.assertTrue(cat_prev_celeste.is_file())

        # Verify IHDR dimensions of generated catalogue PNG == 320x240
        ihdr_w, ihdr_h = struct.unpack(">II", cat_box_celeste.read_bytes()[16:24])
        self.assertEqual((ihdr_w, ihdr_h), (320, 240))

        # Verify non-overwrite skip + custom size override (e.g. 400x300)
        conv2, skip2 = sync_portmaster_catalogue_artwork(self.paths, target_size=(320, 240), overwrite=False)
        self.assertEqual(conv2, 0)
        self.assertGreaterEqual(skip2, 2)

        ok_custom, _ = export_single_portmaster_artwork(
            self.paths, "Celeste", port_dir=cel_dir, target_size=(400, 300), overwrite=True
        )
        self.assertTrue(ok_custom)
        cw, ch = struct.unpack(">II", cat_box_celeste.read_bytes()[16:24])
        self.assertEqual((cw, ch), (400, 300))

        # 4. PySDL2 backend pure-Python image.load + transform.scale + ChronicleApp render
        from src.main import ChronicleApp
        from src.ui.theme import FontBook, UIMetrics

        loaded = sdl_backend.image.load(cat_box_stardew)
        self.assertEqual((loaded.get_width(), loaded.get_height()), (320, 240))
        scaled = sdl_backend.transform.scale(loaded, (48, 36))
        self.assertEqual((scaled.get_width(), scaled.get_height()), (48, 36))

        app = ChronicleApp(dev_mode=True, backend="sdl2", app_dir=self.tmp)
        metrics = UIMetrics(640, 480)
        fonts = FontBook(app.paths.assets_dir, metrics, backend=sdl_backend)
        screen_surf = sdl_backend.Surface((640, 480), sdl_backend.SRCALPHA)
        for tab_idx in (0, 2, 3):
            app.active_tab = tab_idx
            app.render(sdl_backend, screen_surf, metrics, fonts)
        self.assertGreater(len(app._art_surface_cache), 0)

    def test_game_rom_discovery_and_cloud_backup(self) -> None:
        import threading
        from src.main import ChronicleApp
        from src.scanner import ActivityEntry, discover_all_roms, find_rom_for_entry

        # Custom ROM folder name ("Nitendo GBA") with .zip ROM + save file that must NOT be picked up as ROM
        custom_gba = self.paths.sd2_root / "ROMS" / "Nitendo GBA"
        custom_gba.mkdir(parents=True, exist_ok=True)
        zip_rom = custom_gba / "Metroid Fusion (USA).zip"
        zip_rom.write_bytes(b"PK_FAKE_GBA_ZIP" * 100)
        (custom_gba / "Metroid Fusion (USA).srm").write_bytes(b"SAVE_FILE_NOT_ROM")

        roms = discover_all_roms(self.paths)
        rom_paths = [p for p, _, _ in roms]
        self.assertIn(zip_rom, rom_paths)
        self.assertFalse(any(p.suffix == ".srm" for p in rom_paths))
        matched_zip = next((p, name, sys_code) for p, name, sys_code in roms if p == zip_rom)
        self.assertEqual(matched_zip[2], "GBA")

        # Entry lookup finds ROM via custom folder match and excludes PortMaster
        mf_entry = ActivityEntry(game_id="gba__metroid_fusion", game_name="Metroid Fusion", system="GBA", last_played=time.time())
        self.assertEqual(find_rom_for_entry(self.paths, mf_entry), zip_rom)
        pm_entry = ActivityEntry(game_id="portmaster__celeste", game_name="Celeste", system="PORTMASTER", last_played=time.time(), is_portmaster=True)
        self.assertIsNone(find_rom_for_entry(self.paths, pm_entry))

        # Cloud push_rom + batch push_all_roms + cancellation
        self.paths.rclone_conf.write_text("[chronicle_cloud]\ntype = drive\n", encoding="utf-8")
        cloud = CloudSyncManager(self.paths)
        events = []
        ok_up, msg_up = cloud.push_rom(zip_rom, "Metroid Fusion", "GBA", remote="chronicle_cloud:", progress_cb=events.append)
        self.assertTrue(ok_up, msg_up)
        self.assertTrue(events[-1].done and events[-1].ok)
        self.assertEqual(events[-1].ratio, 1.0)

        cancel_ev = threading.Event()
        cancel_ev.set()
        c_events = []
        ok_cancel, msg_cancel = cloud.push_rom(zip_rom, "Metroid Fusion", "GBA", remote="chronicle_cloud:", progress_cb=c_events.append, cancel_event=cancel_ev)
        self.assertFalse(ok_cancel)
        self.assertIn("cancelled", msg_cancel.lower())

        b_events = []
        ok_b, fail_b, _ = cloud.push_all_roms(roms[:3], remote="chronicle_cloud:", progress_cb=b_events.append)
        self.assertEqual(ok_b, 3)
        self.assertEqual(fail_b, 0)
        self.assertTrue(b_events[-1].done and b_events[-1].ratio == 1.0)

        # UI game action modal exposes "Backup ROM to Cloud" for dev sandbox ROMs
        app = ChronicleApp(dev_mode=True, backend="sdl2", app_dir=self.tmp)
        emerald = next(e for e in app.timeline if "Emerald" in e.game_name)
        app._open_game_actions(emerald)
        labels = [lbl for lbl, _ in app.modal_options]
        self.assertTrue(any("Backup ROM to Cloud" in lbl for lbl in labels), labels)


if __name__ == "__main__":
    unittest.main()
