#!/usr/bin/env bash
set -euo pipefail

# Packages Chronicle into an installable muOS 2606.0 Andromeda .muxapp archive
# Output: dist/Chronicle.muxapp (standard ZIP renamed to .muxapp)

REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"
DIST_DIR="$REPO_ROOT/dist"
OUT_FILE="$DIST_DIR/Chronicle.muxapp"
PYTHON_BIN="$(command -v python3 || command -v python)"

echo "==> Preparing Chronicle.muxapp build from: $REPO_ROOT"

# Ensure shell scripts are executable
chmod +x "$REPO_ROOT/mux_launch.sh"
for sh_file in "$REPO_ROOT/bin/fetch_rclone.sh" "$REPO_ROOT/bin/fetch_deps.sh"; do
    if [ -f "$sh_file" ]; then
        chmod +x "$sh_file"
    fi
done
if [ -f "$REPO_ROOT/bin/rclone" ]; then
    chmod +x "$REPO_ROOT/bin/rclone"
fi

# Regenerate SVG/PNG glyph & grid icons if missing
if { [ ! -f "$REPO_ROOT/glyph/chronicle.svg" ] || [ ! -f "$REPO_ROOT/glyph/chronicle.png" ] || [ ! -f "$REPO_ROOT/grid/chronicle.svg" ] || [ ! -f "$REPO_ROOT/grid/chronicle.png" ]; } && [ -f "$REPO_ROOT/glyph/generate_icon.py" ]; then
    echo "==> Generating glyph/ and grid/ chronicle.svg + chronicle.png..."
    "$PYTHON_BIN" "$REPO_ROOT/glyph/generate_icon.py"
fi

mkdir -p "$DIST_DIR"
rm -f "$OUT_FILE"

# Package into Chronicle/ root inside the archive with preserved POSIX permissions and LF shell scripts
"$PYTHON_BIN" - "$REPO_ROOT" "$OUT_FILE" << 'EOF'
import stat
import struct
import sys
import zipfile
from pathlib import Path

repo_root = Path(sys.argv[1]).resolve()
out_file = Path(sys.argv[2]).resolve()

INCLUDE_FILES = [
    "mux_launch.sh",
    "mux_lang.ini",
    "LICENSE",
    "NOTICE",
    "THIRD-PARTY-NOTICES.md",
    "README.md",
]

INCLUDE_DIRS = [
    "src",
    "config",
    "glyph",
    "grid",
    "bin",
    "assets",
    "deps",
    "licenses",
]

EXCLUDE_NAMES = {
    "__pycache__",
    ".DS_Store",
    "Thumbs.db",
    "rclone.conf",
    "settings.json",
    "journal.json",
    "sync_queue.json",
    "generate_icon.py",
}

EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".log"}

EXECUTABLE_RELPATHS = {
    "mux_launch.sh",
    "bin/fetch_rclone.sh",
    "bin/fetch_deps.sh",
    "bin/rclone",
}


def should_include(path: Path) -> bool:
    if any(part in EXCLUDE_NAMES for part in path.parts):
        return False
    if path.suffix in EXCLUDE_SUFFIXES:
        return False
    return True


def add_file(zf: zipfile.ZipFile, src_path: Path, rel_path: str) -> None:
    arcname = f"Chronicle/{rel_path}"
    data = src_path.read_bytes()
    # Guarantee LF line endings for POSIX shell scripts, INI, and SVG files on muOS
    if src_path.suffix in (".sh", ".ini", ".svg"):
        data = data.replace(b"\r\n", b"\n")
    info = zipfile.ZipInfo(arcname)
    st = src_path.stat()
    mode = stat.S_IMODE(st.st_mode)
    if rel_path in EXECUTABLE_RELPATHS:
        mode = 0o755
    else:
        mode = mode or 0o644
    info.external_attr = (stat.S_IFREG | mode) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    zf.writestr(info, data)


count = 0
with zipfile.ZipFile(out_file, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for rel in INCLUDE_FILES:
        p = repo_root / rel
        if p.is_file():
            add_file(zf, p, rel)
            count += 1

    for folder in INCLUDE_DIRS:
        base = repo_root / folder
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if p.is_file() and should_include(p):
                rel = p.relative_to(repo_root).as_posix()
                add_file(zf, p, rel)
                count += 1

# Verify bundled components & muOS SAFE_ARCHIVE safety constraints
rclone_bin = repo_root / "bin" / "rclone"
rclone_ok = False
if rclone_bin.is_file():
    hdr = rclone_bin.read_bytes()[:20]
    rclone_ok = hdr[:4] == b"\x7fELF" and len(hdr) >= 20 and struct.unpack("<H", hdr[18:20])[0] == 0xB7

print(f"==> Packaged {count} files into {out_file} ({out_file.stat().st_size} bytes)")
print(f"    - ARM64 rclone binary: {'YES' if rclone_ok else 'NO (run ./bin/fetch_rclone.sh)'}")
print(f"    - Bundled PySDL2 (deps/sdl2): {'YES' if (repo_root / 'deps' / 'sdl2').is_dir() else 'NO (run ./bin/fetch_deps.sh)'}")
print(f"    - Bundled TTF fonts: {'YES' if (repo_root / 'assets' / 'fonts' / 'sans-regular.ttf').is_file() else 'NO'}")
print(f"    - App glyph (Andromeda SVG + PNG): SVG={'YES' if (repo_root / 'glyph' / 'chronicle.svg').is_file() else 'NO'}, PNG={'YES' if (repo_root / 'glyph' / 'chronicle.png').is_file() else 'NO'}")
print(f"    - App grid icon (SVG + PNG): SVG={'YES' if (repo_root / 'grid' / 'chronicle.svg').is_file() else 'NO'}, PNG={'YES' if (repo_root / 'grid' / 'chronicle.png').is_file() else 'NO'}")
print(f"    - LICENSE / NOTICE / rclone license: {'YES' if ((repo_root / 'LICENSE').is_file() and (repo_root / 'NOTICE').is_file() and (repo_root / 'licenses' / 'rclone-MIT.txt').is_file()) else 'NO'}")
EOF

echo "==> Done! Copy dist/Chronicle.muxapp to /mnt/mmc/ARCHIVE/ and install via muOS Archive Manager."
