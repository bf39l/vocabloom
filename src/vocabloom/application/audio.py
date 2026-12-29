"""Pronunciation-audio orchestration (ADR-0007).

Cache-first: when both preferred variants (uk/us) are already stored the call
returns from disk with ZERO network traffic — clearing history or bookmarks never
forces a re-fetch, because audio lives in its own table + files under user-data.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from vocabloom.application.retrieval import RetrievalPolicy
from vocabloom.domain.enums import Language
from vocabloom.domain.errors import RetrievalUnavailableError
from vocabloom.domain.models import AudioClip
from vocabloom.infrastructure.retrieval.audio import PronunciationAudioFetcher
from vocabloom.infrastructure.storage.app_state import AppStateRepository

#: Variants surfaced first; both cached ⇒ no network at all.
_PREFERRED_VARIANTS: tuple[str, ...] = ("uk", "us")


class PronunciationCoordinator:
    def __init__(
        self,
        *,
        fetcher: PronunciationAudioFetcher | None,
        store: AppStateRepository | None,
        policy: RetrievalPolicy | None,
        audio_dir: Path,
    ) -> None:
        self._fetcher = fetcher
        self._store = store
        self._policy = policy
        self._audio_dir = audio_dir

    @property
    def enabled(self) -> bool:
        """Consent state; the worker mutates it on its loop (bridge rule)."""
        return self._policy is not None and self._policy.enabled

    def set_enabled(self, value: bool) -> None:
        if self._policy is not None:
            self._policy.enabled = value

    async def pronunciations(self, headword: str, language: Language) -> tuple[AudioClip, ...]:
        """Cached clips first; honest empty tuple when unavailable or unverified."""
        if self._fetcher is None or self._store is None:
            return ()
        if self._policy is not None and not self._policy.enabled:
            return ()  # §8 opt-in gate

        cached_variants = await self._store.list_audio_variants(headword, language)
        if cached_variants:
            # Zero-network replay once ANY clip is on disk: stability over
            # freshness for audio (user decision 2026-12-29).
            clips: list[AudioClip] = []
            for variant in _PREFERRED_VARIANTS:
                stored = await self._store.get_audio_clip(headword, language, variant)
                if stored is None:
                    continue
                path = self._path_for(headword, language, variant, stored.filename)
                if path.is_file():
                    clips.append(stored.model_copy(update={"local_path": str(path)}))
            return tuple(clips)

        try:
            # No variant restriction: every English recording surfaces (ordered
            # by preference), labelled with its derived accent.
            fetched = await self._fetcher.fetch_clips(headword, language)
        except RetrievalUnavailableError:
            return ()  # failures are never cached and never invented

        out: list[AudioClip] = []
        for clip in fetched:
            stored = await self._store.get_audio_clip(headword, language, clip.variant)
            path = self._path_for(headword, language, clip.variant, clip.filename)
            if stored is not None and path.is_file():
                out.append(clip.model_copy(update={"local_path": str(path)}))
                continue
            try:
                data = await self._fetcher.download(clip)
            except RetrievalUnavailableError:
                continue  # skip this variant honestly; others may still work
            sha256 = hashlib.sha256(data).hexdigest()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            await self._store.save_audio_clip(
                clip, headword=headword, language=language, sha256=sha256, ext=path.suffix
            )
            out.append(clip.model_copy(update={"local_path": str(path)}))
        return tuple(out)

    def _path_for(self, headword: str, language: Language, variant: str, filename: str) -> Path:
        suffix = Path(filename).suffix or ".ogg"
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in headword)[:64]
        return self._audio_dir / f"{safe}-{language.value}-{variant}{suffix}"
