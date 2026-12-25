"""Bundle-model management facade (plan §13): status, verify, download/repair.

Cohesive object handed to the UI layer through ApplicationServices so the
Settings view can show integrity state and trigger repair without knowing
transport details. All methods run on the caller's event loop (worker bridge);
blocking file work is pushed to threads so the loop keeps serving the UI.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from ai_dictionary.infrastructure.runtime.downloader import ModelDownloader, ProgressCallback
from ai_dictionary.infrastructure.runtime.manifest import (
    ArtifactStatus,
    ModelProfile,
    artifact_status,
    mark_verified,
    verify,
)


@dataclass(frozen=True, slots=True)
class ModelManagement:
    """The pinned bundle profile + its resolved file location + transport."""

    profile: ModelProfile
    model_file: Path
    downloader: ModelDownloader

    def status(self) -> ArtifactStatus:
        """Fast integrity state (stat + marker checks; no hashing)."""
        return artifact_status(self.profile, self.model_file)

    async def verify(self) -> bool:
        """Full SHA-256 pass in a worker thread; marks verified on success."""
        ok = await asyncio.to_thread(verify, self.profile, self.model_file)
        if ok:
            mark_verified(self.profile, self.model_file)
        return ok

    async def download(
        self,
        *,
        on_progress: ProgressCallback | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> Path:
        """Download/repair the bundle artifact; activates only after verification."""
        return await self.downloader.download(
            self.profile,
            self.model_file.parent,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )
