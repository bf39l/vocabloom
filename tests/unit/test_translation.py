"""Unit tests for TranslationCoordinator (plan §11 Translate backend, §12).

Covers provenance labelling (AI_GENERATED — never presented as lexicon data),
offline caching with whitespace-normalised keys, honest failure modes that are
never cached (§12), fail-fast direction validation, and history recording.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from vocabloom.application.cache import CacheContext, compute_cache_key
from vocabloom.application.prompts import PromptEngine
from vocabloom.application.translation import (
    TranslationCoordinator,
    normalize_sentence,
)
from vocabloom.domain.enums import EvidenceKind, Language, LookupStatus
from vocabloom.domain.errors import InvalidQueryError, ProviderError
from vocabloom.domain.models import ModelLookupDraft, TranslationDraft, TranslationResult
from vocabloom.infrastructure.storage.app_state import AppStateRepository
from vocabloom.testing.fakes import FakeTranslationProvider

EN = Language.EN
ZH = Language.ZH_HANS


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
        drafts=(TranslationDraft(translation="你好，世界", note="literal: hello world"),)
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
    provider = FakeTranslationProvider(drafts=(TranslationDraft(translation="你好"),))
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

    assert len(provider.calls) == 1
    assert not first.cached
    assert second.cached
    assert second.translation == "你好"
    # The original success is recorded once; replays are not re-recorded.
    assert len(await repo.list_history()) == 1


async def test_cache_key_is_direction_sensitive(tmp_path: Path) -> None:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    provider = FakeTranslationProvider(drafts=(TranslationDraft(translation="x"),))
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
    assert len(provider.calls) == 2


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


async def test_echo_guard_never_presents_source_as_translation(tmp_path: Path) -> None:
    # User report 2026-12-27: a misconfigured direction made the model echo its
    # input and the app showed it as a successful translation. The coordinator
    # must treat an unchanged echo as NOT_FOUND with an honest caveat, uncached.
    from vocabloom.application.translation import TranslationCoordinator

    provider = FakeTranslationProvider(drafts=(TranslationDraft(translation="hello, world"),))
    cache = AppStateRepository(tmp_path / "app.sqlite")
    coordinator = TranslationCoordinator(prompts=PromptEngine(), provider=provider, cache=cache)

    result = await coordinator.translate("hello, world", source_language=EN, target_language=ZH)
    assert result.status is LookupStatus.NOT_FOUND
    assert "unchanged" in (result.caveat or "")

    # Not cached: a retry calls the provider again.
    await coordinator.translate("hello, world", source_language=EN, target_language=ZH)
    assert len(provider.calls) == 2


async def test_typo_correction_is_disclosed_not_silent(tmp_path: Path) -> None:
    # User decision 2026-12-27: "hello, worlt" must surface the guessed source
    # ("hello, world") as a disclosure note alongside the translation.
    from vocabloom.application.translation import TranslationCoordinator

    provider = FakeTranslationProvider(
        drafts=(TranslationDraft(translation="你好，世界", source_corrected="hello, world"),)
    )
    coordinator = TranslationCoordinator(prompts=PromptEngine(), provider=provider)

    result = await coordinator.translate("hello, worlt", source_language=EN, target_language=ZH)
    assert result.status is LookupStatus.FOUND
    assert result.translation == "你好，世界"
    assert result.note is not None
    assert "hello, world" in result.note
    assert "typo" in result.note


def test_correction_note_precedes_translation_in_render() -> None:
    # The disclosure must be read BEFORE the translation it produced.
    from vocabloom.ui.main_window import format_translation_result

    rendered = format_translation_result(
        TranslationResult(
            source_text="hello, worlt",
            source_language=EN,
            target_language=ZH,
            status=LookupStatus.FOUND,
            translation="你好，世界",
            note='The input may contain a typo; the model translated it as "hello, world". Note:',
        )
    )
    lines = rendered.splitlines()
    typo_lines = [line for line in lines if "typo" in line]
    assert typo_lines
    assert lines.index(typo_lines[0]) < lines.index("你好，世界")
