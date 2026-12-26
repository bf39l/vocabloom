"""Unit tests for the M3 release-packaging documents (plan §13/§14).

The pure generators (lexicon notice, third-party notices, install text,
release manifest) are tested here; full staging runs against real artifacts as
a local integration step — CI never copies multi-GB files. Obligations checked:
CC BY-SA attribution inside the pack, ECDICT caveat, pinned provenance values,
bundled-component licensing coverage.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import cast

from scripts.package_release import (
    CC_CEDICT_SOURCE_URL,
    ECDICT_SOURCE_URL,
    RUNTIME_ASSET_SHA256,
    build_lexicon_notice,
    build_manifest,
    build_third_party_notices,
    write_install_txt,
)

from ai_dictionary.infrastructure.runtime.manifest import ModelProfile

_METADATA = {
    "dataset_version": "20261225-cc73abb1a8-ecd1ecbdf9",
    "built_at_utc": "2026-12-25T12:00:00Z",
    "cc_cedict_sha256": "73abb1a8" + "0" * 56,
    "ecdict_sha256": "d1ecbdf9" + "0" * 56,
}

_MODEL = ModelProfile(
    profile_id="qwen3-4b-ud-q3kxl",
    repo="unsloth/Qwen3-4B-GGUF",
    revision="22c9fc8a8c7700b76a1789366280a6a5a1ad1120",
    filename="Qwen3-4B-UD-Q3_K_XL.gguf",
    expected_size=2_131_692_832,
    expected_sha256="fd11f2a0" + "0" * 56,
    license_id="apache-2.0",
    notes="test fixture",
)


# -- lexicon notice (§7 packaging obligations) ------------------------------------------


def test_lexicon_notice_carries_attribution_and_caveat() -> None:
    notice = build_lexicon_notice(_METADATA, stamp="20261225T000000Z", entry_count=896_251)

    # Obligation 1: CC BY-SA identification + license-inside-pack statement.
    assert "CC BY-SA 4.0" in notice
    assert "LICENSE-CC-BY-SA-4.0.txt" in notice
    assert "MIT" in notice
    assert "separate-work pattern" in notice

    # Obligation 2: pinned source URLs + checksums recorded.
    assert CC_CEDICT_SOURCE_URL in notice
    assert ECDICT_SOURCE_URL in notice
    assert _METADATA["cc_cedict_sha256"] in notice
    assert _METADATA["ecdict_sha256"] in notice
    assert "39cfb967" in notice  # ECDICT commit pin

    # Obligation 3: transformation rules documented + record counts.
    assert "Transformation rules" in notice
    assert "896,251" in notice
    assert _METADATA["dataset_version"] in notice

    # ECDICT field-level provenance caveat (user decision 2026-12-25).
    assert "field-level rights" in notice


def test_lexicon_notice_tolerates_missing_metadata() -> None:
    notice = build_lexicon_notice({}, stamp="s", entry_count=None)
    assert "unstamped" in notice
    assert "unknown" in notice  # built_at + entry count degrade honestly


# -- third-party notices (§14 licensing gate) ---------------------------------------------


def test_third_party_notices_cover_all_components() -> None:
    notices = build_third_party_notices(
        _MODEL, runtime_version="version: 1.2.0-dev (build 13698)", dataset_version="dv", stamp="s"
    )

    # Model weights: Apache-2.0 attribution travels with the app even though
    # ADR-0001 keeps the artifact itself out of the archive (download-time).
    assert "Apache" in notices
    assert "Qwen3-4B" in notices
    assert "NOT bundled" in notices
    assert "verifies size and SHA-256" in notices
    assert _MODEL.revision in notices
    assert _MODEL.expected_sha256 in notices
    assert "licenses/APACHE-2.0.txt" in notices

    # Runtime: llama.cpp MIT + pinned asset hash + version string.
    assert "llama.cpp" in notices
    assert "b13698" in notices
    assert RUNTIME_ASSET_SHA256 in notices
    assert "build 13698" in notices
    assert "tools/llama-b13698/LICENSE" in notices

    # Lexical pack pointer + retrieval-not-bundled clarification.
    assert "data/NOTICE.md" in notices
    assert "CC BY-SA 4.0" in notices
    assert "NOT bundled" in notices
    assert "redistributed in this archive" in notices

    # Remote providers (ADR-0001): user-configured, terms are theirs.
    assert "Remote AI providers" in notices
    assert "OpenAI" in notices
    assert "Anthropic" in notices

    # App code license + dependency note (PySide6 LGPL).
    assert "MIT License" in notices
    assert "LGPL-3.0" in notices


# -- install instructions -------------------------------------------------------------------


def test_install_txt_is_honest_about_current_state() -> None:
    text = write_install_txt("20261225T000000Z")
    assert "uv sync" in text
    assert "ai_dictionary" in text
    assert "offline" in text.lower()
    # ADR-0001: no bundled model, opt-in AI paths documented, unsigned install
    # is the honest supported path (no Mac App Store distribution).
    assert "no model weights are bundled" in text
    assert "Mac App Store" in text
    assert "unsigned" in text


# -- release manifest -------------------------------------------------------------------------


def test_manifest_records_pins_and_artifact_hashes(tmp_path: Path) -> None:
    content = b"artifact-bytes" * 10
    artifact = tmp_path / "data.bin"
    artifact.write_bytes(content)

    manifest = build_manifest(
        stamp="20261225T000000Z",
        model=_MODEL,
        runtime_version="version: test",
        dataset_version="dv-1",
        entry_count=42,
        artifacts=[
            {
                "path": "data.bin",
                "sha256": hashlib.sha256(content).hexdigest(),
                "size": len(content),
            }
        ],
    )

    # JSON-round-trippable (the shipped manifest is parsed by tooling).
    assert json.loads(json.dumps(manifest))["schema"] == 1
    model_section = cast("dict[str, object]", manifest["model"])
    runtime_section = cast("dict[str, object]", manifest["runtime"])
    assert model_section["revision"] == _MODEL.revision
    # ADR-0001 regression guard: the manifest pins describe a downloadable
    # profile, never a shipped artifact.
    assert model_section["bundled"] is False
    assert runtime_section["asset_sha256"] == RUNTIME_ASSET_SHA256
    assert manifest["lexicon"] == {"dataset_version": "dv-1", "entries": 42}
    artifacts = cast("list[dict[str, object]]", manifest["artifacts"])
    assert len(artifacts) == 1
    entry = artifacts[0]
    assert entry["sha256"] == hashlib.sha256(content).hexdigest()
    assert entry["size"] == len(content)
    # Git provenance is recorded (commit string; dirty flag boolean).
    assert isinstance(manifest["git_commit"], str)
    assert manifest["git_commit"]
    assert isinstance(manifest["git_dirty"], bool)
