"""Assemble the self-contained release archive (plan §13 M3 exit criteria).

The archive mirrors a source-checkout root so today's resolution code works
unchanged (settings dev fallbacks: ``data/``, ``tools/``), while keeping the
CC BY-SA lexical pack separable inside ``data/`` with its license text and
attribution notice (§7 obligations; aggregate / separate-work pattern — app
code stays MIT).

Per ADR-0001 (2026-12-26) NO model weights ship in the archive: AI features
are user-initiated — either a Settings download of a pinned manifest profile
(the downloader verifies size+SHA-256 before activation) or the user's own
remote API provider. The archive therefore stays small (~lexical pack + app).

Verification gates (§14 — nothing ships without reproducible pinned provenance):

- llama.cpp runtime tarball verified against its documented SHA-256;
- lexical pack must carry a dataset_version stamp (build_lexicon.py output).
(Model verification is a download-time concern, not a packaging gate.)

Outputs under ``dist/``:

    ai-dictionary-<stamp>/            staged tree (runnable checkout layout)
      data/lexicon.sqlite             CC BY-SA pack + LICENSE text + NOTICE.md
      tools/llama-b13698/             whole runtime bundle incl. dylibs + MIT LICENSE
      licenses/APACHE-2.0.txt         license text for the opt-in downloadable model
      THIRD_PARTY_NOTICES.md          component attribution (bundled + downloadable)
      RELEASE-MANIFEST.json           hashes/sizes/versions of shipped artifacts
      INSTALL.txt                     honest current-state install instructions
    ai-dictionary-<stamp>.tar         only with --tar (plain tar: payload is
                                       dominated by the lexical pack; compression
                                       gains are marginal)

Usage:
    uv run python -m scripts.package_release [--tar] [--out dist]
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sqlite3
import subprocess
import tarfile
from datetime import UTC, datetime
from pathlib import Path

from ai_dictionary.infrastructure.lexicon.repository import read_pack_metadata
from ai_dictionary.infrastructure.runtime.manifest import (
    ModelProfile,
    bundle_profile,
    sha256_of,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
LICENSES_DIR = REPO_ROOT / "src" / "ai_dictionary" / "resources" / "licenses"

#: Pinned llama.cpp runtime (docs/model-evaluation.md → Runtime pinning status).
RUNTIME_TARBALL_NAME = "llama-b13698-bin-macos-arm64.tar.gz"
RUNTIME_DIR_NAME = "llama-b13698"
RUNTIME_ASSET_SHA256 = "d144adfb2f1e3d5854db659e43c958ee292e79e365831a5c3493d51d09a3d126"

#: Canonical lexical source pins (docs/data-licenses.md → Pinned source artifacts).
CC_CEDICT_SOURCE_URL = "https://www.mdbg.net/chinese/export/cedict/cedict_1_0_ts_utf-8_mdbg.txt.gz"
ECDICT_SOURCE_URL = (
    "https://raw.githubusercontent.com/skywind3000/ECDICT/"
    "39cfb9672c0906b63569e0453c2e6abfb9ab182a/ecdict.csv"
)


# -- small helpers -------------------------------------------------------------------


def _git_info() -> tuple[str, bool]:
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=REPO_ROOT
    ).stdout.strip()
    dirty_out = subprocess.run(
        ["git", "status", "--porcelain"], capture_output=True, text=True, cwd=REPO_ROOT
    ).stdout.strip()
    return commit or "unknown", bool(dirty_out)


def _runtime_version(binary: Path) -> str:
    try:
        out = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=15)
        first_line = (out.stdout or out.stderr).strip().splitlines()
        return first_line[0] if first_line else "unknown"
    except OSError, subprocess.SubprocessError:
        return "unknown"


def _entry_count(pack_path: Path) -> int | None:
    try:
        conn = sqlite3.connect(f"file:{pack_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        row = conn.execute("SELECT COUNT(*) FROM entries").fetchone()
        return int(row[0]) if row is not None else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


# -- generated documents (pure; unit-tested) -------------------------------------------


def build_lexicon_notice(metadata: dict[str, str], *, stamp: str, entry_count: int | None) -> str:
    """Attribution notice shipped INSIDE the lexical pack (§7 obligation 1)."""
    dataset_version = metadata.get("dataset_version", "unstamped")
    built_at = metadata.get("built_at_utc", "unknown")
    cc_sha = metadata.get("cc_cedict_sha256", "unpinned")
    ec_sha = metadata.get("ecdict_sha256", "unpinned")
    count_line = f"{entry_count:,}" if entry_count is not None else "unknown"
    # Table rows pre-built: the pinned source URLs exceed line-length limits
    # inside the template literal; output markdown is identical.
    cc_row = (
        f"| CC-CEDICT | {CC_CEDICT_SOURCE_URL} "
        "(MDBG canonical export; CEDICT © 1997–1998 Paul Andrew Denisowski) "
        f"| CC BY-SA 4.0 | `{cc_sha}` |"
    )
    ec_row = (
        f"| ECDICT | {ECDICT_SOURCE_URL} (commit 39cfb967…) "
        "| MIT (repo), © 2025 Linwei (skywind3000) "
        f"| `{ec_sha}` |"
    )
    return f"""# Lexical pack notice — Vocabloom release {stamp}

This directory contains the lexical pack (``lexicon.sqlite``), a derived work
distributed under the Creative Commons Attribution-ShareAlike 4.0 International
(CC BY-SA 4.0). The full license text ships alongside this notice as
``LICENSE-CC-BY-SA-4.0.txt``; application code is MIT and remains a separate
work (aggregate / separate-work pattern — see docs/data-licenses.md in the
source repository).

## Sources (pinned at build time)

| Dataset | Source | License | Pinned artifact SHA-256 |
|---|---|---|---|
{cc_row}
{ec_row}

- dataset_version: `{dataset_version}`
- built_at_utc: {built_at}
- entries imported: {count_line}

## ECDICT provenance caveat

ECDICT's repository license is MIT with no separate data-license notice. Its
CSV content shows compilation markers (`[网络]` web-scrape tags, bracketed
domain labels) from mixed upstream sources **without field-level rights
documentation**; residual uncertainty is recorded in THIRD_PARTY_NOTICES.md at
the archive root (user decision 2026-12-25: include with attribution + caveat).
The pack is swappable if a rights issue ever surfaces.

## Transformation rules (summary)

- Unicode NFC normalization; casefold fold keys for lookup — original headwords preserved.
- CC-CEDICT lines parsed as `TRAD SIMP [pinyin] /def1/def2/`; only `/` splits senses.
- ECDICT: exchange codes p/d/i/3/r/t/s → inflections table; lemma code 0; literal
  backslash-n sense separators unescaped to real newlines.
- Single `ipa` field — dialect splits are never fabricated (plan §7).
- Malformed records rejected at build time and counted in build stats; provenance
  fields (`source_id`, dataset version) are assigned at import, never by models.
"""


def build_third_party_notices(
    model: ModelProfile, *, runtime_version: str, dataset_version: str, stamp: str
) -> str:
    """Archive-root attribution for bundled AND downloadable components (§14)."""
    return f"""# Third-party notices — Vocabloom release {stamp}

## Model weights (user-initiated download — NOT bundled)

Per ADR-0001 this archive ships no model weights. The recommended profile the
Settings download button offers is attributed here so licensing travels with
the app regardless of when/whether a user downloads:

Qwen3-4B base model — the Qwen team, Alibaba Group. Licensed under the Apache
License 2.0; full text at ``licenses/APACHE-2.0.txt``.

GGUF conversion: `unsloth/Qwen3-4B-GGUF` @ revision `{model.revision}`
(file `{model.filename}`, SHA-256 `{model.expected_sha256}`,
{model.expected_size:,} bytes, Q3_K_XL dynamic quantization). Selected after
passing lookup + translation quality gates with honest behavior requirements
(evaluation evidence: docs/model-evaluation.md in the source repository).
The in-app downloader verifies size and SHA-256 against these pins before
activating any artifact.

## Remote AI providers (user-configured)

Users may instead configure their own API provider (OpenAI, Anthropic or other
standard endpoints). Requests — including dictionary queries sent for
enrichment/translation — go only to the configured provider under that
provider's terms; API keys are stored locally and never logged. The application
carries no license obligations for third-party provider services.

## Inference runtime (bundled)

llama.cpp build b13698 — MIT License; the license copy ships inside the bundle
at ``tools/llama-b13698/LICENSE``. Version string: {runtime_version}. Source
asset `{RUNTIME_TARBALL_NAME}`, SHA-256 `{RUNTIME_ASSET_SHA256}` (verified at
packaging time against docs/model-evaluation.md pinning status).

## Lexical data (bundled)

The lexical pack in ``data/`` is a separate CC BY-SA 4.0 work — see
``data/NOTICE.md`` and ``data/LICENSE-CC-BY-SA-4.0.txt``. Share-alike applies to
derived dictionary/search files; dataset_version `{dataset_version}`.

## Online retrieval (NOT bundled)

English Wiktionary content is fetched on demand only under explicit user opt-in,
with per-result attribution (title / link / date / license). No Wiktionary
content is redistributed in this archive; obligations are documented in
docs/retrieval-sources.md in the source repository.

## Application code

MIT License — see ``LICENSE`` at the archive root.

## Python dependencies

The GUI toolkit PySide6 is used under the GNU Lesser General Public License
(LGPL-3.0). Other runtime dependencies carry permissive licenses; authoritative
terms are in each package's metadata within the synced environment (`uv sync`).
"""


def write_install_txt(stamp: str) -> str:
    return f"""Vocabloom {stamp} — installation instructions (macOS arm64)

This archive is a self-contained, checkout-style release: application source,
the pinned llama.cpp inference runtime and the CC BY-SA lexical pack ship
together (~250 MB). Per ADR-0001 no model weights are bundled — AI features
are opt-in (see Notes).

Requirements
  - macOS on Apple Silicon (arm64) — this build's runtime is arm64-only.
  - uv (https://docs.astral.sh/uv/) — installs Python 3.15 automatically, or
    any Python 3.15+ toolchain.

Install & run
  1. Unpack this archive anywhere and cd into it.
  2. uv sync
  3. uv run vocabloom   (or: uv run python -m ai_dictionary)

Notes
  - The dictionary works fully offline out of the box (~896k entries); no AI
    feature downloads anything unless you choose it.
  - AI enrichment/translation is opt-in, two ways (Settings):
      a) download the recommended local model (~2.1 GB; verified against its
         pinned SHA-256 before activation; runs as a local llama-server sidecar
         over a UNIX domain socket — no TCP port is bound), or
      b) configure your own API provider (OpenAI, Anthropic or other
         OpenAI-compatible endpoints) with your own API key.
  - Online retrieval (Wiktionary) is OFF by default; enable it under Sources &
    privacy for web-sourced explanations of unknown words.
  - This unsigned archive install is the supported path — the project does not
    distribute through the Mac App Store (ADR-0001), so there is no signed .app.

Provenance: RELEASE-MANIFEST.json records hashes/versions of every bundled
artifact; THIRD_PARTY_NOTICES.md and data/NOTICE.md carry license obligations.
"""


def build_manifest(
    *,
    stamp: str,
    model: ModelProfile,
    runtime_version: str,
    dataset_version: str,
    entry_count: int | None,
    artifacts: list[dict[str, object]],
) -> dict[str, object]:
    commit, dirty = _git_info()
    return {
        "schema": 1,
        "release_stamp": stamp,
        "generated_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": commit,
        "git_dirty": dirty,
        "platform": platform.platform(),
        # ADR-0001: pins describe the user-initiated download profile, not a
        # shipped artifact — bundled=False is the regression guard.
        "model": {
            "bundled": False,
            "acquisition": "user-initiated Settings download (ADR-0001)",
            "profile_id": model.profile_id,
            "repo": model.repo,
            "revision": model.revision,
            "filename": model.filename,
            "expected_size": model.expected_size,
            "sha256": model.expected_sha256,
            "license_id": model.license_id,
        },
        "runtime": {
            "asset": RUNTIME_TARBALL_NAME,
            "asset_sha256": RUNTIME_ASSET_SHA256,
            "version_string": runtime_version,
        },
        "lexicon": {
            "dataset_version": dataset_version,
            "entries": entry_count,
        },
        "artifacts": artifacts,
    }


def _hash_artifacts(stage: Path, rel_paths: list[str]) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for rel in rel_paths:
        path = stage / rel
        entries.append({"path": rel, "sha256": sha256_of(path), "size": path.stat().st_size})
    return entries


# -- orchestration ----------------------------------------------------------------------


def stage_release(out_dir: Path, *, make_tar: bool = False) -> Path:
    """Verify every input against its pin, then assemble the staged release."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    # ADR-0001: pins are recorded for the opt-in download profile; no GGUF is
    # staged, so there is nothing local to verify at packaging time.
    model = bundle_profile()
    runtime_tarball = REPO_ROOT / "tools" / RUNTIME_TARBALL_NAME
    runtime_dir = REPO_ROOT / "tools" / RUNTIME_DIR_NAME
    lexicon_src = REPO_ROOT / "data" / "lexicon.sqlite"

    # -- §14 verification gates -------------------------------------------------
    if not runtime_tarball.is_file() or sha256_of(runtime_tarball) != RUNTIME_ASSET_SHA256:
        raise SystemExit(
            f"runtime tarball missing or hash mismatch: {runtime_tarball} "
            "(see docs/model-evaluation.md → Runtime pinning status)"
        )
    metadata = read_pack_metadata(lexicon_src)
    dataset_version = metadata.get("dataset_version")
    if not dataset_version:
        raise SystemExit(
            "lexical pack has no dataset_version stamp — run "
            "`uv run python -m scripts.build_lexicon` first"
        )

    stage = out_dir / f"ai-dictionary-{stamp}"
    if stage.exists():
        raise SystemExit(f"staging directory already exists: {stage}")
    stage.mkdir(parents=True)

    # App source = tracked files only (reproducible); internal memory notes never ship.
    tracked_raw = subprocess.run(
        ["git", "ls-files", "-z"], capture_output=True, check=True, cwd=REPO_ROOT
    ).stdout.decode()
    for rel in filter(None, tracked_raw.split("\0")):
        if rel.startswith(".memory/"):
            continue
        src = REPO_ROOT / rel
        dst = stage / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    # Lexical pack: separate CC BY-SA artifact with license + notice inside.
    (stage / "data").mkdir()
    shutil.copy2(lexicon_src, stage / "data" / "lexicon.sqlite")
    shutil.copy2(
        LICENSES_DIR / "CC-BY-SA-4.0.txt",
        stage / "data" / "LICENSE-CC-BY-SA-4.0.txt",
    )
    entry_count = _entry_count(lexicon_src)
    (stage / "data" / "NOTICE.md").write_text(
        build_lexicon_notice(metadata, stamp=stamp, entry_count=entry_count),
        encoding="utf-8",
    )

    # No model staging (ADR-0001): weights are user-initiated downloads via the
    # Settings UI; the downloader verifies pins before activation.

    # Runtime: whole bundle (dylibs + MIT LICENSE), symlinks preserved.
    runtime_dst = stage / "tools" / RUNTIME_DIR_NAME
    shutil.copytree(runtime_dir, runtime_dst, symlinks=True)

    # Notices, manifest, install instructions.
    runtime_version = _runtime_version(runtime_dst / "llama-server")
    (stage / "licenses").mkdir()
    shutil.copy2(LICENSES_DIR / "APACHE-2.0.txt", stage / "licenses" / "APACHE-2.0.txt")
    (stage / "THIRD_PARTY_NOTICES.md").write_text(
        build_third_party_notices(
            model,
            runtime_version=runtime_version,
            dataset_version=dataset_version,
            stamp=stamp,
        ),
        encoding="utf-8",
    )
    (stage / "INSTALL.txt").write_text(write_install_txt(stamp), encoding="utf-8")

    manifest = build_manifest(
        stamp=stamp,
        model=model,
        runtime_version=runtime_version,
        dataset_version=dataset_version,
        entry_count=entry_count,
        artifacts=_hash_artifacts(
            stage,
            [
                "data/lexicon.sqlite",
                "THIRD_PARTY_NOTICES.md",
                "data/NOTICE.md",
            ],
        ),
    )
    (stage / "RELEASE-MANIFEST.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    if make_tar:
        # Plain tar on purpose: payload is dominated by the lexical pack and
        # compression gains are marginal for a ~250 MB tree.
        tar_path = out_dir / f"{stage.name}.tar"
        with tarfile.open(tar_path, "w") as archive:
            archive.add(stage, arcname=stage.name)
        print(f"[pack] archive: {tar_path}", flush=True)

    return stage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Assemble the self-contained release archive")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "dist", help="output directory")
    parser.add_argument(
        "--tar", action="store_true", help="also produce a .tar archive of the staged tree"
    )
    args = parser.parse_args(argv)

    stage = stage_release(args.out, make_tar=args.tar)
    print(f"[pack] staged release: {stage}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
