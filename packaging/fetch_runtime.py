"""Fetch the pinned llama.cpp runtime for one CI platform (release glue).

Downloads the CPU release asset named in ``manifest.RUNTIME_PINS``, verifies its
SHA-256 against the pin, and extracts it so the sidecar binary lands at
``<target>/llama-server(.exe)`` — the layout ``settings.resolve_runtime_binary``
and the PyInstaller spec both expect. Never invents a URL or hash: unknown
platform keys fail loudly instead of degrading silently.

Usage: python packaging/fetch_runtime.py <matrix-os-label> <target-dir>
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vocabloom.infrastructure.runtime.manifest import (
    RUNTIME_PIN_BY_OS,
    runtime_pin,
)

_RELEASE_URL = "https://github.com/ggml-org/llama.cpp/releases/download/b13698/"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(matrix_os: str, target: Path) -> Path:
    """Download + verify + extract; returns the sidecar binary path."""
    key = RUNTIME_PIN_BY_OS.get(matrix_os)
    if key is None:
        raise SystemExit(f"fetch_runtime: no runtime pin for os label {matrix_os!r}")
    pin = runtime_pin(key)
    exe_name = "llama-server.exe" if matrix_os.startswith("windows") else "llama-server"

    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / pin.asset
        urllib.request.urlretrieve(_RELEASE_URL + pin.asset, archive)
        actual = _sha256(archive)
        if actual != pin.sha256:
            raise SystemExit(
                f"fetch_runtime: sha256 mismatch for {pin.asset}: "
                f"expected {pin.sha256}, got {actual}"
            )
        target.mkdir(parents=True, exist_ok=True)
        if pin.asset.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(target)
        else:
            # Tarballs carry a llama-b13698/ prefix; strip it so the binary sits
            # directly in target (the spec re-nests under tools/llama-b13698).
            with tarfile.open(archive) as tf:
                stripped = []
                for member in tf.getmembers():
                    rel = member.name.removeprefix("llama-b13698/")
                    if not rel:
                        continue
                    member.name = rel
                    stripped.append(member)
                tf.extractall(target, members=stripped)

    binary = target / exe_name
    if not binary.is_file():
        raise SystemExit(f"fetch_runtime: {exe_name} missing after extracting {pin.asset}")
    return binary


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("matrix_os")
    parser.add_argument("target", type=Path)
    args = parser.parse_args(argv[1:])
    fetch(args.matrix_os, args.target)
    print(f"fetch_runtime: ok for {args.matrix_os}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
