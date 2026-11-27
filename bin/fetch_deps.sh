#!/usr/bin/env bash
set -euo pipefail

# Downloads pure-Python PySDL2 (into deps/sdl2/) and DejaVu TTF fonts (into assets/fonts/)
# so Chronicle.muxapp runs out-of-the-box on muOS handhelds without Pygame installed.

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

# 1. Pure-Python PySDL2 wheel -> deps/sdl2
echo "==> Fetching pure-Python PySDL2 into deps/sdl2 ..."
python3 -m pip download --quiet --no-deps --only-binary=:all: pysdl2 -d "$TMP_DIR/whl"
python3 - "$TMP_DIR/whl" "$REPO_ROOT/deps" << 'EOF'
import shutil, sys, zipfile
from pathlib import Path

whl = next(Path(sys.argv[1]).glob("PySDL2-*.whl"))
deps_dir = Path(sys.argv[2])
target_sdl2 = deps_dir / "sdl2"
if target_sdl2.exists():
    shutil.rmtree(target_sdl2)

with zipfile.ZipFile(whl, "r") as zf:
    for member in zf.namelist():
        if not member.startswith("sdl2/"):
            continue
        if member.startswith(("sdl2/test/", "sdl2/examples/")) or member.endswith("/"):
            continue
        dest = deps_dir / member
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(member) as src, open(dest, "wb") as dst:
            shutil.copyfileobj(src, dst)
print(f"Installed PySDL2 into {target_sdl2}")
EOF

# 2. DejaVu Sans + Mono fonts -> assets/fonts
DEJAVU_URL="https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/dejavu-fonts-ttf-2.37.zip"
echo "==> Fetching DejaVu TTF fonts into assets/fonts ..."
if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$DEJAVU_URL" -o "$TMP_DIR/dejavu.zip"
elif command -v wget >/dev/null 2>&1; then
    wget -qO "$TMP_DIR/dejavu.zip" "$DEJAVU_URL"
else
    echo "Error: curl or wget is required." >&2
    exit 1
fi

python3 - "$TMP_DIR/dejavu.zip" "$REPO_ROOT/assets/fonts" "$REPO_ROOT/licenses" << 'EOF'
import shutil, sys, zipfile
from pathlib import Path

zf_path = Path(sys.argv[1])
fonts_dir = Path(sys.argv[2])
lic_dir = Path(sys.argv[3])
fonts_dir.mkdir(parents=True, exist_ok=True)
lic_dir.mkdir(parents=True, exist_ok=True)
mapping = {
    "DejaVuSans.ttf": "sans-regular.ttf",
    "DejaVuSans-Bold.ttf": "sans-bold.ttf",
    "DejaVuSansMono.ttf": "mono-regular.ttf",
    "LICENSE": "DejaVu-LICENSE.txt",
}
with zipfile.ZipFile(zf_path, "r") as zf:
    for member in zf.namelist():
        name = Path(member).name
        if name in mapping and not member.endswith("/"):
            out = fonts_dir / mapping[name]
            with zf.open(member) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
            if name == "LICENSE":
                shutil.copy2(out, lic_dir / "DejaVu-Fonts.txt")
            print(f"Installed {out.name}")
EOF
