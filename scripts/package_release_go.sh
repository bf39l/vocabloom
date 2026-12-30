#!/usr/bin/env bash
# Release packaging for the Go/Wails v3 app (plan M-G5). Builds the macOS .app
# bundle with wails3 and wraps it in a DMG. Windows exe / Linux AppImage are built
# by CI (release-go.yml) — this script covers the local Mac path only.
#
# Requires the Wails v3 CLI: go install github.com/wailsapp/wails/v3/cmd/wails3@v3.2.0
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GO_DIR="$REPO_ROOT/go"
VERSION="$(grep -m1 'const Version' "$GO_DIR/internal/app/version.go" | sed 's/.*"\(.*\)".*/\1/')"
OUT_DIR="$REPO_ROOT/dist-go"

WAILS3="$HOME/go/bin/wails3"
[ -x "$WAILS3" ] || WAILS3="$(command -v wails3)"

echo "==> wails3 package (version $VERSION)"
cd "$GO_DIR"
"$WAILS3" task package

APP="$GO_DIR/bin/Vocabloom.app"
[ -d "$APP" ] || { echo "ERROR: app bundle missing after build"; exit 1; }

# Bundle the read-only lexical pack (ADR-0001 amended: installers ship the pack
# so users never fetch/build it at runtime). Requires a freshly built pack at
# data/lexicon.sqlite (go run ./cmd/downloadlexicon && go run ./cmd/buildlexicon).
PACK="$REPO_ROOT/data/lexicon.sqlite"
if [ -f "$PACK" ]; then
  cp "$PACK" "$APP/Contents/Resources/lexicon.sqlite"
  echo "pack bundled: $APP"
else
  echo "WARNING: lexical pack not found at $PACK — DMG ships without it"
fi

# Bundle the pinned llama.cpp sidecar (binary + @loader_path dylibs) so the local
# backend works out of the box; ResolveRuntimeBinary finds it under Resources.
RUNTIME_DIR="$REPO_ROOT/tools/llama-b13698"
if [ -f "$RUNTIME_DIR/llama-server" ]; then
  cp -R "$RUNTIME_DIR" "$APP/Contents/Resources/llama-b13698"
  echo "sidecar bundled: $APP"
else
  echo "WARNING: llama-server not found at $RUNTIME_DIR — local backend disabled"
fi

xattr -cr "$APP"
codesign --force --deep --sign - "$APP" >/dev/null
echo "re-signed: $APP"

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
