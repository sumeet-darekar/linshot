#!/usr/bin/env bash
# Build dist/linshot_<version>_all.deb, the direct-install package for
# Debian / Ubuntu.  Needs only dpkg-deb.   Usage: packaging/build-deb.sh
set -euo pipefail
umask 022

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_ID="local.linshot.LinShot"
VERSION="$(PYTHONPATH="$HERE" python3 -c 'import linshot; print(linshot.__version__)')"
MAINTAINER="${MAINTAINER:-$(git -C "$HERE" config user.name) <$(git -C "$HERE" config user.email)>}"
HOMEPAGE="${HOMEPAGE:-https://github.com/sumeet-darekar/linshot}"
OUT="$HERE/dist"
DEB="$OUT/linshot_${VERSION}_all.deb"

STAGE="$(mktemp -d)"
trap 'rm -rf "${STAGE:?}"' EXIT
ROOT="$STAGE/linshot"

# --- files -------------------------------------------------------------------
install -d "$ROOT/DEBIAN" \
           "$ROOT/usr/bin" \
           "$ROOT/usr/lib/python3/dist-packages/linshot" \
           "$ROOT/usr/share/applications" \
           "$ROOT/usr/share/icons/hicolor/scalable/apps" \
           "$ROOT/usr/share/doc/linshot"
install -m 644 "$HERE"/linshot/*.py "$ROOT/usr/lib/python3/dist-packages/linshot/"
install -m 644 "$HERE/data/linshot.svg" \
               "$ROOT/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg"
install -m 644 "$HERE/README.md" "$ROOT/usr/share/doc/linshot/README.md"
install -m 644 "$HERE/LICENSE" "$ROOT/usr/share/doc/linshot/copyright"

cat > "$ROOT/usr/bin/linshot" <<'EOF'
#!/bin/sh
exec python3 -m linshot "$@"
EOF
chmod 755 "$ROOT/usr/bin/linshot"

cat > "$ROOT/usr/share/applications/$APP_ID.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LinShot
Comment=Capture, annotate or record a region of the screen
Exec=/usr/bin/linshot
Icon=$APP_ID
Terminal=false
Categories=Utility;
Keywords=screenshot;capture;annotate;blur;record;screencast;video;
StartupNotify=false
Actions=bind-key;unbind-key;

[Desktop Action bind-key]
Name=Use the Print Screen key
Exec=/usr/bin/linshot --bind-key

[Desktop Action unbind-key]
Name=Give Print Screen back to the desktop
Exec=/usr/bin/linshot --unbind-key
EOF

# --- control -----------------------------------------------------------------
SIZE_KB="$(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)"
cat > "$ROOT/DEBIAN/control" <<EOF
Package: linshot
Version: $VERSION
Section: graphics
Priority: optional
Architecture: all
Maintainer: $MAINTAINER
Installed-Size: $SIZE_KB
Depends: python3 (>= 3.8), python3-gi, python3-gi-cairo, python3-cairo, python3-numpy, python3-pil, gir1.2-gtk-4.0, gir1.2-pango-1.0
Recommends: xdg-desktop-portal, libnotify-bin, gir1.2-gstreamer-1.0, gstreamer1.0-pipewire, gstreamer1.0-plugins-good, gstreamer1.0-plugins-ugly, gstreamer1.0-libav, libgtk-4-media-gstreamer
Homepage: $HOMEPAGE
Description: Screenshot and screen recording tool with in-place annotation
 LinShot freezes the screen, lets you drag a region and annotate it right
 there: boxes, arrows, text, comments, step numbers, highlighter, blur and
 pixelate. The result is copied to the clipboard or saved, or the region is
 recorded as a video with the annotations burned in.
 .
 Works on Wayland and X11 through the XDG desktop portals. The recommended
 GStreamer packages are only needed for screen recording.
EOF

cat > "$ROOT/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ] && [ -z "$2" ]; then
    echo "LinShot installed. To open it with the Print Screen key, run as your"
    echo "own user (not root):   linshot --bind-key"
fi
EOF
chmod 755 "$ROOT/DEBIAN/postinst"

(cd "$ROOT" && find usr -type f -exec md5sum {} + | sort -k2) > "$ROOT/DEBIAN/md5sums"
chmod 644 "$ROOT/DEBIAN/control" "$ROOT/DEBIAN/md5sums"

# --- build -------------------------------------------------------------------
mkdir -p "$OUT"
dpkg-deb --root-owner-group --build "$ROOT" "$DEB" >/dev/null
echo "$DEB"
