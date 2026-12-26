"""Owner-only credential store for user-supplied provider API keys (ADR-0001).

Zero-dependency posture per user decision 2026-12-26: secrets live in a single
JSON file with 0600 permissions under the platformdirs user-data directory —
the same protection as the sidecar runtime credential (owner-readable only,
account-protected, never argv, never logged). OS-keychain integration is an M4
revisit candidate; :class:`KeyStore` is the seam for it.

Security rules honoured here:

- Directory 0700 / file 0600 enforced explicitly (chmod after creation —
  umask-independent).
- Atomic replacement (mkstemp in-dir + ``os.replace``): no torn writes, and no
  window where a partially written secret is readable.
- Key names are validated identifiers; path separators/traversal rejected.
- A corrupt store raises :class:`CredentialsStoreError` instead of silently
  discarding user credentials.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import TypeAdapter, ValidationError

from ai_dictionary.domain.errors import CredentialsStoreError

_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

#: Whole-shape validation in one typed call — no hand-rolled isinstance loops.
_STORE_SHAPE: TypeAdapter[dict[str, str]] = TypeAdapter(dict[str, str])


@runtime_checkable
class KeyStore(Protocol):
    """Minimal secret CRUD; implementations must never log secrets."""

    def store(self, name: str, secret: str) -> None: ...

    def get(self, name: str) -> str | None: ...

    def delete(self, name: str) -> None: ...


def _validate_name(name: str) -> str:
    if not _NAME_RE.match(name):
        raise ValueError(f"invalid credential name: {name!r}")
    return name


class FileKeyStore:
    """Single-JSON 0600 credential file (ADR-0001 user decision)."""

    def __init__(self, path: Path) -> None:
        self._path = path

    # -- public API -----------------------------------------------------------

    def store(self, name: str, secret: str) -> None:
        key = _validate_name(name)
        data = self._read()
        data[key] = secret
        self._write(data)

    def get(self, name: str) -> str | None:
        return self._read().get(_validate_name(name))

    def delete(self, name: str) -> None:
        key = _validate_name(name)
        data = self._read()
        if key in data:
            del data[key]
            self._write(data)

    # -- internals ------------------------------------------------------------

    def _read(self) -> dict[str, str]:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            return _STORE_SHAPE.validate_json(raw)
        except ValidationError as exc:
            raise CredentialsStoreError(
                f"credential store is corrupt and cannot be read: {self._path}"
            ) from exc

    def _write(self, data: dict[str, str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self._path.parent, 0o700)
        fd, tmp_name = tempfile.mkstemp(dir=self._path.parent, prefix=".secrets-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self._path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
