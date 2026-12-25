"""Streaming download of pinned model artifacts (plan §10/§13).

URLs are built ONLY from manifest pins (repo + immutable revision + filename);
nothing user- or model-supplied reaches the network layer. Downloads stream to
a ``*.part`` file, are verified against size + SHA-256 BEFORE activation, and
activate via atomic same-filesystem rename; interrupted downloads clean up
their partial file (§10: "resume or clean up"). Progress is reported through a
callback throttled by byte delta so UI signals stay bounded on multi-GB files.

The HuggingFace resolve endpoint redirects to its CDN; unlike the retrieval
fetcher (which rejects redirects), following redirects is required here and is
safe because the origin host + pinned revision are fixed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx

from ai_dictionary.domain.errors import ModelDownloadError, ModelVerificationError
from ai_dictionary.infrastructure.runtime.manifest import (
    ModelProfile,
    mark_verified,
    verify,
)

#: Emit progress at most every this many bytes (bounds signal volume on 2+ GB files).
_PROGRESS_STEP_BYTES = 4 * 1024 * 1024
_CHUNK_BYTES = 1 << 20

ProgressCallback = Callable[[int, int], Awaitable[None]]


class ModelDownloader:
    """Fetches a pinned artifact with verify-before-activate semantics."""

    def __init__(self, *, client: httpx.AsyncClient | None = None) -> None:
        #: Injectable for tests (MockTransport); production builds one per download.
        self._client = client

    async def download(
        self,
        profile: ModelProfile,
        target_dir: Path,
        *,
        on_progress: ProgressCallback | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> Path:
        """Download ``profile`` into ``target_dir``; returns the activated path.

        Raises :class:`ModelDownloadError` for network/IO failures and user
        cancellation, :class:`ModelVerificationError` when the artifact does
        not match its pin (never activated in that case).
        """
        url = f"https://huggingface.co/{profile.repo}/resolve/{profile.revision}/{profile.filename}"
        target_dir.mkdir(parents=True, exist_ok=True)
        final_path = target_dir / profile.filename
        part_path = final_path.with_suffix(final_path.suffix + ".part")

        client = self._client
        owns_client = client is None
        if client is None:
            # follow_redirects: the HF resolve → CDN redirect is expected (§10
            # pinned origin); every other retrieval-style guard stays off here.
            client = httpx.AsyncClient(follow_redirects=True)
        try:
            downloaded = 0
            next_report = _PROGRESS_STEP_BYTES
            try:
                async with client.stream("GET", url) as response:
                    if response.status_code != 200:
                        raise ModelDownloadError(f"HTTP {response.status_code} from artifact host")
                    with part_path.open("wb") as handle:
                        async for chunk in response.aiter_bytes(_CHUNK_BYTES):
                            if cancel_event is not None and cancel_event.is_set():
                                raise ModelDownloadError("download cancelled")
                            handle.write(chunk)
                            downloaded += len(chunk)
                            if on_progress is not None and downloaded >= next_report:
                                await on_progress(downloaded, profile.expected_size)
                                next_report = downloaded + _PROGRESS_STEP_BYTES
            except httpx.HTTPError as exc:
                raise ModelDownloadError(f"artifact download failed: {exc}") from exc
            finally:
                if owns_client:
                    await client.aclose()

            # Verify BEFORE activation (§10): size + SHA-256 against the pin.
            if not verify(profile, part_path):
                raise ModelVerificationError(
                    f"{profile.profile_id}: downloaded artifact failed verification"
                )
            if on_progress is not None:
                await on_progress(profile.expected_size, profile.expected_size)
            part_path.replace(final_path)  # atomic on same filesystem
            mark_verified(profile, final_path)
            return final_path
        except BaseException:
            # §10 cleanup of interrupted downloads (cancel, error, task kill).
            part_path.unlink(missing_ok=True)
            raise
