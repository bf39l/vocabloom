"""Unit tests for the ADR-0001 credential store (owner-only 0600 file).

No real keychain or user-data directory is touched — every test runs against
tmp_path. Security properties under test: permission enforcement, atomic
replacement, name validation (no traversal), and honest failure on corruption.
"""

from __future__ import annotations

import stat
import sys
from pathlib import Path

import pytest

from vocabloom.domain.errors import CredentialsStoreError
from vocabloom.infrastructure.secrets.keystore import FileKeyStore


def test_store_get_delete_roundtrip(tmp_path: Path) -> None:
    store = FileKeyStore(tmp_path / "secrets.json")
    assert store.get("openai") is None  # missing file → honest None

    store.store("openai", "sk-test-123")
    assert store.get("openai") == "sk-test-123"

    store.store("anthropic", "sk-ant-456")
    assert store.get("openai") == "sk-test-123"  # independent keys

    store.delete("openai")
    assert store.get("openai") is None
    assert store.get("anthropic") == "sk-ant-456"

    store.delete("openai")  # idempotent — no error, no rewrite


@pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits are not enforced on Windows"
)
def test_permissions_are_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "userdata" / "secrets.json"
    store = FileKeyStore(path)
    store.store("provider", "secret-value")

    file_mode = stat.S_IMODE(path.stat().st_mode)
    dir_mode = stat.S_IMODE(path.parent.stat().st_mode)
    assert file_mode == 0o600
    assert dir_mode == 0o700


@pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits are not enforced on Windows"
)
def test_overwrite_preserves_permissions_and_content(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    store = FileKeyStore(path)
    store.store("provider", "first")
    store.store("provider", "second")

    assert store.get("provider") == "second"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    # No leftover temp files from atomic replacement.
    leftovers = [p.name for p in path.parent.iterdir() if p.name != path.name]
    assert leftovers == []


def test_corrupt_store_raises_instead_of_discarding(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    path.write_text("{not json", encoding="utf-8")
    store = FileKeyStore(path)

    with pytest.raises(CredentialsStoreError, match="corrupt"):
        store.get("provider")


def test_wrong_shape_store_raises(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    path.write_text('{"provider": 42}', encoding="utf-8")  # value not a string
    store = FileKeyStore(path)

    with pytest.raises(CredentialsStoreError):
        store.get("provider")


@pytest.mark.parametrize("bad_name", ["../escape", "a/b", "", "x" * 65, "na me"])
def test_invalid_names_rejected(bad_name: str, tmp_path: Path) -> None:
    store = FileKeyStore(tmp_path / "secrets.json")
    with pytest.raises(ValueError, match="invalid credential name"):
        store.store(bad_name, "secret")
