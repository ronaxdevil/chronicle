# Third-Party Notices

**Chronicle** (`Copyright (c) 2026 Ronax`, MIT License) bundles the following third-party components in `Chronicle.muxapp`. Each component retains its own copyright and license terms; full texts are included in `licenses/`.

| Component | Location in Package | Copyright & License | License File |
|---|---|---|---|
| [rclone](https://github.com/rclone/rclone) (`linux-arm64` static binary) | `bin/rclone` | Copyright (C) 2012 Nick Craig-Wood — MIT License | [licenses/rclone-MIT.txt](licenses/rclone-MIT.txt) |
| [PySDL2](https://github.com/py-sdl/py-sdl2) (pure-Python SDL2 bindings) | `deps/sdl2/` | Public Domain / CC0-1.0 or zlib License, © 2012–2020 Marcus von Appen | [licenses/PySDL2-CC0-or-zlib.txt](licenses/PySDL2-CC0-or-zlib.txt) |
| [DejaVu Fonts](https://dejavu-fonts.github.io/) (`Sans`, `Sans-Bold`, `SansMono`) | `assets/fonts/` | Bitstream Vera / Arev / Public Domain License | [licenses/DejaVu-Fonts.txt](licenses/DejaVu-Fonts.txt) |

## Host & Optional Desktop Dependencies (Not Bundled)

- **muOS Runtime:** Uses Python 3, SDL2, and SDL2_ttf provided by MustardOS (`2606.0 Andromeda`) on the device.
- **Desktop Dev Simulation (`--dev`):** Optionally uses [pygame-ce](https://pyga.me/) (LGPL-2.1) and [Pillow](https://python-pillow.org/) (HPND / MIT-CMU) when running on PC/Mac.
- **PortMaster Save Registry (`config/portmaster_paths.json`):** Save directory mappings incorporate audited paths from [PortsMaster/PortMaster-New](https://github.com/PortsMaster/PortMaster-New).
