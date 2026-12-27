"""Unit tests for the RewriteCoordinator (plan §11 amendment 2026-12-26).

Mirrors the translation coordinator's discipline: bounded DTOs, §12 caching
under its own task key with tone separation, honest never-cached failures,
AI_GENERATED provenance. No network — a local fake provider captures requests.
"""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar, cast

import pytest
from pydantic import BaseModel

from ai_dictionary.application.cache import CacheContext, compute_cache_key
from ai_dictionary.application.prompts import PromptEngine
from ai_dictionary.application.rewrite import (
    MAX_REWRITE_INPUT_CHARS,
    REWRITE_TONES,
    RewriteCoordinator,
    normalize_rewrite_text,
)
from ai_dictionary.domain.enums import EvidenceKind, Language, LookupStatus
from ai_dictionary.domain.errors import (
    InferenceUnavailableError,
    InvalidModelOutputError,
    InvalidQueryError,
    ProviderError,
)
from ai_dictionary.domain.models import GenerationRequest, ModelRewriteDraft
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository

T = TypeVar("T", bound=BaseModel)

_CONTEXT = CacheContext(
    model_fingerprint="fp-test",
    prompt_version="v1",
    schema_version=1,
    dataset_version="test-pack",
)


class _FakeRewriteProvider:
    """Captures requests; returns a canned draft or raises the configured error."""

    def __init__(
        self, *, draft: ModelRewriteDraft | None = None, error: Exception | None = None
    ) -> None:
        self.calls: list[GenerationRequest] = []
        self._draft = draft or ModelRewriteDraft(rewritten="Rewritten text.")
        self._error = error

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        self.calls.append(request)
        assert response_model is ModelRewriteDraft  # the coordinator's contract
        if self._error is not None:
            raise self._error
        return cast(T, self._draft)

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        return await self.generate(request, response_model), None

    async def close(self) -> None:
        pass


# -- normalization -----------------------------------------------------------------------


def test_normalize_preserves_paragraph_breaks() -> None:
    raw = "  Dear Sir,\n\n\n  Thank you for your email.  \nBest, Bo  "
    normalized = normalize_rewrite_text(raw)
    assert "\n\n" in normalized  # paragraph structure survives (emails!)
    assert normalized.startswith("Dear Sir,")
    assert normalized.endswith("Best, Bo")


# -- happy path + prompt contract ----------------------------------------------------------


async def test_success_returns_ai_generated_result() -> None:
    provider = _FakeRewriteProvider(
        draft=ModelRewriteDraft(
            rewritten="Dear team,\n\nFollowing up on…", note="Tightened opening."
        )
    )
    coordinator = RewriteCoordinator(provider=provider)

    result = await coordinator.rewrite("hey guys need to follow up on stuff", tone="professional")

    assert result.status is LookupStatus.FOUND
    assert result.rewritten == "Dear team,\n\nFollowing up on…"
    assert result.note == "Tightened opening."
    assert result.evidence_kind is EvidenceKind.AI_GENERATED
    assert result.cached is False
    # The single context-aware call carries the whole input plus the tone.
    request = provider.calls[0]
    assert "hey guys need to follow up on stuff" in request.user_prompt
    assert "professional" in request.user_prompt
    assert 0 < request.max_output_tokens <= 4096
    # Thinking is ON for rewrites (plan §11 amendment 2026-12-27).
    assert request.enable_thinking is True


async def test_render_rewrite_covers_all_tones() -> None:
    engine = PromptEngine()
    for tone in REWRITE_TONES:
        request = engine.render_rewrite(text="Hello there", tone=tone)
        assert tone in request.user_prompt
        assert "Hello there" in request.user_prompt


def test_render_rewrite_embeds_whole_input_and_tone() -> None:
    # Amendment 2026-12-27f: no parse stage — the model reads the whole input,
    # including any embedded request, and decides what to produce.
    engine = PromptEngine()
    request = engine.render_rewrite(
        text="Hi, shipping is $5.23\nneed create an email reply", tone="neutral"
    )
    assert "need create an email reply" in request.user_prompt
    assert "Hi, shipping is $5.23" in request.user_prompt
    assert "neutral" in request.user_prompt


# -- §12 caching ---------------------------------------------------------------------------


async def test_cache_replays_without_second_generation(tmp_path: Path) -> None:
    provider = _FakeRewriteProvider()
    app_state = AppStateRepository(tmp_path / "app.sqlite")
    coordinator = RewriteCoordinator(provider=provider, cache=app_state, cache_context=_CONTEXT)

    first = await coordinator.rewrite("Same text", tone="neutral")
    second = await coordinator.rewrite("Same text", tone="neutral")

    assert first.cached is False
    assert second.cached is True
    assert second.rewritten == first.rewritten
    assert len(provider.calls) == 1  # single generation; replay adds none


async def test_cache_keys_separate_tones(tmp_path: Path) -> None:
    provider = _FakeRewriteProvider()
    app_state = AppStateRepository(tmp_path / "app.sqlite")
    coordinator = RewriteCoordinator(provider=provider, cache=app_state, cache_context=_CONTEXT)

    await coordinator.rewrite("Same text", tone="neutral")
    result = await coordinator.rewrite("Same text", tone="concise")

    # Different tone → different task key → fresh generation, no cross-replay.
    assert result.cached is False
    assert len(provider.calls) == 2  # one generation per miss


def test_cache_key_omits_direction_for_monolingual_task() -> None:
    keyed = compute_cache_key(task="rewrite:neutral", query_norm="x", context=_CONTEXT)
    directional = compute_cache_key(
        task="translate",
        query_norm="x",
        context=_CONTEXT,
        source_language=Language.EN,
        target_language=Language.ZH_HANS,
    )
    assert keyed != directional  # task component separates the namespaces


# -- reasoning channel (§11 amendment 2026-12-27) -------------------------------------------


class _ReasoningProvider:
    """Backend that exposes a separate deliberation channel."""

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        return cast(T, ModelRewriteDraft(rewritten="Polished."))

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        draft = await self.generate(request, response_model)
        return draft, "Let me consider the tone…"

    async def close(self) -> None:
        pass


async def test_reasoning_surfaces_in_result() -> None:
    result = await RewriteCoordinator(provider=_ReasoningProvider()).rewrite("hey team")
    assert result.status is LookupStatus.FOUND
    assert result.reasoning == "Let me consider the tone…"


async def test_reasoning_delta_hook_is_forwarded_to_provider() -> None:
    # Amendment 2026-12-27d: the coordinator passes the streaming hook through;
    # a streaming provider invokes it and the result is unaffected.
    collected: list[str] = []

    class _StreamingProvider(_ReasoningProvider):
        async def generate_with_reasoning(
            self, request: GenerationRequest, response_model: type[T]
        ) -> tuple[T, str | None]:
            if request.on_reasoning_delta is not None:
                request.on_reasoning_delta("delta-1 ")
                request.on_reasoning_delta("delta-2")
            return await super().generate_with_reasoning(request, response_model)

    result = await RewriteCoordinator(provider=_StreamingProvider()).rewrite(
        "hey team", on_reasoning_delta=collected.append
    )

    assert collected == ["delta-1 ", "delta-2"]
    assert result.status is LookupStatus.FOUND


# -- runaway recovery policy (measured failure mode, amendment 2026-12-27f) ------------------


async def test_runaway_retries_thinking_then_degrades_with_note() -> None:
    # Measured: deliberation is stochastic but fast mode never fulfils embedded
    # requests on this model class — so a truncated run retries thinking once and
    # only then degrades, with the note saying which mode produced the result.
    class _AlwaysTruncatedThinking(_FakeRewriteProvider):
        async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
            self.calls.append(request)
            if request.enable_thinking is True:
                raise InvalidModelOutputError("deliberation truncated")
            return cast(T, ModelRewriteDraft(rewritten="Fast rewrite."))

    provider = _AlwaysTruncatedThinking()
    result = await RewriteCoordinator(provider=provider).rewrite(
        "Hi, shipping is $5.23", tone="neutral"
    )

    assert result.status is LookupStatus.FOUND
    assert [call.enable_thinking for call in provider.calls] == [True, True, False]
    assert "truncated twice" in (result.note or "")


async def test_runaway_recovers_on_second_thinking_attempt() -> None:
    attempts = {"n": 0}

    class _FlakyOnce(_FakeRewriteProvider):
        async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
            self.calls.append(request)
            if request.enable_thinking is True:
                attempts["n"] += 1
                if attempts["n"] == 1:
                    raise InvalidModelOutputError("deliberation truncated")
            return cast(T, ModelRewriteDraft(rewritten="Dear sender,\n\nThank you…"))

    provider = _FlakyOnce()
    result = await RewriteCoordinator(provider=provider).rewrite(
        "Hi, shipping is $5.23", tone="neutral"
    )

    assert result.status is LookupStatus.FOUND
    assert [call.enable_thinking for call in provider.calls] == [True, True]
    assert "truncated" not in (result.note or "")


class _AlwaysInvalidProvider:
    def __init__(self) -> None:
        self.calls: list[GenerationRequest] = []

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        self.calls.append(request)
        raise InvalidModelOutputError("empty content")

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        return await self.generate(request, response_model), None

    async def close(self) -> None:
        pass


async def test_fallback_failure_is_honest() -> None:
    provider = _AlwaysInvalidProvider()
    coordinator = RewriteCoordinator(provider=provider)

    result = await coordinator.rewrite("Some email", tone="neutral")

    assert result.status is LookupStatus.NOT_FOUND
    assert result.rewritten is None  # never invented text
    assert "Rewrite unavailable" in (result.caveat or "")
    assert len(provider.calls) == 3  # thinking, one retry, then fast mode — no more


async def test_non_validation_error_does_not_retry() -> None:
    class _UnavailableProvider:
        def __init__(self) -> None:
            self.calls: list[GenerationRequest] = []

        async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
            self.calls.append(request)
            raise InferenceUnavailableError("llama-server unreachable")

        async def generate_with_reasoning(
            self, request: GenerationRequest, response_model: type[T]
        ) -> tuple[T, str | None]:
            return await self.generate(request, response_model), None

        async def close(self) -> None:
            pass

    provider = _UnavailableProvider()
    coordinator = RewriteCoordinator(provider=provider)

    result = await coordinator.rewrite("Some email", tone="neutral")

    assert result.status is LookupStatus.NOT_FOUND
    # Server-state failures don't benefit from a retry: exactly one attempt.
    assert len(provider.calls) == 1


# -- persistent history (§11 amendment 2026-12-27) ------------------------------------------


class _FakeRecorder:
    def __init__(self) -> None:
        self.records: list[dict[str, object]] = []

    async def record_rewrite(
        self,
        *,
        original_text: str,
        tone: str,
        rewritten: str,
        note: str | None,
        cached: bool,
    ) -> None:
        self.records.append(
            {
                "original_text": original_text,
                "tone": tone,
                "rewritten": rewritten,
                "note": note,
                "cached": cached,
            }
        )


async def test_fresh_success_recorded_in_history() -> None:
    recorder = _FakeRecorder()
    coordinator = RewriteCoordinator(provider=_FakeRewriteProvider(), history=recorder)

    await coordinator.rewrite("hey team", tone="neutral")

    assert len(recorder.records) == 1
    record = recorder.records[0]
    assert record["original_text"] == "hey team"
    assert record["tone"] == "neutral"
    assert record["rewritten"] == "Rewritten text."
    assert record["cached"] is False


async def test_cache_replay_not_recorded(tmp_path: Path) -> None:
    recorder = _FakeRecorder()
    app_state = AppStateRepository(tmp_path / "app.sqlite")
    coordinator = RewriteCoordinator(
        provider=_FakeRewriteProvider(),
        cache=app_state,
        history=recorder,
        cache_context=_CONTEXT,
    )

    await coordinator.rewrite("Same text", tone="neutral")
    await coordinator.rewrite("Same text", tone="neutral")  # replay

    assert len(recorder.records) == 1  # §12: replays are never re-recorded


async def test_failure_not_recorded() -> None:
    recorder = _FakeRecorder()
    provider = _FakeRewriteProvider(error=ProviderError("boom"))
    coordinator = RewriteCoordinator(provider=provider, history=recorder)

    result = await coordinator.rewrite("hey team")

    assert result.status is LookupStatus.NOT_FOUND
    assert recorder.records == []  # §12: failures are never stored


# -- honest degradation ----------------------------------------------------------------------


async def test_no_provider_is_honest_not_found() -> None:
    coordinator = RewriteCoordinator(provider=None)
    result = await coordinator.rewrite("Some email text")
    assert result.status is LookupStatus.NOT_FOUND
    assert result.rewritten is None  # never invented text
    assert "No local model" in (result.caveat or "")


async def test_provider_failure_is_honest_and_never_cached(tmp_path: Path) -> None:
    provider = _FakeRewriteProvider(error=ProviderError("provider exploded"))
    app_state = AppStateRepository(tmp_path / "app.sqlite")
    coordinator = RewriteCoordinator(provider=provider, cache=app_state, cache_context=_CONTEXT)

    first = await coordinator.rewrite("Some email text")
    second = await coordinator.rewrite("Some email text")

    for result in (first, second):
        assert result.status is LookupStatus.NOT_FOUND
        assert "Rewrite unavailable" in (result.caveat or "")
    assert len(provider.calls) == 2  # one generation per miss; nothing cached


# -- input validation -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "tone"),
    [
        ("   \n\t ", "neutral"),  # empty after normalization
        ("x" * (MAX_REWRITE_INPUT_CHARS + 1), "neutral"),  # over the bound
        ("valid text", "shakespearean"),  # unsupported tone
    ],
)
async def test_invalid_input_raises(text: str, tone: str) -> None:
    coordinator = RewriteCoordinator(provider=_FakeRewriteProvider())
    with pytest.raises(InvalidQueryError):
        await coordinator.rewrite(text, tone=tone)
