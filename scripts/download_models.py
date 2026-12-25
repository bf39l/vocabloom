"""Download and verify pinned GGUF model artifacts (M0 benchmarking → M3 bundle).

Provenance rules (plan §4/§14/§16): the official-only policy was withdrawn by
user decision 2026-12-25; community conversions are eligible after per-candidate
license verification. The pinned registry itself lives in application code —
``ai_dictionary.infrastructure.runtime.manifest`` — so the app, this CLI and
release packaging share ONE source of truth (revision + size + SHA-256).

- Every artifact is pinned to an immutable HuggingFace revision (full commit SHA)
  and verified against its expected size and SHA-256 before use.
- Downloads are atomic: a partial file is written as ``*.part`` and renamed only
  after verification passes; interrupted downloads can simply be re-run.

Usage:
    uv run python scripts/download_models.py            # download all profiles
    uv run python scripts/download_models.py --only qwen3-4b-ud-q3kxl
    uv run python scripts/download_models.py --list
"""

from __future__ import annotations

import argparse
import shutil
import sys
import urllib.request
from pathlib import Path

from ai_dictionary.infrastructure.runtime.manifest import (
    PROFILES,
    ModelProfile,
    verify,
)
from ai_dictionary.infrastructure.runtime.manifest import sha256_of as _sha256_of

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"

_CHUNK = 1 << 20  # 1 MiB


def _resolve_url(profile: ModelProfile) -> str:
    return f"https://huggingface.co/{profile.repo}/resolve/{profile.revision}/{profile.filename}"


def download(profile: ModelProfile, *, force: bool = False) -> Path:
    target_dir = MODELS_DIR / profile.profile_id
    target_dir.mkdir(parents=True, exist_ok=True)
    final_path = target_dir / profile.filename

    if not force and verify(profile, final_path):
        print(f"[skip] {profile.profile_id}: already present and verified")
        return final_path

    url = _resolve_url(profile)
    part_path = final_path.with_suffix(final_path.suffix + ".part")
    print(f"[get ] {profile.profile_id}: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "ai-dict-m0-eval/0.1"})
    # Fixed HTTPS host; URL is built only from pinned profile metadata.
    with (
        urllib.request.urlopen(request, timeout=120) as response,
        part_path.open("wb") as handle,
    ):
        shutil.copyfileobj(response, handle, length=_CHUNK)

    actual_size = part_path.stat().st_size
    if actual_size != profile.expected_size:
        part_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"{profile.profile_id}: size mismatch (got {actual_size}, "
            f"expected {profile.expected_size})"
        )

    actual_sha = _sha256_of(part_path)
    if actual_sha != profile.expected_sha256:
        part_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"{profile.profile_id}: SHA-256 mismatch (got {actual_sha}, "
            f"expected {profile.expected_sha256})"
        )

    part_path.replace(final_path)  # atomic on same filesystem
    print(f"[ok  ] {profile.profile_id}: verified ({actual_size} bytes)")
    return final_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", metavar="PROFILE_ID", help="subset of profiles")
    parser.add_argument("--force", action="store_true", help="re-download even if verified")
    parser.add_argument("--list", action="store_true", help="list pinned profiles and exit")
    args = parser.parse_args(argv)

    profiles = PROFILES
    if args.list:
        for profile in profiles:
            print(
                f"{profile.profile_id}: {profile.repo}@{profile.revision[:12]} "
                f"{profile.filename} ({profile.expected_size} bytes, {profile.license_id})"
            )
        return 0

    if args.only is not None:
        wanted = set(args.only)
        unknown = wanted - {p.profile_id for p in profiles}
        if unknown:
            parser.error(f"unknown profile ids: {sorted(unknown)}")
        profiles = tuple(p for p in profiles if p.profile_id in wanted)

    failures = 0
    for profile in profiles:
        try:
            download(profile, force=args.force)
        except Exception as exc:
            # CLI boundary: report the failure and continue with other profiles.
            failures += 1
            print(f"[fail] {profile.profile_id}: {exc}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
