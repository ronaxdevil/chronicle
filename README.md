# Chronicle — Gaming Journal, Save Historian & Cloud Backup for muOS

**Chronicle** is a lightweight, zero-daemon personal gaming journal, versioned save historian, and on-demand cloud backup manager built for **muOS (`2606.0 Andromeda`)** ARM64 Linux handhelds (Anbernic RG35XX family, TrimUI Brick / Smart Pro, and compatible devices).

It unifies **RetroArch / emulated games** and **PortMaster PC ports** into one clean, gamepad-driven handheld interface.

## Features

- **Unified Activity Timeline & Offline Stats** — Tracks both RetroArch/emulated sessions and PortMaster PC ports (`PORTMASTER` badge) with playtime, top systems, backup coverage, and backlog progress.
- **Local Save Historian (Vault & Restore)** — Scans RetroArch `.srm`/`.sav`/`.state*` files and packages multi-file PortMaster save folders into timestamped `.tar.gz` snapshots. Keeps the last 3 timestamped versions per game in `MUOS/backup/Chronicle/` (preferring SD2, falling back to SD1) with safe confirmation before restoring.
- **Extensible PortMaster Registry** — Pre-configured for **1,526 PortMaster ports** (audited from `PortsMaster/PortMaster-New`, including *Stardew Valley*, *Celeste*, *Shovel Knight*, *Balatro*, *Undertale*, *TMNT: Shredder's Revenge*, *Hollow Knight*, and more) via `config/portmaster_paths.json`, plus automatic fallback scanning and `.sh` script matching.
- **Backlog & Completion Journal + Screen Snap Cards** — Mark games as `Playing`, `Completed`, `Backlog`, or `Abandoned`, rate 1–5 stars, write notes with a D-Pad On-Screen Keyboard (OSK), and export retro-styled PNG completion cards to `MUOS/screenshot/`.
- **On-Demand Cloud Backup (`rclone`) + Phone-Only QR Setup Wizard** — Zero background daemons. Includes a built-in local web wizard (`http://<device-ip>:8080`) with a scannable on-screen QR code so you can link **Google Drive, Dropbox, OneDrive** (via Local Callback Relay), **MEGA, WebDAV/Nextcloud, or S3** directly from your phone—no PC required. Includes smart conflict protection, versioned `/Chronicle_Backup/Archive/` snapshots, and an offline sync queue.

## Installation on muOS (`2606.0 Andromeda`)

1. Download `Chronicle.muxapp` from Releases (or build it locally with `./build_muxapp.sh`).
2. Copy `Chronicle.muxapp` to `/mnt/mmc/ARCHIVE/` on your SD1 card.
3. On your handheld, open **Applications → Archive Manager** and select `Chronicle.muxapp` to install.
4. Launch **Chronicle** from **Applications**.

### Bundling ARM64 `rclone` & Runtime Dependencies

Before building `Chronicle.muxapp` for your handheld, fetch the static ARM64 `rclone` binary and the pure-Python PySDL2 + DejaVu font runtime bundle (so Chronicle launches natively on muOS even without desktop `pygame` installed):

```sh
./bin/fetch_rclone.sh
./bin/fetch_deps.sh
./build_muxapp.sh
```

## Phone-Only Cloud Setup (No PC Required)

1. Connect your handheld to Wi-Fi and open **Chronicle → Cloud Sync → Setup Cloud (Phone QR)**.
2. Scan the QR code displayed on your handheld with your phone (on the same Wi-Fi network).
3. Choose one of three methods on your phone:
   - **Google Drive / Dropbox / OneDrive (OAuth Relay):** Tap your provider → tap **Sign in** → after tapping *Allow*, copy the `http://127.0.0.1:53682/?...` URL from your phone's address bar → paste it back into Chronicle's wizard. Chronicle finishes authorization locally and writes `config/rclone.conf`.
   - **MEGA / WebDAV / S3 (1-Step Form):** Enter your credentials/endpoint and tap **Connect**.
   - **Power-User Import:** Upload an existing `rclone.conf` file directly.

## Controls

| Handheld Button | Keyboard (`--dev`) | Action |
|---|---|---|
| `D-Pad` | Arrow Keys | Navigate tabs, lists, OSK, modals |
| `A` | `Enter` / `Space` | Confirm / Open game actions |
| `B` | `Esc` / `Backspace` | Back / Cancel |
| `X` | `X` | Sync All Pending Saves |
| `Y` | `Y` | Mark Completed / Context Menu |
| `L1` / `R1` | `Q` / `E` (or `Tab`) | Switch Tabs |
| `START` | `S` | Settings / Export Card |
| `SELECT` | `H` | Help & About |

## Desktop Simulation Mode (`--dev`)

Test Chronicle on Linux, macOS, or Windows with mock RetroArch & PortMaster saves and the local Phone QR Wizard (`http://localhost:8080`):

```sh
pip install -r requirements.txt
python3 src/main.py --dev
```

## Customizing PortMaster Save Paths

Edit `config/portmaster_paths.json` to add any PortMaster game:

```json
"myport": {
  "display_name": "My Port",
  "aliases": ["My Port", "myport"],
  "save_paths": ["savedata", "conf/.local/share/MyPort"]
}
```

## Running Tests

```sh
python3 -m unittest discover -s tests -p "test_*.py" -v
```

## License & Notices

Copyright (c) 2026 **Ronax**. Licensed under the MIT License — see [LICENSE](LICENSE), [NOTICE](NOTICE), and [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) (including [rclone MIT license](licenses/rclone-MIT.txt), [PySDL2](licenses/PySDL2-CC0-or-zlib.txt), and [DejaVu Fonts](licenses/DejaVu-Fonts.txt)).
