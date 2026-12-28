#!/usr/bin/env bash
# Wrap a PyInstaller onedir macOS build into a DMG (create-dmg from Homebrew).
# Usage: make_dmg.sh <version> <arm64|x86_64>
set -euo pipefail

VERSION="$1"
ARCH="$2"
# onedir + BUNDLE: PyInstaller emits the .app as the top-level bundle dir
# (dist/Vocabloom.app), not a nested dist/Vocabloom/Vocabloom.app.
APP="dist/Vocabloom.app"
OUT="Vocabloom-${VERSION}-macos-${ARCH}.dmg"

if [[ ! -d "$APP" ]]; then
  echo "make_dmg: missing $APP — run pyinstaller first" >&2
  exit 1
fi
command -v create-dmg >/dev/null || { echo "create-dmg not installed (brew install create-dmg)" >&2; exit 1; }

create-dmg \
  --volname "Vocabloom ${VERSION}" \
  --window-size 540 380 \
  --icon-size 96 \
  --app-drop-link 400 170 \
  "$APP" \
  "$OUT"

echo "make_dmg: wrote $OUT"