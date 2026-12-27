"""Translation use case (plan §11 Translate view backend; §12 caching).

Sentences are translated by the local model with structured output, cached
offline under the full §12 key scheme, and recorded in history only on
validated success. Failures are honest and never cached: provider errors
produce a NOT_FOUND result with a caveat; cancelled tasks propagate through
the worker bridge without storing anything (§12).
"""

from __future__ import annotations

import unicodedata

from vocabloom.application.cache import CacheContext, compute_cache_key
from vocabloom.application.prompts import PromptEngine
from vocabloom.domain.enums import EvidenceKind, Language, LookupStatus
from vocabloom.domain.errors import InvalidQueryError, ProviderError
from vocabloom.domain.models import (
    HistoryRecord,
    TranslationDraft,
    TranslationResult,
)
from vocabloom.domain.protocols import HistoryStore, LLMProvider, TranslationCache


def normalize_sentence(raw: str) -> str:
    """NFC + trim + collapse internal whitespace — cache-stable display text."""
    return " ".join(unicodedata.normalize("NFC", raw).split())


class TranslationCoordinator:
    """Translates sentences via the local model with §12 caching + history."""

    def __init__(
        self,
        *,
        provider: LLMProvider | None = None,
        prompts: PromptEngine | None = None,
        cache: TranslationCache | None = None,
        history: HistoryStore | None = None,
        cache_context: CacheContext | None = None,
    ) -> None:
        self._provider = provider
        self._prompts = prompts if prompts is not None else PromptEngine()
        self._cache = cache
        self._history = history
        self._cache_context = cache_context

    async def translate(
        self, text: str, *, source_language: Language, target_language: Language
    ) -> TranslationResult:
        """Translate one sentence/paragraph; never raises for model failures."""
        normalized = normalize_sentence(text)
        if not normalized:
            raise InvalidQueryError("translation input is empty after normalization")

        # Render early so unsupported directions fail fast regardless of
        # provider/cache state (template loading is functools-cached).
        request = self._prompts.render_translation(
            text=normalized,
            source_language=source_language,
            target_language=target_language,
        )

        cache_key: str | None = None
        if self._cache is not None and self._cache_context is not None:
            cache_key = compute_cache_key(
                # Rotated with template v2 (typo-correction disclosure): pre-change
                # cached translations must never replay under new semantics.
                task="translate_v2",
                query_norm=normalized,
                source_language=source_language,
                target_language=target_language,
                context=self._cache_context,
            )
            cached_json = await self._cache.get_cached_translation(cache_key)
            if cached_json is not None:
                result = TranslationResult.model_validate_json(cached_json)
                return result.model_copy(update={"cached": True})

        if self._provider is None:
            # Dictionary-only mode: honest unavailability, never invented text.
            return TranslationResult(
                source_text=normalized,
                source_language=source_language,
                target_language=target_language,
                status=LookupStatus.NOT_FOUND,
                caveat="No local model is available for translation.",
            )

        try:
            draft = await self._provider.generate(request, TranslationDraft)
        except ProviderError as exc:
            # §12: failed responses are never cached; surface the reason.
            return TranslationResult(
                source_text=normalized,
                source_language=source_language,
                target_language=target_language,
                status=LookupStatus.NOT_FOUND,
                caveat=f"Translation unavailable: {exc}",
            )

        if (draft.translation or "").strip().casefold() == normalized.casefold():
            # §12 honesty: a model that echoes its input has NOT translated it.
            # Never cache, never present as FOUND (user report 2026-12-27).
            return TranslationResult(
                source_text=normalized,
                source_language=source_language,
                target_language=target_language,
                status=LookupStatus.NOT_FOUND,
                caveat="The model returned the input unchanged — no translation available.",
            )

        correction_note: str | None = None
        if (
            draft.source_corrected
            and draft.source_corrected.strip().casefold() != normalized.casefold()
        ):
            correction_note = (
                f"The input may contain a typo; the model translated it as "
                f'"{draft.source_corrected.strip()}". Note:'
            )
        note_parts = [part for part in (correction_note, draft.note) if part]

        result = TranslationResult(
            source_text=normalized,
            source_language=source_language,
            target_language=target_language,
            status=LookupStatus.FOUND,
            translation=draft.translation,
            note=" ".join(note_parts) if note_parts else None,
            evidence_kind=EvidenceKind.AI_GENERATED,
        )

        if cache_key is not None and self._cache is not None:
            await self._cache.cache_translation(cache_key, result.model_dump_json())
        if self._history is not None:
            await self._history.record_history(
                HistoryRecord(
                    query=normalized,
                    title=normalized[:256],
                    source_language=source_language,
                    target_language=target_language,
                    kind="translation",
                    status=result.status,
                    result_json=result.model_dump_json(),
                )
            )
        return result
