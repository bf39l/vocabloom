"""Fetch the pinned lexical sources into ``data/`` for build_lexicon.py.

The URLs and retrieval dates live in docs/data-licenses.md; this script is the
"download step" that build_lexicon's error message refers to, so CI (and fresh
checkouts) can reproduce the pack without manual curl. Hashes are verified
against scripts.build_lexicon.PINNED_SOURCES — a mismatch aborts before any
file is written into the build path.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
# `scripts` is a top-level package (not under src/); the repo root must be on
# sys.path for `scripts.build_lexicon` to import when run as a plain script.
sys.path.insert(0, str(REPO_ROOT))

from scripts.build_lexicon import PINNED_SOURCES  # noqa: E402

SOURCES: dict[str, tuple[str, Path]] = {
    # (download URL, destination after optional gunzip)
    "cc-cedict": (
        "https://www.mdbg.net/chinese/export/cedict/cedict_1_0_ts_utf-8_mdbg.txt.gz",
        REPO_ROOT / "data" / "cc-cedict" / "cedict_1_0_ts_utf-8_mdbg.txt",
    ),
    "ecdict": (
        "https://raw.githubusercontent.com/skywind3000/ECDICT/"
        "39cfb9672c0906b63569e0453c2e6abfb9ab182a/ecdict.csv",
        REPO_ROOT / "data" / "ecdict" / "ecdict.csv",
    ),
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(name: str, *, force: bool = False) -> Path:
    url, dest = SOURCES[name]
    pinned_path, expected = PINNED_SOURCES[name]
    if pinned_path.is_file() and not force and _sha256(pinned_path) == expected:
        print(f"{name}: already present and verified at {pinned_path}")
        return pinned_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"{name}: downloading {url}")
    with urllib.request.urlopen(url, timeout=120) as response:
        payload = response.read()
    if url.endswith(".gz"):
        tmp.write_bytes(gzip.decompress(payload))
    else:
        tmp.write_bytes(payload)
    actual = _sha256(tmp)
    if actual != expected:
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"{name}: sha256 mismatch (got {actual}, pinned {expected})")
    shutil.move(str(tmp), dest)
    print(f"{name}: verified and placed at {dest}")
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="re-download even if present")
    args = parser.parse_args(argv)
    for name in SOURCES:
        download(name, force=args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
