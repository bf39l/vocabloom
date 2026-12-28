#!/usr/bin/env bash
# Build the macOS arm64 DMG locally and attach it to a release tag.
#
# Why this exists: GitHub's hosted macOS pool queues (and sometimes cancels)
# jobs during congestion, which stalled releases repeatedly on 2026-12-28. This
# machine is macos-arm64, so the DMG can be built here in minutes instead.
# Linux/Windows artifacts still come from CI; macOS CI tests stay advisory.
#
# Usage: scripts/build_release_macos.sh <tag>   (e.g. v0.1.0)
set -euo pipefail

TAG="${1:?usage: build_release_macos.sh <tag e.g. v0.1.0>}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# The frozen bundle embeds these; a release DMG missing either is broken, so
# fail loudly instead of shipping a silently degraded installer.
[[ -f tools/llama-b13698/llama-server ]] || {
  echo "build_release_macos: missing tools/llama-b13698/llama-server (pinned runtime)" >&2
  exit 1
}
[[ -f data/lexicon.sqlite ]] || {
  echo "build_release_macos: missing data/lexicon.sqlite — run scripts/build_lexicon.py first" >&2
  exit 1
}

uv sync --all-groups
uv run pyinstaller packaging/vocabloom.spec --noconfirm
bash packaging/make_dmg.sh "$TAG" arm64

DMG="Vocabloom-${TAG}-macos-arm64.dmg"
[[ -f "$DMG" ]] || { echo "build_release_macos: $DMG not produced" >&2; exit 1; }
gh release upload "$TAG" "$DMG" --clobber
echo "build_release_macos: attached $DMG to $TAG"