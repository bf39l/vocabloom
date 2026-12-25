"""Unit tests for the M3 model downloader + management facade (plan §10/§13):

streaming download, throttled progress, cancellation with cleanup, verify-
before-activate semantics, atomic rename, and the fast artifact-status states.
httpx MockTransport throughout — CI never touches the network.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from ai_dictionary.domain.errors import ModelDownloadError, ModelVerificationError
from ai_dictionary.infrastructure.runtime.downloader import ModelDownloader
from ai_dictionary.infrastructure.runtime.manifest import (
    ArtifactState,
    ModelProfile,
    artifact_status,
    is_verified,
    mark_verified,
)
from ai_dictionary.infrastructure.runtime.model_management import ModelManagement


def _profile(content: bytes) -> ModelProfile:
    return ModelProfile(
        profile_id="test-artifact",
        repo="o/r",
        revision="rev1234567890",
        filename="m.gguf",
        expected_size=len(content),
        expected_sha256=hashlib.sha256(content).hexdigest(),
        license_id="apache-2.0",
        notes="test fixture",
    )


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)


# -- downloader behaviour -------------------------------------------------------------


async def test_download_success_verifies_and_activates(tmp_path: Path) -> None:
    content = b"model-bytes" * 1000
    profile = _profile(content)
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, content=content)

    store = tmp_path / "store"
    downloader = ModelDownloader(client=_client(handler))
    final = await downloader.download(profile, store)

    assert final.read_bytes() == content
    # URL built only from the pin — fixed host + immutable revision.
    assert seen_urls == ["https://huggingface.co/o/r/resolve/rev1234567890/m.gguf"]
    # Activation writes the verification marker; no .part residue remains.
    assert is_verified(profile, final)
    assert list(store.glob("*.part")) == []


async def test_download_progress_is_reported_and_bounded(tmp_path: Path) -> None:
    content = b"x" * (9 * 1024 * 1024)  # > one 4 MiB progress step
    profile = _profile(content)
    seen: list[tuple[int, int]] = []

    async def on_progress(done: int, total: int) -> None:
        seen.append((done, total))

    def _ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=content)

    downloader = ModelDownloader(client=_client(_ok))
    await downloader.download(profile, tmp_path, on_progress=on_progress)

    assert seen, "progress must be reported for multi-MB downloads"
    # Total always comes from the pin (HF may omit content-length).
    assert all(total == profile.expected_size for _, total in seen)
    assert seen[-1] == (profile.expected_size, profile.expected_size)


async def test_cancellation_raises_and_cleans_partial(tmp_path: Path) -> None:
    content = b"y" * 100
    profile = _profile(content)
    cancel = asyncio.Event()
    cancel.set()  # cancelled before the first chunk is written

    def _ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=content)

    downloader = ModelDownloader(client=_client(_ok))
    with pytest.raises(ModelDownloadError, match="cancelled"):
        await downloader.download(profile, tmp_path, cancel_event=cancel)

    assert not (tmp_path / profile.filename).exists()
    assert list(tmp_path.glob("*.part")) == []


async def test_verification_failure_never_activates(tmp_path: Path) -> None:
    content = b"z" * 500
    wrong_content = b"w" * 500  # same size, different hash
    profile = _profile(content)

    def _bad(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=wrong_content)

    downloader = ModelDownloader(client=_client(_bad))
    with pytest.raises(ModelVerificationError):
        await downloader.download(profile, tmp_path)

    # §10: a failed artifact is cleaned up and never renamed into place.
    assert not (tmp_path / profile.filename).exists()
    assert list(tmp_path.glob("*.part")) == []


async def test_network_error_wrapped_and_cleaned(tmp_path: Path) -> None:
    profile = _profile(b"q")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    downloader = ModelDownloader(client=_client(handler))
    with pytest.raises(ModelDownloadError, match="failed"):
        await downloader.download(profile, tmp_path)
    assert list(tmp_path.glob("*.part")) == []


async def test_http_error_status_wrapped(tmp_path: Path) -> None:
    profile = _profile(b"q")

    def _unavailable(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    downloader = ModelDownloader(client=_client(_unavailable))
    with pytest.raises(ModelDownloadError, match="HTTP 503"):
        await downloader.download(profile, tmp_path)


# -- artifact status states --------------------------------------------------------------


def test_artifact_status_states(tmp_path: Path) -> None:
    content = b"abc123"
    profile = _profile(content)
    path = tmp_path / "m.gguf"

    assert artifact_status(profile, path).state is ArtifactState.MISSING

    path.write_bytes(content)
    assert artifact_status(profile, path).state is ArtifactState.UNVERIFIED

    mark_verified(profile, path)
    assert artifact_status(profile, path).state is ArtifactState.VERIFIED

    # Size mismatch wins over a stale marker: corrupt requires repair.
    path.write_bytes(b"short")
    assert artifact_status(profile, path).state is ArtifactState.CORRUPT


# -- management facade ---------------------------------------------------------------------


async def test_model_management_verify_marks_verified(tmp_path: Path) -> None:
    content = b"m" * 64
    profile = _profile(content)
    model_file = tmp_path / "store" / profile.filename
    model_file.parent.mkdir()
    model_file.write_bytes(content)

    management = ModelManagement(
        profile=profile, model_file=model_file, downloader=ModelDownloader()
    )
    assert management.status().state is ArtifactState.UNVERIFIED
    assert await management.verify() is True
    assert management.status().state is ArtifactState.VERIFIED


async def test_model_management_verify_rejects_corrupt(tmp_path: Path) -> None:
    content = b"m" * 64
    profile = _profile(content)
    model_file = tmp_path / "store" / profile.filename
    model_file.parent.mkdir()
    model_file.write_bytes(b"w" * len(content))  # same size, wrong bytes

    management = ModelManagement(
        profile=profile, model_file=model_file, downloader=ModelDownloader()
    )
    assert await management.verify() is False
    assert not is_verified(profile, model_file)
