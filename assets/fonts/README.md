# Fonts

Chronicle automatically discovers crisp sans-serif and monospace fonts from:
1. This folder (`assets/fonts/`)
2. muOS theme & system font directories (`/opt/muos/share/font/`, `/usr/share/fonts/`)
3. Pygame's built-in default font fallback (zero-crash guarantee)

To customize typography, drop any `.ttf` or `.otf` files here named:
- `sans-regular.ttf` / `sans-bold.ttf` (recommended: **Atkinson Hyperlegible** or **Inter**)
- `mono-regular.ttf` (recommended: **JetBrains Mono** or **DejaVu Sans Mono**)
