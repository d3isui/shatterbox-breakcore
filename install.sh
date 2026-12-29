#!/bin/sh
# Installs Shatterbox for the current user (no root needed):
#   - a private Python environment in ~/.local/share/shatterbox/venv
#   - the `shatterbox` command in ~/.local/bin
#   - a launcher entry and icon for your desktop's app menu
# Run `./install.sh --cli` to skip the desktop app (no Qt download).
# Run `./install.sh --uninstall` to remove everything except your samples.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP="$DATA/shatterbox"
BIN="$HOME/.local/bin"

if [ "${1:-}" = "--uninstall" ]; then
    rm -rf "$APP/venv" "$APP/factory"
    rm -f "$BIN/shatterbox" "$DATA/applications/shatterbox.desktop" "$DATA/icons/hicolor/scalable/apps/shatterbox.svg"
    echo "Removed. Your samples are still in $APP/samples"
    exit 0
fi

EXTRA="[gui]"
[ "${1:-}" = "--cli" ] && EXTRA=""

PY=${PYTHON:-python3}
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
    echo "Shatterbox needs Python 3.10 or newer (found: $("$PY" --version 2>&1))." >&2; exit 1; }
"$PY" -m venv "$APP/venv" || {
    echo "Could not create a virtual environment. On Debian/Ubuntu: sudo apt install python3-venv" >&2; exit 1; }
"$APP/venv/bin/pip" install --quiet --upgrade pip
"$APP/venv/bin/pip" install --quiet "$HERE$EXTRA"

mkdir -p "$BIN"
ln -sf "$APP/venv/bin/shatterbox" "$BIN/shatterbox"
if [ -n "$EXTRA" ]; then
    mkdir -p "$DATA/applications" "$DATA/icons/hicolor/scalable/apps"
    sed "s|^Exec=shatterbox|Exec=$BIN/shatterbox|" "$HERE/shatterbox/data/shatterbox.desktop" > "$DATA/applications/shatterbox.desktop"
    cp "$HERE/shatterbox/data/shatterbox.svg" "$DATA/icons/hicolor/scalable/apps/shatterbox.svg"
fi

"$BIN/shatterbox" samples dir > /dev/null
echo "Installed: $BIN/shatterbox"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "Note: $BIN is not on your PATH. Add it, or run $BIN/shatterbox directly." ;; esac
command -v pacat >/dev/null 2>&1 || command -v pw-cat >/dev/null 2>&1 || command -v aplay >/dev/null 2>&1 || \
    echo "Note: no pacat, pw-cat or aplay found, so playback will not work until one is installed (export still does)."
echo "Try:  shatterbox            (desktop app)"
echo "      shatterbox loop -p mashcore --play"
