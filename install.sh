#!/usr/bin/env bash
# Install LinShot for the current user and bind it to the Print Screen key.
# Nothing is copied: the launcher points at this source tree, so edits to the
# code take effect immediately.  Undo everything with ./uninstall.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ID="local.linshot.LinShot"
BIN_DIR="$HOME/.local/bin"
BIN="$BIN_DIR/linshot"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"

echo "==> Checking dependencies"
if ! python3 - <<'EOF'
import sys
missing = []
try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Gtk, PangoCairo  # noqa: F401
    gi.require_foreign("cairo")
except Exception as exc:  # noqa: BLE001
    missing.append("GTK 4 / PyGObject (%s)" % exc)
for mod in ("cairo", "numpy", "PIL"):
    try:
        __import__(mod)
    except ImportError:
        missing.append(mod)
if missing:
    print("    missing: " + ", ".join(missing))
    sys.exit(1)
EOF
then
    cat <<'EOF'

Install the missing pieces first, e.g. on Ubuntu / Debian:
  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 \
                   python3-cairo python3-numpy python3-pil
Fedora:
  sudo dnf install python3-gobject gtk4 python3-cairo python3-numpy python3-pillow
EOF
    exit 1
fi
echo "    ok"

echo "==> Checking screen recording support (optional)"
if ! PYTHONPATH="$HERE" python3 - <<'EOF'
import sys
try:
    from linshot import record
    missing = record.missing_parts()
except Exception as exc:  # noqa: BLE001
    missing = ["GStreamer for Python (%s)" % exc]
if missing:
    print("    missing: " + ", ".join(missing))
    sys.exit(1)
print("    ok (%s)" % record.pick_format()["name"])
EOF
then
    cat <<'EOF'
    Screenshots work without it. For recording, on Ubuntu / Debian:
      sudo apt install gir1.2-gstreamer-1.0 gstreamer1.0-pipewire \
                       gstreamer1.0-plugins-good gstreamer1.0-plugins-ugly
EOF
fi

echo "==> Installing launcher: $BIN"
mkdir -p "$BIN_DIR"
cat > "$BIN" <<EOF
#!/bin/sh
exec env PYTHONPATH="$HERE\${PYTHONPATH:+:\$PYTHONPATH}" python3 -m linshot "\$@"
EOF
chmod +x "$BIN"

echo "==> Installing desktop entry and icon"
mkdir -p "$DATA/applications" "$DATA/icons/hicolor/scalable/apps"
cp "$HERE/data/linshot.svg" "$DATA/icons/hicolor/scalable/apps/$APP_ID.svg"
cat > "$DATA/applications/$APP_ID.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LinShot
Comment=Capture, annotate or record a region of the screen
Exec=$BIN
Icon=$APP_ID
Terminal=false
Categories=Utility;
Keywords=screenshot;capture;annotate;blur;record;screencast;video;
StartupNotify=false
EOF
command -v update-desktop-database >/dev/null 2>&1 && \
    update-desktop-database "$DATA/applications" >/dev/null 2>&1 || true

echo "==> Binding the Print Screen key"
if ! PYTHONPATH="$HERE" python3 -m linshot.hotkey install "$BIN"; then
    cat <<EOF
    This desktop has no GNOME shortcut settings. Bind the key yourself, e.g.
      KDE:   System Settings > Shortcuts > add command:  $BIN
      sway:  bindsym Print exec $BIN
      i3:    bindsym Print exec --no-startup-id $BIN
EOF
fi

cat <<'EOF'

Done. Press Print Screen to try it.
The first time, a small LinShot window asks for screenshot permission:
click Continue, then choose "Allow" in the system prompt.
EOF
