#!/usr/bin/env bash
# Release packaging for the Go/Wails app (plan M-G5). Builds the platform artifact
# with wails and wraps it in a DMG on macOS. Windows MSI / Linux AppImage are built
# by CI (release.yml) — this script covers the local Mac path only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GO_DIR="$REPO_ROOT/go"
VERSION="$(grep -m1 'const Version' "$GO_DIR/internal/app/version.go" | sed 's/.*"\(.*\)".*/\1/')"
OUT_DIR="$REPO_ROOT/dist-go"

WAILS="$HOME/go/bin/wails"
[ -x "$WAILS" ] || WAILS="$(command -v wails)"

echo "==> wails build (version $VERSION)"
cd "$GO_DIR"
"$WAILS" build -platform darwin/universal 2>/dev/null || "$WAILS" build

APP="$GO_DIR/build/bin/vocabloom.app"
[ -d "$APP" ] || { echo "ERROR: app bundle missing after build"; exit 1; }

mkdir -p "$OUT_DIR"
DMG="$OUT_DIR/Vocabloom-$VERSION.dmg"
rm -f "$DMG"

echo "==> creating DMG"
STAGE="$(mktemp -d)"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "Vocabloom $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"

echo "==> verifying DMG structure"
codesign --verify --deep --strict "$APP" 2>&1 | head -2 || true
hdiutil verify "$DMG" >/dev/null && echo "DMG verified: $DMG"
ls -lh "$DMG"
