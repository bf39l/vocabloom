"""Pinned model-artifact registry + integrity verification (plan §13/§14).

Single source of truth for every benchmarked or shippable GGUF artifact:
immutable HuggingFace revision, expected size, SHA-256 and license. The
download CLI (``scripts/download_models.py``) is a thin wrapper over this
registry; release packaging derives its manifest from it. Provenance gate
(§14): no model ships without reproducible pinned provenance and licensing
review — the official-only policy was withdrawn 2026-12-25, so community
conversions are eligible after per-candidate license verification (recorded
in docs/model-evaluation.md).

Integrity markers: a verified artifact gets a ``<file>.verified`` sidecar
holding the expected size. The marker makes first-run verification cheap
(one SHA-256 pass per install, not per launch) while a stale or missing
marker forces re-verification. Delete the marker to force a full check.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Final

_CHUNK: Final[int] = 1 << 20  # 1 MiB


@dataclass(frozen=True, slots=True)
class ModelProfile:
    """A pinned GGUF artifact (metadata verified at pin time)."""

    profile_id: str
    repo: str
    revision: str  # full commit SHA — immutable pin
    filename: str
    expected_size: int
    expected_sha256: str
    license_id: str
    notes: str
    chat_template_kwargs: dict[str, bool] = field(
        default_factory=lambda: {"enable_thinking": False}
    )


#: The confirmed M3 release bundle (user decision 2026-12-25; evidence in
#: docs/model-evaluation.md — passes lookup + translation gates with honest
#: behavior at the smallest viable size).
BUNDLE_PROFILE_ID: Final[str] = "qwen3-4b-ud-q3kxl"


@dataclass(frozen=True, slots=True)
class RuntimePin:
    """A pinned llama.cpp CPU release asset for one platform."""

    asset: str
    sha256: str


#: Pinned llama.cpp b13698 CPU runtimes (observed hashes; macOS re-verified
#: 2026-12-28 against docs/model-evaluation.md). Installers bundle these so the
#: managed sidecar can spawn from packaged builds; Windows is pinned for parity
#: but the UDS sidecar remains POSIX-only in code (see server_manager).
RUNTIME_PINS: Final[dict[str, RuntimePin]] = {
    "macos-arm64": RuntimePin(
        asset="llama-b13698-bin-macos-arm64.tar.gz",
        sha256="d144adfb2f1e3d5854db659e43c958ee292e79e365831a5c3493d51d09a3d126",
    ),
    "ubuntu-x64": RuntimePin(
        asset="llama-b13698-bin-ubuntu-x64.tar.gz",
        sha256="1e44d9ab20296f5b1c0cd0daa7afae60a5bb2532714c21445812914e0ddb4852",
    ),
    "ubuntu-arm64": RuntimePin(
        asset="llama-b13698-bin-ubuntu-arm64.tar.gz",
        sha256="17de89efdf423411baf57ece4661eb9ee63e19fedb120f213608f86a2388bf8a",
    ),
    "win-x64": RuntimePin(
        asset="llama-b13698-bin-win-cpu-x64.zip",
        sha256="6c470e303e79f2c0038baefba96fba96baaab02c9115d5c61cf5b750b2bdc1ab",
    ),
}

#: GitHub Actions matrix os label → pin key (release.yml fetch step).
RUNTIME_PIN_BY_OS: Final[dict[str, str]] = {
    "macos-latest": "macos-arm64",
    "ubuntu-latest": "ubuntu-x64",
    "ubuntu-24.04-arm": "ubuntu-arm64",
    "windows-latest": "win-x64",
}


def runtime_pin(platform_key: str) -> RuntimePin:
    """The pinned runtime for a platform key; KeyError on unknown keys."""
    return RUNTIME_PINS[platform_key]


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
        "text-only use must not load them. Optional quality upgrade, not "
        "bundled in V1 (M3 bundle decision 2026-12-25).",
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
        "non-thinking mode for lookup tasks. Superseded as the small option by "
        "the bundle profile (larger file, higher RSS, flatter translation).",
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
        "FAILED lookup gate 2026-12-25 (empty senses on 10/16 positives) and "
        "broke classical-Chinese translation — do not ship.",
    ),
    # -- Community candidates (official-only policy withdrawn 2026-12-25) ------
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
        profile_id=BUNDLE_PROFILE_ID,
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


def get_profile(profile_id: str) -> ModelProfile | None:
    for profile in PROFILES:
        if profile.profile_id == profile_id:
            return profile
    return None


def bundle_profile() -> ModelProfile:
    """The confirmed release-bundle artifact (never None — pinned constant)."""
    profile = get_profile(BUNDLE_PROFILE_ID)
    assert profile is not None  # registry invariant; guarded by tests
    return profile


def sha256_of(path: Path) -> str:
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
    return sha256_of(path) == profile.expected_sha256


def verified_marker_path(model_file: Path) -> Path:
    return model_file.with_name(model_file.name + ".verified")


def is_verified(profile: ModelProfile, model_file: Path) -> bool:
    """True when a marker records this exact artifact size as verified.

    The marker stores the expected size, so a stale marker left by a different
    file at the same path cannot suppress re-verification.
    """
    try:
        content = verified_marker_path(model_file).read_text(encoding="ascii")
    except OSError:
        return False
    return content.strip() == str(profile.expected_size)


def mark_verified(profile: ModelProfile, model_file: Path) -> None:
    verified_marker_path(model_file).write_text(f"{profile.expected_size}\n", encoding="ascii")


class ArtifactState(StrEnum):
    """Fast integrity states for a pinned artifact (no hashing required)."""

    MISSING = "missing"
    #: Present at the expected size, but no verification marker yet.
    UNVERIFIED = "unverified"
    #: Size mismatch — re-download/repair required.
    CORRUPT = "corrupt"
    #: A full SHA-256 pass passed and was recorded via marker.
    VERIFIED = "verified"


@dataclass(frozen=True, slots=True)
class ArtifactStatus:
    profile_id: str
    path: Path
    state: ArtifactState
    expected_size: int


def artifact_status(profile: ModelProfile, model_file: Path) -> ArtifactStatus:
    """Cheap integrity snapshot for UI display (stat + marker only).

    Deliberately does NOT hash: a full verification is an explicit operation
    (:func:`verify`), so status checks stay instant even on multi-GB files.
    """
    if not model_file.is_file():
        state = ArtifactState.MISSING
    elif model_file.stat().st_size != profile.expected_size:
        state = ArtifactState.CORRUPT
    elif is_verified(profile, model_file):
        state = ArtifactState.VERIFIED
    else:
        state = ArtifactState.UNVERIFIED
    return ArtifactStatus(
        profile_id=profile.profile_id,
        path=model_file,
        state=state,
        expected_size=profile.expected_size,
    )
