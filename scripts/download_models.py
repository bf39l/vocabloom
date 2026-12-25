"""Download and verify the official candidate GGUF models for M0 benchmarking.

Provenance rules (plan §4, §16; user decision 2026-12-25 — official artifacts
only):

- Every artifact is pinned to an immutable HuggingFace revision (full commit SHA)
  and verified against its expected size and SHA-256 before use.
- Downloads are atomic: a partial file is written as ``*.part`` and renamed only
  after verification passes; interrupted downloads can simply be re-run.
- Community/third-party conversions are deliberately NOT listed here.

Usage:
    uv run python scripts/download_models.py            # download all profiles
    uv run python scripts/download_models.py --only qwen3-4b-q4km
    uv run python scripts/download_models.py --list
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"


@dataclass(frozen=True, slots=True)
class ModelProfile:
    """A pinned GGUF artifact — official or vetted community conversion.

    Metadata (revision, size, SHA-256) is verified at pin time; eval-only
    candidates are marked in ``notes`` and are not shipping-manifest entries.
    """

    profile_id: str
    repo: str
    revision: str  # full commit SHA — immutable pin
    filename: str
    expected_size: int
    expected_sha256: str
    license_id: str
    notes: str


PROFILES: tuple[ModelProfile, ...] = (
    ModelProfile(
        profile_id="qwen3.5-4b-q4km",
        repo="ggml-org/Qwen3.5-4B-GGUF",
        revision="8d43d974efc48399cb58957ad49c8b26bf5a109c",
        filename="Qwen3.5-4B-Q4_K_M.gguf",
        expected_size=3_032_091_584,
        expected_sha256="217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14",
        license_id="apache-2.0",
        notes="Official ggml-org conversion; base repo carries mmproj files — "
        "text-only use must not load them.",
    ),
    ModelProfile(
        profile_id="qwen3-4b-q4km",
        repo="Qwen/Qwen3-4B-GGUF",
        revision="bc640142c66e1fdd12af0bd68f40445458f3869b",
        filename="Qwen3-4B-Q4_K_M.gguf",
        expected_size=2_497_280_256,
        expected_sha256="7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5",
        license_id="apache-2.0",
        notes="Official Qwen GGUF; hybrid thinking model — benchmark must use "
        "non-thinking mode for lookup tasks.",
    ),
    ModelProfile(
        profile_id="qwen3-1.7b-q8_0",
        repo="Qwen/Qwen3-1.7B-GGUF",
        revision="90862c4b9d2787eaed51d12237eafdfe7c5f6077",
        filename="Qwen3-1.7B-Q8_0.gguf",
        expected_size=1_834_426_016,
        expected_sha256=("061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a"),
        license_id="apache-2.0",
        notes="Official Qwen GGUF; Q8_0 is the ONLY official quantization. "
        "Lite candidate for low-memory machines — benchmarked 2026-12-25, see "
        "docs/model-evaluation.md.",
    ),
    # -- Eval-only community candidates (M3 bundling investigation) ------------
    # Official-only policy withdrawn by user 2026-12-25; these probe the
    # quality-vs-size curve of the proven Qwen3-4B base at smaller quants.
    ModelProfile(
        profile_id="eval-qwen3-4b-ud-iq1s",
        repo="unsloth/Qwen3-4B-GGUF",
        revision="22c9fc8a8c7700b76a1789366280a6a5a1ad1120",
        filename="Qwen3-4B-UD-IQ1_S.gguf",
        expected_size=1_083_150_112,
        expected_sha256=("bdc1138cb754d50dd4cc226597d307dd1f011710a8ddf8c68bb25e7fd215e470"),
        license_id="apache-2.0",
        notes="DEAD END (measured 2026-12-25): no structured-output capability "
        "(0/14 translation compliance, 0/18 lookup senses). Smallest-bundle "
        "probe; kept for the record.",
    ),
    ModelProfile(
        profile_id="eval-qwen3-4b-ud-iq2m",
        repo="unsloth/Qwen3-4B-GGUF",
        revision="22c9fc8a8c7700b76a1789366280a6a5a1ad1120",
        filename="Qwen3-4B-UD-IQ2_M.gguf",
        expected_size=1_532_931_872,
        expected_sha256=("c9ae27462f4edf0fdce39d41f6c129be7907d1c4ebe26c1298b30bc1bbac6c9f"),
        license_id="apache-2.0",
        notes="DISQUALIFIED (measured 2026-12-25): hallucinates senses for "
        "invented words + silent typo-correction — violates §7 honesty "
        "discipline despite passing raw compliance. Size-curve probe.",
    ),
    ModelProfile(
        profile_id="eval-qwen3-4b-ud-q3kxl",
        repo="unsloth/Qwen3-4B-GGUF",
        revision="22c9fc8a8c7700b76a1789366280a6a5a1ad1120",
        filename="Qwen3-4B-UD-Q3_K_XL.gguf",
        expected_size=2_131_692_832,
        expected_sha256=("fd11f2a0741a8bad10d6892bac438326460844c09d8eaeb27419fb89360c8f55"),
        license_id="apache-2.0",
        notes="CONFIRMED M3 BUNDLE MODEL (user 2026-12-25): passes lookup + "
        "translation gates with honest behavior; lowest RSS of any gate-passer. "
        "Evidence: docs/model-evaluation.md. Unsloth dynamic 3-bit-class quant "
        "of the Qwen3-4B base.",
    ),
)

_CHUNK = 1 << 20  # 1 MiB


def _resolve_url(profile: ModelProfile) -> str:
    return f"https://huggingface.co/{profile.repo}/resolve/{profile.revision}/{profile.filename}"


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def verify(profile: ModelProfile, path: Path) -> bool:
    """Return True when the file at ``path`` matches size and SHA-256."""
    if not path.is_file():
        return False
    if path.stat().st_size != profile.expected_size:
        return False
    return _sha256_of(path) == profile.expected_sha256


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
