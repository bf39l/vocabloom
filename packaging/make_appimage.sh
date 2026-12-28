#!/usr/bin/env bash
# Wrap a PyInstaller onedir Linux build into an AppImage (linuxdeploy + appimagetool).
# Usage: make_appimage.sh <version> <x86_64|arm64>
set -euo pipefail

VERSION="$1"
ARCH="$2"
SRC="dist/Vocabloom"
APPDIR="build/AppDir"
OUT="Vocabloom-${VERSION}-linux-${ARCH}.AppImage"

if [[ ! -x "$SRC/Vocabloom" ]]; then
  echo "make_appimage: missing $SRC/Vocabloom — run pyinstaller first" >&2
  exit 1
fi

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
cp -R "$SRC/." "$APPDIR/usr/bin/"

cat > "$APPDIR/vocabloom.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Vocabloom
Comment=Local-first bilingual dictionary with optional AI enrichment
Exec=Vocabloom
Terminal=false
Categories=Utility;Dictionary;
EOF

# linuxdeploy bundles the Qt plugins it finds in the frozen tree.
if [[ ! -x build/linuxdeploy ]]; then
  mkdir -p build
  curl -sSL -o build/linuxdeploy \
    "https://github.com/linuxdeploy/linuxdeploy/releases/download/continuous/linuxdeploy-${ARCH}.AppImage"
  chmod +x build/linuxdeploy
fi
if [[ ! -x build/appimagetool ]]; then
  curl -sSL -o build/appimagetool \
    "https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-${ARCH}.AppImage"
  chmod +x build/appimagetool
fi

# AppImage runtimes need FUSE at runtime only; --appimage-extract-and-run keeps
# the build itself fuse-free on runners without libfuse2.
./build/linuxdeploy --appimage-extract-and-run \
  --appdir "$APPDIR" \
  --desktop-file "$APPDIR/vocabloom.desktop" \
  --output appimage

mv -f Vocabloom_*.AppImage "$OUT" 2>/dev/null || mv -f Vocabloom-*.AppImage "$OUT"
echo "make_appimage: wrote $OUT"