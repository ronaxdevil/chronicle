#!/usr/bin/env bash
set -euo pipefail

# Downloads the official static ARM64 (aarch64) rclone binary for muOS handhelds
# Places it at bin/rclone so build_muxapp.sh bundles it automatically.

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TARGET_BIN="$SCRIPT_DIR/rclone"
RCLONE_URL="https://downloads.rclone.org/rclone-current-linux-arm64.zip"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "==> Downloading static ARM64 rclone from $RCLONE_URL ..."
if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$RCLONE_URL" -o "$TMP_DIR/rclone.zip"
elif command -v wget >/dev/null 2>&1; then
    wget -qO "$TMP_DIR/rclone.zip" "$RCLONE_URL"
else
    echo "Error: curl or wget is required to download rclone." >&2
    exit 1
fi

python3 - "$TMP_DIR/rclone.zip" "$TARGET_BIN" << 'EOF'
import shutil
import sys
import zipfile
from pathlib import Path

zip_path = Path(sys.argv[1])
target_bin = Path(sys.argv[2])

with zipfile.ZipFile(zip_path, "r") as zf:
    for name in zf.namelist():
        if name.endswith("/rclone") or name == "rclone":
            with zf.open(name) as src, open(target_bin, "wb") as dst:
                shutil.copyfileobj(src, dst)
            break
    else:
        raise SystemExit("rclone binary not found inside archive")
EOF

chmod +x "$TARGET_BIN"
echo "==> Installed ARM64 rclone binary to $TARGET_BIN"
