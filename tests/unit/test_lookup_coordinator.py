"""Lookup coordinator behaviour: lexical-first, honest failures, cancellation."""

import asyncio
from pathlib import Path

import pytest

from ai_dictionary.application.lookup import LookupCoordinator, normalize_query
from ai_dictionary.domain.enums import EvidenceKind, Language, LookupStatus
from ai_dictionary.domain.errors import InvalidQueryError, ProviderError
from ai_dictionary.domain.models import (
    ModelExampleDraft,
    ModelExamplesDraft,
    ModelLookupDraft,
    ModelSenseDraft,
)
from ai_dictionary.testing.fakes import (
    DEMO_ENTRIES,
    FakeLLMProvider,
    InMemoryLexiconRepository,
    UnavailableProvider,
)

EN = Language.EN
ZH = Language.ZH_HANS


def _coordinator(
    provider: FakeLLMProvider | None = None,
    entries: tuple[object, ...] = DEMO_ENTRIES,
) -> LookupCoordinator:
    lexicon = InMemoryLexiconRepository(entries=tuple(entries))  # type: ignore[arg-type]
    return LookupCoordinator(lexicon=lexicon, provider=provider)


class TestNormalization:
    def test_trim_and_nfc(self) -> None:
        assert normalize_query("  resilient \n") == "resilient"
        # NFC composes the decomposed form into a single codepoint sequence.
        decomposed = "cafe\u0301"
        assert normalize_query(decomposed) == "caf\u00e9"


class TestLexicalPath:
    async def test_known_word_uses_lexicon_without_provider(self) -> None:
        provider = FakeLLMProvider()
        coordinator = _coordinator(provider=provider)
        result = await coordinator.lookup("resilient", source_language=EN, target_language=ZH)

        assert result.status is LookupStatus.FOUND
        assert result.headword == "resilient"
        assert result.senses[0].meaning_zh == ("有韧性的", "能复原的")
        assert result.ipa == "/rɪˈzɪliənt/"
        assert all(origin.kind is EvidenceKind.LEXICON for origin in result.origins)
        # Verified lexical hits must not trigger inference (plan §8).
        assert provider.calls == []

    async def test_case_insensitive_english_match(self) -> None:
        coordinator = _coordinator()
        result = await coordinator.lookup("Apple", source_language=EN, target_language=ZH)
        assert result.status is LookupStatus.FOUND

    async def test_chinese_lookup(self) -> None:
        coordinator = _coordinator()
        result = await coordinator.lookup("你好", source_language=ZH, target_language=EN)
        assert result.status is LookupStatus.FOUND
        assert result.pinyin == "nǐ hǎo"


class TestModelPath:
    async def test_unknown_word_uses_model_and_is_labelled_ai(self) -> None:
        draft = ModelLookupDraft(
            headword="enshittification",
            senses=(ModelSenseDraft(meaning_zh=("腐化过程",)),),
            examples=(ModelExampleDraft(english="x", chinese="y"),),
        )
        provider = FakeLLMProvider(drafts=(draft,))
        coordinator = _coordinator(provider=provider)

        result = await coordinator.lookup(
            "enshittification", source_language=EN, target_language=ZH
        )

        assert len(provider.calls) == 1
        assert "enshittification" in provider.calls[0].user_prompt
        # AI-only content is PARTIAL with an explicit caveat, never FOUND.
        assert result.status is LookupStatus.PARTIAL
        assert result.caveat is not None
        assert result.origins[0].kind is EvidenceKind.AI_GENERATED
        assert result.examples[0].generated is True

    async def test_model_empty_draft_is_honest_not_found(self) -> None:
        provider = FakeLLMProvider(drafts=(ModelLookupDraft(),))
        coordinator = _coordinator(provider=provider)
        result = await coordinator.lookup("zzzqqx", source_language=EN, target_language=ZH)
        assert result.status is LookupStatus.NOT_FOUND
        assert not result.senses
        assert not result.examples

    async def test_provider_failure_degrades_to_not_found(self) -> None:
        coordinator = _coordinator(provider=UnavailableProvider())
        result = await coordinator.lookup("zzzqqx", source_language=EN, target_language=ZH)
        assert result.status is LookupStatus.NOT_FOUND
        assert result.caveat is not None

    async def test_no_provider_means_dictionary_only(self) -> None:
        coordinator = _coordinator(provider=None)
        result = await coordinator.lookup("zzzqqx", source_language=EN, target_language=ZH)
        assert result.status is LookupStatus.NOT_FOUND


class TestInputHandling:
    async def test_empty_query_raises(self) -> None:
        coordinator = _coordinator()
        with pytest.raises(InvalidQueryError):
            await coordinator.lookup("   ", source_language=EN, target_language=ZH)

    async def test_unsupported_direction_rejected_by_prompt_engine(self) -> None:
        # ZH_HANT output is deferred (plan §1); the engine must refuse it.
        draft = ModelLookupDraft(headword="x")
        provider = FakeLLMProvider(drafts=(draft,))
        coordinator = _coordinator(provider=provider)
        with pytest.raises(ValueError, match="unsupported lookup direction"):
            await coordinator.lookup("你好", source_language=EN, target_language=Language.ZH_HANT)


class TestInflectionFallback:
    async def test_inflected_form_resolves_to_lemma_entry(self) -> None:
        lexicon = InMemoryLexiconRepository(entries=DEMO_ENTRIES, lemma_map={"ran": "run"})
        coordinator = LookupCoordinator(lexicon=lexicon)

        result = await coordinator.lookup("ran", source_language=EN, target_language=ZH)

        assert result.status is LookupStatus.FOUND
        # Headword shows the resolved lemma; query keeps the user's input.
        assert result.headword == "run"
        assert result.query == "ran"
        assert result.senses[0].meaning_zh == ("跑", "奔跑")

    async def test_case_insensitive_lemma_lookup(self) -> None:
        lexicon = InMemoryLexiconRepository(entries=DEMO_ENTRIES, lemma_map={"ran": "run"})
        coordinator = LookupCoordinator(lexicon=lexicon)
        result = await coordinator.lookup("RAN", source_language=EN, target_language=ZH)
        assert result.headword == "run"

    async def test_unmapped_form_falls_through_to_not_found(self) -> None:
        lexicon = InMemoryLexiconRepository(entries=DEMO_ENTRIES)  # no lemma map
        coordinator = LookupCoordinator(lexicon=lexicon)
        result = await coordinator.lookup("ran", source_language=EN, target_language=ZH)
        assert result.status is LookupStatus.NOT_FOUND

    async def test_lemma_without_entry_is_honest_not_found(self) -> None:
        # Inflection points at a lemma the lexicon does not carry.
        lexicon = InMemoryLexiconRepository(entries=DEMO_ENTRIES, lemma_map={"ran": "runny"})
        coordinator = LookupCoordinator(lexicon=lexicon)
        result = await coordinator.lookup("ran", source_language=EN, target_language=ZH)
        assert result.status is LookupStatus.NOT_FOUND

    async def test_exact_match_wins_over_lemma_map(self) -> None:
        # "run" exists as a headword; the lemma map must not interfere.
        lexicon = InMemoryLexiconRepository(entries=DEMO_ENTRIES, lemma_map={"ran": "run"})
        coordinator = LookupCoordinator(lexicon=lexicon)
        result = await coordinator.lookup("run", source_language=EN, target_language=ZH)
        assert result.headword == "run"
        assert result.status is LookupStatus.FOUND


class TestCancellation:
    async def test_cancelled_lookup_propagates_cancellation(self) -> None:
        provider = FakeLLMProvider(delay_seconds=5.0)
        coordinator = _coordinator(provider=provider)
        task = asyncio.create_task(
            coordinator.lookup("zzzqqx", source_language=EN, target_language=ZH)
        )
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


class TestUsageExamples:
    """ADR-0005 background example enrichment: honest, cached, never invented."""

    def _cached_coordinator(
        self, tmp_path: Path, provider: FakeLLMProvider | None
    ) -> LookupCoordinator:
        from ai_dictionary.application.cache import CacheContext
        from ai_dictionary.infrastructure.storage.app_state import AppStateRepository

        repo = AppStateRepository(tmp_path / "app.sqlite")
        return LookupCoordinator(
            lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
            provider=provider,
            lookup_cache=repo,
            cache_context=CacheContext(
                model_fingerprint="fake",
                prompt_version="v1",
                schema_version=1,
                dataset_version="dev-test",
            ),
        )

    async def test_no_provider_returns_empty(self) -> None:
        coordinator = _coordinator(provider=None)
        assert await coordinator.generate_examples("resilient") == ()

    async def test_generates_then_serves_from_cache(self, tmp_path: Path) -> None:
        provider = FakeLLMProvider(
            examples=(
                ModelExamplesDraft(
                    examples=(
                        ModelExampleDraft(
                            english="She stayed resilient after the setback.",
                            chinese="她在挫折之后依然保持韧性。",
                        ),
                    )
                ),
            )
        )
        coordinator = self._cached_coordinator(tmp_path, provider)

        first = await coordinator.generate_examples("resilient")
        assert len(first) == 1
        assert first[0].generated is True
        assert "resilient" in first[0].english.lower()

        # Second call replays from cache: the provider is not touched again.
        second = await coordinator.generate_examples("resilient")
        assert [e.english for e in second] == [e.english for e in first]
        assert len(provider.calls) == 1

    async def test_provider_error_is_honest_and_uncached(self, tmp_path: Path) -> None:
        provider = FakeLLMProvider(error=ProviderError("boom"))
        coordinator = self._cached_coordinator(tmp_path, provider)

        assert await coordinator.generate_examples("resilient") == ()
        # Failure never caches: a retry actually calls the provider again.
        assert await coordinator.generate_examples("resilient") == ()
        assert len(provider.calls) == 2

    async def test_empty_draft_yields_nothing(self, tmp_path: Path) -> None:
        provider = FakeLLMProvider(examples=(ModelExamplesDraft(),))
        coordinator = self._cached_coordinator(tmp_path, provider)
        assert await coordinator.generate_examples("resilient") == ()
