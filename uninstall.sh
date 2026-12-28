#!/usr/bin/env bash
# Remove what install.sh set up and give Print Screen back to the desktop.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ID="local.linshot.LinShot"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"

PYTHONPATH="$HERE" python3 -m linshot.hotkey remove || true
rm -f "$HOME/.local/bin/linshot" \
      "$DATA/applications/$APP_ID.desktop" \
      "$DATA/icons/hicolor/scalable/apps/$APP_ID.svg"
echo "LinShot uninstalled. Settings remain in ~/.config/linshot (delete if unwanted)."
