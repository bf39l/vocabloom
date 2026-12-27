"""Instruction-aware compose/rewrite via the model (plan §11 amendments 2026-12-26…c).

Mirrors TranslationCoordinator's discipline — bounded DTOs, §12 caching under
its own task key, honest never-cached failures, AI_GENERATED provenance — with
deliberate differences: no direction languages (output keeps the source
language unless the request says otherwise) and instruction-aware semantics
(amendment 2026-12-27c): the input may carry a request about the material
("write a reply"), which the model fulfils; tone rewrite is the default.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable

from ai_dictionary.application.cache import CacheContext, compute_cache_key
from ai_dictionary.application.prompts import PromptEngine
from ai_dictionary.domain.enums import EvidenceKind, LookupStatus
from ai_dictionary.domain.errors import (
    InvalidModelOutputError,
    InvalidQueryError,
    ProviderError,
)
from ai_dictionary.domain.models import (
    ModelComposeAnalysis,
    ModelRewriteDraft,
    RewriteResult,
)
from ai_dictionary.domain.protocols import (
    LLMProvider,
    RewriteCache,
    RewriteHistoryRecorder,
)

#: Supported rewrite tones — the UI combo and coordinator validation share this list.
REWRITE_TONES: tuple[str, ...] = ("neutral", "professional", "friendly", "concise")

#: Input bound mirroring the result model's field limit (§6 bounded DTOs).
MAX_REWRITE_INPUT_CHARS = 4096


def normalize_rewrite_text(raw: str) -> str:
    """NFC + per-line trim; paragraph breaks survive (emails are multi-line).

    Deliberately NOT ``normalize_sentence`` — collapsing whitespace would
    destroy the paragraph structure users expect preserved in rewrites.
    """
    lines = [line.strip() for line in unicodedata.normalize("NFC", raw).splitlines()]
    return "\n".join(lines).strip()


class RewriteCoordinator:
    """Rewrites user-supplied emails/messages; never raises for model failures."""

    def __init__(
        self,
        *,
        provider: LLMProvider | None = None,
        prompts: PromptEngine | None = None,
        cache: RewriteCache | None = None,
        history: RewriteHistoryRecorder | None = None,
        cache_context: CacheContext | None = None,
    ) -> None:
        self._provider = provider
        self._prompts = prompts if prompts is not None else PromptEngine()
        self._cache = cache
        self._history = history
        self._cache_context = cache_context

    async def rewrite(
        self,
        text: str,
        *,
        tone: str = "neutral",
        on_reasoning_delta: Callable[[str], None] | None = None,
    ) -> RewriteResult:
        """Rewrite one email/message; invalid input raises InvalidQueryError.

        ``on_reasoning_delta`` (plan §11 amendment 2026-12-27d) is forwarded to
        the provider so streaming backends can surface live deliberation; it
        never affects caching or recording.
        """
        normalized = normalize_rewrite_text(text)
        if not normalized:
            raise InvalidQueryError("rewrite input is empty after normalization")
        if len(normalized) > MAX_REWRITE_INPUT_CHARS:
            raise InvalidQueryError(
                f"rewrite input exceeds {MAX_REWRITE_INPUT_CHARS} characters — "
                "shorten it or split the message"
            )
        if tone not in REWRITE_TONES:
            raise InvalidQueryError(f"unsupported rewrite tone {tone!r}")

        # Thinking is ON for rewrites (plan §11 amendment 2026-12-27, measured:
        # schema compliance holds, ~4–5× latency accepted). The task key carries
        # ":think" so pre-amendment cache entries never replay as thinking results.
        cache_key: str | None = None
        if self._cache is not None and self._cache_context is not None:
            # Tone participates in the task key: same text, different tone →
            # different result, never a cross-tone replay (§12). The "compose"
            # namespace rotated from "rewrite" when instruction-aware semantics
            # landed (amendment 2026-12-27c) so pre-change entries can never
            # replay under the new meaning.
            cache_key = compute_cache_key(
                task=f"compose:{tone}:think",
                query_norm=normalized,
                context=self._cache_context,
            )
            cached_json = await self._cache.get_cached_rewrite(cache_key)
            if cached_json is not None:
                result = RewriteResult.model_validate_json(cached_json)
                return result.model_copy(update={"cached": True})

        # Stage 1 (amendment 2026-12-27e): let the LLM split content from
        # instruction instead of guessing boundaries from one blob. Runs only on
        # a cache miss — replays must not pay for analysis. Non-thinking and
        # cheap; on provider failure we degrade honestly to whole-input-as-
        # material with a visible note.
        analysis: ModelComposeAnalysis | None = None
        parse_failed = False
        if self._provider is not None:
            try:
                analysis = await self._provider.generate(
                    self._prompts.render_compose_analysis(text=normalized),
                    ModelComposeAnalysis,
                )
            except ProviderError:
                parse_failed = True
        content = analysis.content if analysis is not None else normalized
        instruction = analysis.instruction if analysis is not None else None

        request = self._prompts.render_rewrite(
            content=content,
            instruction=instruction,
            tone=tone,
            enable_thinking=True,
            on_reasoning_delta=on_reasoning_delta,
        )

        if self._provider is None:
            # Dictionary-only mode: honest unavailability, never invented text.
            return RewriteResult(
                original_text=normalized,
                tone=tone,
                status=LookupStatus.NOT_FOUND,
                caveat="No local model is available for rewriting.",
            )

        draft: ModelRewriteDraft | None = None
        reasoning: str | None = None
        failure: str | None = None
        fallback_used = False
        try:
            draft, reasoning = await self._provider.generate_with_reasoning(
                request, ModelRewriteDraft
            )
        except InvalidModelOutputError as exc:
            # Measured 2026-12-27 on the real bundle model: a thinking run can
            # spend the whole token budget on deliberation (finish=length with
            # empty or degenerate content). Recovery depends on whether an
            # instruction is present:
            # - WITH instruction: fast mode never fulfils explicit requests on
            #   this model class (measured 0/6 across prompt framings), so
            #   degrading to it would silently change semantics. Retry the
            #   deliberation once instead; if that also fails, stay honest.
            # - WITHOUT instruction: fast mode preserves rewrite semantics, so
            #   fall back to it and say which mode produced the result (§ honesty).
            if request.enable_thinking is True and instruction is not None:
                try:
                    draft, reasoning = await self._provider.generate_with_reasoning(
                        request, ModelRewriteDraft
                    )
                except ProviderError as retry_exc:
                    failure = (
                        "Could not produce a reliable result for this request — "
                        f"deliberation was truncated twice. Try again or simplify the "
                        f"message. ({retry_exc})"
                    )
            elif request.enable_thinking is True:
                try:
                    draft, reasoning = await self._provider.generate_with_reasoning(
                        request.model_copy(update={"enable_thinking": False}),
                        ModelRewriteDraft,
                    )
                    fallback_used = True
                except ProviderError as retry_exc:
                    failure = str(retry_exc)
            else:
                failure = str(exc)
        except ProviderError as exc:
            # §12: failed responses are never cached; surface the reason.
            failure = str(exc)

        if draft is None:
            return RewriteResult(
                original_text=normalized,
                tone=tone,
                status=LookupStatus.NOT_FOUND,
                caveat=f"Rewrite unavailable: {failure}",
            )

        note = draft.note
        markers: list[str] = []
        if parse_failed:
            markers.append("Request parsing unavailable — treated whole input as material.")
        if fallback_used:
            markers.append("Thinking run truncated for this input — rewritten in fast mode.")
        for marker in markers:
            note = f"{note} · {marker}" if note else marker

        result = RewriteResult(
            original_text=normalized,
            tone=tone,
            status=LookupStatus.FOUND,
            rewritten=draft.rewritten,
            note=note,
            # Defensive bound: the DTO caps reasoning at 16k chars; a runaway
            # deliberation must never fail result construction.
            reasoning=(reasoning[:16_384] if reasoning else None),
            evidence_kind=EvidenceKind.AI_GENERATED,
        )
        if cache_key is not None and self._cache is not None:
            await self._cache.cache_rewrite(cache_key, result.model_dump_json())
        if self._history is not None:
            # Only fresh completions are recorded — replays returned above and
            # failures never reach here (§12; plan §11 amendment 2026-12-27).
            await self._history.record_rewrite(
                original_text=normalized,
                tone=tone,
                rewritten=draft.rewritten,
                note=draft.note,
                cached=False,
            )
        return result
