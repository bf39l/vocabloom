"""Unit tests for the M3 foundation: pinned artifact manifest + integrity
verification, path/settings resolution policy, pack-metadata provenance
reader, and the shipping-profile switch to the confirmed bundle model.

No network, no real model files — verification uses small tmp artifacts with
computed hashes; resolution tests inject AppPaths/repo roots explicitly.
"""

from __future__ import annotations

import dataclasses
import hashlib
import sqlite3
import sys
from pathlib import Path

# pyright: reportPrivateUsage=false
# The migration test deliberately reaches into settings internals (_migrate_
# legacy_user_data, _LEGACY_APP_NAME) — that IS the unit under test.
import pytest

from vocabloom.application.settings import (
    AppPaths,
    resolve_lexicon_path,
    resolve_model_file,
    resolve_runtime_binary,
)
from vocabloom.infrastructure.lexicon.repository import read_dataset_version
from vocabloom.infrastructure.runtime.manifest import (
    BUNDLE_PROFILE_ID,
    PROFILES,
    ModelProfile,
    bundle_profile,
    get_profile,
    is_verified,
    mark_verified,
    verify,
)
from vocabloom.infrastructure.runtime.server_manager import default_profile


def _profile_for(content: bytes) -> ModelProfile:
    return ModelProfile(
        profile_id="test",
        repo="x/y",
        revision="0" * 40,
        filename="m.gguf",
        expected_size=len(content),
        expected_sha256=hashlib.sha256(content).hexdigest(),
        license_id="apache-2.0",
        notes="test fixture",
    )


# -- manifest verification ---------------------------------------------------------


def test_verify_accepts_matching_artifact(tmp_path: Path) -> None:
    content = b"gguf-bytes" * 100
    path = tmp_path / "m.gguf"
    path.write_bytes(content)
    assert verify(_profile_for(content), path) is True


def test_verify_rejects_size_mismatch(tmp_path: Path) -> None:
    content = b"gguf-bytes" * 100
    path = tmp_path / "m.gguf"
    path.write_bytes(content + b"x")
    assert verify(_profile_for(content), path) is False


def test_verify_rejects_hash_mismatch_same_size(tmp_path: Path) -> None:
    content = b"gguf-bytes" * 100
    path = tmp_path / "m.gguf"
    path.write_bytes(b"\x00" * len(content))  # same size, different bytes
    assert verify(_profile_for(content), path) is False


def test_verify_missing_file(tmp_path: Path) -> None:
    assert verify(_profile_for(b"x"), tmp_path / "absent.gguf") is False


def test_verification_marker_lifecycle(tmp_path: Path) -> None:
    profile = _profile_for(b"abc")
    path = tmp_path / "m.gguf"
    path.write_bytes(b"abc")

    assert is_verified(profile, path) is False
    mark_verified(profile, path)
    assert is_verified(profile, path) is True

    # A stale marker from a different artifact size must not suppress
    # re-verification (the marker stores the expected size).
    other_size = dataclasses.replace(profile, expected_size=999)
    assert is_verified(other_size, path) is False


# -- registry pins ------------------------------------------------------------------


def test_bundle_profile_is_pinned_and_ids_unique() -> None:
    ids = [p.profile_id for p in PROFILES]
    assert len(ids) == len(set(ids))

    bundle = bundle_profile()
    assert bundle.profile_id == BUNDLE_PROFILE_ID == "qwen3-4b-ud-q3kxl"
    # Regression guard on the confirmed pin (user decision 2026-12-25).
    assert bundle.revision.startswith("22c9fc8a")
    assert bundle.expected_sha256.startswith("fd11f2a0")
    assert bundle.expected_size == 2_131_692_832
    assert bundle.chat_template_kwargs == {"enable_thinking": False}

    assert get_profile("no-such-profile") is None


# -- settings resolution -------------------------------------------------------------


def _runtime_exe_name() -> str:
    return "llama-server.exe" if sys.platform == "win32" else "llama-server"


def test_resolve_runtime_binary_dev_checkout_fallback(tmp_path: Path) -> None:
    tools = tmp_path / "tools" / "llama-b13698"
    tools.mkdir(parents=True)
    exe = tools / _runtime_exe_name()
    exe.write_text("")
    assert resolve_runtime_binary(repo_root=tmp_path) == exe


def test_resolve_runtime_binary_none_when_absent(tmp_path: Path) -> None:
    # Honest None: callers degrade with an actionable warning, never a guess.
    assert resolve_runtime_binary(repo_root=tmp_path) is None


def test_resolve_runtime_binary_frozen_bundle_wins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bundle = tmp_path / "bundle"
    tools = bundle / "tools" / "llama-b13698"
    tools.mkdir(parents=True)
    exe = tools / _runtime_exe_name()
    exe.write_text("")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    assert resolve_runtime_binary() == exe


def test_default_profile_accepts_resolved_overrides(tmp_path: Path) -> None:
    model = tmp_path / "m.gguf"
    binary = tmp_path / _runtime_exe_name()
    model.write_text("")
    binary.write_text("")
    profile = default_profile(model_file=model, binary_path=binary)
    assert profile.model_path == model
    assert profile.binary_path == binary


def test_runtime_pins_cover_every_ci_os() -> None:
    from vocabloom.infrastructure.runtime.manifest import (
        RUNTIME_PIN_BY_OS,
        runtime_pin,
    )

    for os_label in RUNTIME_PIN_BY_OS:
        pin = runtime_pin(RUNTIME_PIN_BY_OS[os_label])
        assert len(pin.sha256) == 64
        assert pin.asset.startswith("llama-b13698-bin-")


def test_resolve_lexicon_path_cli_override_wins(tmp_path: Path) -> None:
    override = tmp_path / "custom.sqlite"
    paths = AppPaths(user_data=tmp_path / "userdata")
    resolved = resolve_lexicon_path(override, app_paths=paths, repo_root=tmp_path)
    assert resolved == override


def test_resolve_lexicon_path_user_data_beats_dev_checkout(tmp_path: Path) -> None:
    paths = AppPaths(user_data=tmp_path / "userdata")
    paths.lexicon_path.parent.mkdir(parents=True)
    paths.lexicon_path.write_bytes(b"installed-pack")

    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data" / "lexicon.sqlite").write_bytes(b"dev-pack")

    resolved = resolve_lexicon_path(None, app_paths=paths, repo_root=repo)
    assert resolved == paths.lexicon_path


def test_resolve_lexicon_path_frozen_bundle_beats_dev_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Installers embed the pack inside the PyInstaller bundle (user decision
    # 2026-12-28); a frozen app must find it without any dev checkout.
    bundle = tmp_path / "bundle" / "_internal"
    (bundle / "data").mkdir(parents=True)
    (bundle / "data" / "lexicon.sqlite").write_bytes(b"frozen-pack")

    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data" / "lexicon.sqlite").write_bytes(b"dev-pack")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)

    paths = AppPaths(user_data=tmp_path / "userdata")
    resolved = resolve_lexicon_path(None, app_paths=paths, repo_root=repo)
    assert resolved == bundle / "data" / "lexicon.sqlite"


def test_resolve_lexicon_path_user_data_beats_frozen_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A user-installed pack in user-data still wins over the embedded one.
    bundle = tmp_path / "_internal"
    (bundle / "data").mkdir(parents=True)
    (bundle / "data" / "lexicon.sqlite").write_bytes(b"frozen-pack")

    paths = AppPaths(user_data=tmp_path / "userdata")
    paths.lexicon_path.parent.mkdir(parents=True)
    paths.lexicon_path.write_bytes(b"installed-pack")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)

    resolved = resolve_lexicon_path(None, app_paths=paths, repo_root=tmp_path / "empty")
    assert resolved == paths.lexicon_path


def test_resolve_lexicon_path_none_when_absent(tmp_path: Path) -> None:
    paths = AppPaths(user_data=tmp_path / "userdata")
    empty_repo = tmp_path / "empty-repo"
    assert resolve_lexicon_path(None, app_paths=paths, repo_root=empty_repo) is None


def test_resolve_model_file_prefers_user_data_then_dev(tmp_path: Path) -> None:
    paths = AppPaths(user_data=tmp_path / "userdata")
    repo = tmp_path / "repo"
    dev_dir = repo / "models" / "prof-x"
    dev_dir.mkdir(parents=True)
    (dev_dir / "m.gguf").write_bytes(b"dev")

    resolved = resolve_model_file(
        filename="m.gguf", profile_id="prof-x", app_paths=paths, repo_root=repo
    )
    assert resolved == dev_dir / "m.gguf"

    paths.models_dir.mkdir(parents=True)
    (paths.models_dir / "m.gguf").write_bytes(b"user")
    resolved = resolve_model_file(
        filename="m.gguf", profile_id="prof-x", app_paths=paths, repo_root=repo
    )
    assert resolved == paths.models_dir / "m.gguf"


def test_resolve_model_file_falls_back_to_download_target(tmp_path: Path) -> None:
    paths = AppPaths(user_data=tmp_path / "userdata")
    empty_repo = tmp_path / "empty-repo"
    resolved = resolve_model_file(
        filename="m.gguf", profile_id="prof-x", app_paths=paths, repo_root=empty_repo
    )
    # Stable repair/download destination even when nothing is installed.
    assert resolved == paths.models_dir / "m.gguf"


# -- pack metadata provenance reader ---------------------------------------------------


def test_read_dataset_version_present_absent_and_missing(tmp_path: Path) -> None:
    stamped = tmp_path / "stamped.sqlite"
    conn = sqlite3.connect(stamped)
    conn.execute("CREATE TABLE pack_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("INSERT INTO pack_metadata VALUES ('dataset_version', '20261225-cc73abb1a8')")
    conn.commit()
    conn.close()
    assert read_dataset_version(stamped) == "20261225-cc73abb1a8"

    unstamped = tmp_path / "unstamped.sqlite"
    conn = sqlite3.connect(unstamped)
    conn.execute("CREATE TABLE entries (x INTEGER)")  # pre-M3 pack: no metadata table
    conn.commit()
    conn.close()
    assert read_dataset_version(unstamped) is None

    assert read_dataset_version(tmp_path / "missing.sqlite") is None


# -- shipping profile switch ---------------------------------------------------------------


def test_default_profile_points_at_bundle_manifest() -> None:
    profile = default_profile(repo_root=Path("/nonexistent-repo"))
    assert profile.profile_id == BUNDLE_PROFILE_ID
    assert profile.chat_template_kwargs == {"enable_thinking": False}
    assert profile.model_path.name == "Qwen3-4B-UD-Q3_K_XL.gguf"
    # Platform-aware: the sidecar binary carries .exe on Windows.
    expected_exe = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    assert profile.binary_path.name == expected_exe


def test_legacy_user_data_migrates_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # ADR-0004 amendment 2: storage keys renamed with the product; pre-rename
    # data moves once and is never written again.
    from vocabloom.application import settings as s

    legacy = tmp_path / "legacy"
    new_root = tmp_path / "new"
    (legacy / "models").mkdir(parents=True)
    calls = {"n": 0}

    def fake_user_data_dir(name: str, author: str) -> str:
        calls["n"] += 1
        return str(legacy if name == s._LEGACY_APP_NAME else new_root)

    monkeypatch.setattr(s, "user_data_dir", fake_user_data_dir)
    s._migrate_legacy_user_data()
    assert (new_root / "models").is_dir()
    assert not legacy.exists()
    # Second call is a no-op: the new root now exists.
    s._migrate_legacy_user_data()
    assert (new_root / "models").is_dir()
