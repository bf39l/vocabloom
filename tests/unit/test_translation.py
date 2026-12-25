"""Unit tests for TranslationCoordinator (plan §11 Translate backend, §12).

Covers provenance labelling (AI_GENERATED — never presented as lexicon data),
offline caching with whitespace-normalised keys, honest failure modes that are
never cached (§12), fail-fast direction validation, and history recording.
"""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

import pytest
from pydantic import BaseModel, ValidationError

from ai_dictionary.application.cache import CacheContext, compute_cache_key
from ai_dictionary.application.translation import (
    TranslationCoordinator,
    normalize_sentence,
)
from ai_dictionary.domain.enums import EvidenceKind, Language, LookupStatus
from ai_dictionary.domain.errors import (
    InvalidModelOutputError,
    InvalidQueryError,
    ProviderError,
)
from ai_dictionary.domain.models import (
    GenerationRequest,
    ModelLookupDraft,
    TranslationDraft,
)
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository

T = TypeVar("T", bound=BaseModel)


class FakeTranslationProvider:
    """Queued draft responses; counts calls; optional error.

    Drafts are validated against the requested response model exactly like the
    real provider does — a wrong-shaped draft raises InvalidModelOutputError.
    """

    def __init__(
        self,
        drafts: tuple[BaseModel, ...] = (TranslationDraft(translation="你好"),),
        error: Exception | None = None,
    ) -> None:
        self._drafts = drafts or (TranslationDraft(translation="你好"),)
        self._error = error
        self.calls = 0

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        if self._error is not None:
            raise self._error
        draft = self._drafts[min(self.calls, len(self._drafts) - 1)]
        self.calls += 1
        try:
            return response_model.model_validate(draft.model_dump())
        except ValidationError as exc:
            raise InvalidModelOutputError("invalid draft shape") from exc

    async def close(self) -> None:
        pass


def _context() -> CacheContext:
    return CacheContext(
        model_fingerprint="test-model",
        prompt_version="v1",
        schema_version=1,
        dataset_version="dev-20261225",
    )


def _translate_key(text: str) -> str:
    return compute_cache_key(
        task="translate",
        query_norm=text,
        source_language=Language.EN,
        target_language=Language.ZH_HANS,
        context=_context(),
    )


# -- normalisation ---------------------------------------------------------------------


def test_normalize_sentence_collapses_whitespace() -> None:
    assert normalize_sentence("  hello\n\n  world  ") == "hello world"
    # NFC is preserved (composition order), case is untouched.
    assert normalize_sentence("NFCé") == "NFCé"


# -- happy path + provenance ---------------------------------------------------------------


async def test_happy_path_provenance_and_history(tmp_path: Path) -> None:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    provider = FakeTranslationProvider(
        (TranslationDraft(translation="你好，世界", note="literal: hello world"),)
    )
    coordinator = TranslationCoordinator(
        provider=provider, cache=repo, history=repo, cache_context=_context()
    )

    result = await coordinator.translate(
        "Hello, world", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert result.status is LookupStatus.FOUND
    assert result.translation == "你好，世界"
    assert result.note == "literal: hello world"
    # §12: AI output is always labelled — never presented as verified data.
    assert result.evidence_kind is EvidenceKind.AI_GENERATED
    assert not result.cached

    items = await repo.list_history()
    assert len(items) == 1
    assert items[0].kind == "translation"


# -- caching ---------------------------------------------------------------------------------


async def test_cache_hit_skips_provider_and_rehistory(tmp_path: Path) -> None:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    provider = FakeTranslationProvider((TranslationDraft(translation="你好"),))
    coordinator = TranslationCoordinator(
        provider=provider, cache=repo, history=repo, cache_context=_context()
    )

    first = await coordinator.translate(
        "hello", source_language=Language.EN, target_language=Language.ZH_HANS
    )
    # Whitespace differences normalise to the same §12 key.
    second = await coordinator.translate(
        "  hello  ", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert provider.calls == 1
    assert not first.cached
    assert second.cached
    assert second.translation == "你好"
    # The original success is recorded once; replays are not re-recorded.
    assert len(await repo.list_history()) == 1


async def test_cache_key_is_direction_sensitive(tmp_path: Path) -> None:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    provider = FakeTranslationProvider((TranslationDraft(translation="x"),))
    coordinator = TranslationCoordinator(
        provider=provider, cache=repo, history=repo, cache_context=_context()
    )

    await coordinator.translate(
        "hello", source_language=Language.EN, target_language=Language.ZH_HANS
    )
    # Reverse direction must NOT hit the EN→ZH entry.
    result = await coordinator.translate(
        "hello", source_language=Language.ZH_HANS, target_language=Language.EN
    )
    assert not result.cached
    assert provider.calls == 2


# -- honest failures are never cached (§12) -----------------------------------------------------


async def test_provider_error_is_honest_and_never_cached(tmp_path: Path) -> None:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    provider = FakeTranslationProvider(error=ProviderError("server exploded"))
    coordinator = TranslationCoordinator(
        provider=provider, cache=repo, history=repo, cache_context=_context()
    )

    result = await coordinator.translate(
        "hello", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert result.status is LookupStatus.NOT_FOUND
    assert result.translation is None
    assert "server exploded" in (result.caveat or "")
    assert await repo.get_cached_translation(_translate_key("hello")) is None
    assert await repo.list_history() == ()


async def test_invalid_model_output_is_honest_and_never_cached(
    tmp_path: Path,
) -> None:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    # A lookup draft has the wrong shape for TranslationDraft → validation fails.
    provider = FakeTranslationProvider(drafts=(ModelLookupDraft(),))
    coordinator = TranslationCoordinator(
        provider=provider, cache=repo, history=repo, cache_context=_context()
    )

    result = await coordinator.translate(
        "hello", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert result.status is LookupStatus.NOT_FOUND
    assert await repo.get_cached_translation(_translate_key("hello")) is None


async def test_no_provider_is_honest_not_invented() -> None:
    coordinator = TranslationCoordinator()  # dictionary-only mode
    result = await coordinator.translate(
        "hello", source_language=Language.EN, target_language=Language.ZH_HANS
    )
    assert result.status is LookupStatus.NOT_FOUND
    assert result.translation is None
    assert "No local model" in (result.caveat or "")


# -- input validation ---------------------------------------------------------------------------


async def test_empty_input_raises() -> None:
    coordinator = TranslationCoordinator(provider=FakeTranslationProvider())
    with pytest.raises(InvalidQueryError):
        await coordinator.translate(
            "   \n  ", source_language=Language.EN, target_language=Language.ZH_HANS
        )


async def test_unsupported_direction_fails_fast() -> None:
    # Direction validation happens before provider/cache checks.
    coordinator = TranslationCoordinator()
    with pytest.raises(ValueError, match="unsupported translation direction"):
        await coordinator.translate(
            "hello", source_language=Language.EN, target_language=Language.EN
        )
