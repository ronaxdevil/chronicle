#!/bin/sh
# HELP: Chronicle - Gaming Journal & Cloud Save Backup
# ICON: chronicle
# GRID: Chronicle

# Source muOS 2606.0 Andromeda runtime helpers when running on-device
if [ -r "/opt/muos/script/var/func.sh" ]; then
    # shellcheck disable=SC1091
    . /opt/muos/script/var/func.sh
fi

# Resolve application directory dynamically (Andromeda MUOS_SHARE_DIR / MUOS_STORE_DIR / $1 / $0)
APP_NAME="Chronicle"
if [ -n "${1:-}" ] && [ -d "$1" ]; then
    APP_DIR="$1"
elif [ -n "${MUOS_STORE_DIR:-}" ] && [ -d "$MUOS_STORE_DIR/application/$APP_NAME" ]; then
    APP_DIR="$MUOS_STORE_DIR/application/$APP_NAME"
elif [ -n "${MUOS_SHARE_DIR:-}" ] && [ -d "$MUOS_SHARE_DIR/application/$APP_NAME" ]; then
    APP_DIR="$MUOS_SHARE_DIR/application/$APP_NAME"
else
    APP_DIR="$(cd "$(dirname "$0")" && pwd)"
fi

export CHRONICLE_APP_DIR="$APP_DIR"
export PYGAME_HIDE_SUPPORT_PROMPT=1
export PYTHONDONTWRITEBYTECODE=1

# Apply muOS Andromeda stage overlay & app setup hooks when available
if command -v SETUP_STAGE_OVERLAY >/dev/null 2>&1; then
    SETUP_STAGE_OVERLAY
fi

if command -v SETUP_APP >/dev/null 2>&1; then
    SETUP_APP "python3" ""
elif command -v SET_VAR >/dev/null 2>&1; then
    SET_VAR "system" "foreground_process" "python3"
fi

# Configure SDL2 environment, gamecontroller DB, and display dimensions for ARM64 handhelds
export PYSDL2_DLL_PATH="/usr/lib"
export SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1
export SDL_ASSERT=always_ignore
export SDL_AUDIODRIVER="${SDL_AUDIODRIVER:-dummy}"

# Guard Mali/RK3576 devices where GLES driver hint may be required
if grep -q "rk3576" /proc/device-tree/compatible 2>/dev/null; then
    for _libmali in /usr/lib/libmali.so /usr/lib/aarch64-linux-gnu/libmali.so; do
        if [ -e "$_libmali" ]; then
            export SDL_VIDEO_EGL_DRIVER="$_libmali"
            export SDL_OPENGL_ES_DRIVER=1
            break
        fi
    done
fi

if [ -z "${SDL_GAMECONTROLLERCONFIG_FILE:-}" ]; then
    for cfg in \
        "/usr/lib/gamecontrollerdb.txt" \
        "/opt/muos/device/current/control/gamecontrollerdb.txt" \
        "/opt/muos/share/info/gamecontrollerdb/gamecontrollerdb.txt" \
        "/mnt/mmc/MUOS/PortMaster/gamecontrollerdb.txt"; do
        if [ -r "$cfg" ]; then
            export SDL_GAMECONTROLLERCONFIG_FILE="$cfg"
            break
        fi
    done
fi

if command -v GET_VAR >/dev/null 2>&1; then
    [ -z "${SCREEN_WIDTH:-}" ] && SCREEN_WIDTH="$(GET_VAR "device" "mux/width" 2>/dev/null || GET_VAR "device" "screen/internal/width" 2>/dev/null || true)"
    [ -z "${SCREEN_HEIGHT:-}" ] && SCREEN_HEIGHT="$(GET_VAR "device" "mux/height" 2>/dev/null || GET_VAR "device" "screen/internal/height" 2>/dev/null || true)"
    export SCREEN_WIDTH SCREEN_HEIGHT
fi

# Ensure bundled ARM64 rclone is executable if present
if [ -f "$APP_DIR/bin/rclone" ] && [ ! -x "$APP_DIR/bin/rclone" ]; then
    chmod +x "$APP_DIR/bin/rclone" 2>/dev/null || true
fi

# Launch Chronicle
cd "$APP_DIR" || exit 1
PYTHON_BIN="$(command -v python3 || command -v python)"

if [ -z "$PYTHON_BIN" ]; then
    echo "Chronicle Error: python3 not found in PATH" >&2
    exit 1
fi

if command -v CAFFEINE >/dev/null 2>&1; then
    CAFFEINE on
fi

"$PYTHON_BIN" -u "$APP_DIR/src/main.py"
EXIT_CODE=$?

if command -v CAFFEINE >/dev/null 2>&1; then
    CAFFEINE off
fi

# Cleanly restore foreground state for muOS frontend
if command -v CONTENT_UNSET >/dev/null 2>&1; then
    CONTENT_UNSET
fi
if command -v SET_VAR >/dev/null 2>&1; then
    SET_VAR "system" "foreground_process" "muxfrontend"
fi

sync
exit "$EXIT_CODE"
