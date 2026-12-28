#!/usr/bin/env bash
# Wrap a PyInstaller onedir Linux build into an AppImage (linuxdeploy + appimagetool).
# Usage: make_appimage.sh <version> <x86_64|arm64>
set -euo pipefail

VERSION="$1"
ARCH="$2"
SRC="dist/Vocabloom"
APPDIR="build/AppDir"
OUT="Vocabloom-${VERSION}-linux-${ARCH}.AppImage"

# Upstream asset names use aarch64, not arm64 (a wrong name fetches a 404 page
# that bash then tries to execute — the "Not: command not found" failure mode).
case "$ARCH" in
  arm64) DEPLOY_ARCH="aarch64" ;;
  x86_64) DEPLOY_ARCH="x86_64" ;;
  *) echo "make_appimage: unknown arch $ARCH" >&2; exit 1 ;;
esac

if [[ ! -x "$SRC/Vocabloom" ]]; then
  echo "make_appimage: missing $SRC/Vocabloom — run pyinstaller first" >&2
  exit 1
fi

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
cp -R "$SRC/." "$APPDIR/usr/bin/"

# linuxdeploy refuses desktop files without an Icon= entry; the mark is a
# generated placeholder (packaging/make_icon.py), not finished branding.
uv run python packaging/make_icon.py "$APPDIR/vocabloom.png" 256
mkdir -p "$APPDIR/usr/share/icons/hicolor/256x256/apps" "$APPDIR/usr/share/pixmaps"
cp "$APPDIR/vocabloom.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/vocabloom.png"
cp "$APPDIR/vocabloom.png" "$APPDIR/usr/share/pixmaps/vocabloom.png"

cat > "$APPDIR/vocabloom.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Vocabloom
Comment=Local-first bilingual dictionary with optional AI enrichment
Exec=Vocabloom
Icon=vocabloom
Terminal=false
Categories=Utility;Dictionary;
EOF

mkdir -p build
if [[ ! -x build/linuxdeploy ]]; then
  curl -sSL -o build/linuxdeploy \
    "https://github.com/linuxdeploy/linuxdeploy/releases/download/continuous/linuxdeploy-${DEPLOY_ARCH}.AppImage"
  chmod +x build/linuxdeploy
fi
if [[ ! -x build/appimagetool ]]; then
  curl -sSL -o build/appimagetool \
    "https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-${DEPLOY_ARCH}.AppImage"
  chmod +x build/appimagetool
fi

# linuxdeploy shells out to appimagetool from PATH; both AppImages run without
# FUSE via the extract-and-run env switch (runners lack libfuse2 by default).
export PATH="$PWD/build:$PATH"
export APPIMAGE_EXTRACT_AND_RUN=1

linuxdeploy --appimage-extract-and-run \
  --appdir "$APPDIR" \
  --desktop-file "$APPDIR/vocabloom.desktop" \
  --output appimage

mv -f Vocabloom_*.AppImage "$OUT" 2>/dev/null || mv -f Vocabloom-*.AppImage "$OUT"
echo "make_appimage: wrote $OUT"