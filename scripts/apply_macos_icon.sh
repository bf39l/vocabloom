#!/usr/bin/env bash
# Replace the wails-generated bundle icon with the product icon (parity with the
# Qt implementation's branding) and re-apply the ad-hoc signature, which resource
# replacement invalidates. Used by package_release_go.sh and local rebuilds.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="${1:-$REPO_ROOT/go/build/bin/vocabloom.app}"
ICNS="$REPO_ROOT/src/vocabloom/resources/icons/Vocabloom.icns"

[ -d "$APP" ] || { echo "ERROR: app bundle not found at $APP"; exit 1; }
[ -f "$ICNS" ] || { echo "ERROR: product icon missing at $ICNS"; exit 1; }

cp "$ICNS" "$APP/Contents/Resources/iconfile.icns"
codesign --force --deep --sign - "$APP" >/dev/null
echo "icon applied + re-signed: $APP"
