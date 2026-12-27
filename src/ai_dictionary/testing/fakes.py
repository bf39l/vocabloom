"""In-memory doubles for the M0 skeleton: lexicon repository and LLM provider.

Used by unit tests, the ``--demo`` entry point and CI smoke runs until real
adapters land in M1/M3. Sample entries are invented demo fixtures with
``source_id="demo-fixture"`` — they carry no licensing claims and must not be
mistaken for bundled dictionary data (plan §7).
"""

from __future__ import annotations

import asyncio
from typing import TypeVar, cast

from pydantic import BaseModel, ValidationError

from ai_dictionary.domain.enums import Language
from ai_dictionary.domain.errors import (
    InferenceUnavailableError,
    InvalidModelOutputError,
)
from ai_dictionary.domain.models import (
    GenerationRequest,
    LexicalEntry,
    ModelExamplesDraft,
    ModelLookupDraft,
    TranslationDraft,
)

T = TypeVar("T", bound=BaseModel)

#: Clearly-labelled demo fixtures for the --demo mode and tests only.
DEMO_ENTRIES: tuple[LexicalEntry, ...] = (
    LexicalEntry(
        entry_id="demo-en-1",
        headword="resilient",
        language=Language.EN,
        source_id="demo-fixture",
        part_of_speech="adjective",
        definition_en="able to recover quickly from difficulties",
        meaning_zh=("有韧性的", "能复原的"),
        ipa="/rɪˈzɪliənt/",
    ),
    LexicalEntry(
        entry_id="demo-en-2",
        headword="apple",
        language=Language.EN,
        source_id="demo-fixture",
        part_of_speech="noun",
        definition_en="the round fruit of an apple tree",
        meaning_zh=("苹果",),
        ipa="/ˈæp.əl/",
    ),
    LexicalEntry(
        entry_id="demo-zh-1",
        headword="你好",
        language=Language.ZH_HANS,
        source_id="demo-fixture",
        part_of_speech="interjection",
        definition_en="hello; hi",
        meaning_zh=("你好",),
        pinyin="nǐ hǎo",
    ),
    LexicalEntry(
        entry_id="demo-en-3",
        headword="run",
        language=Language.EN,
        source_id="demo-fixture",
        part_of_speech="verb",
        definition_en="to move quickly on foot",
        meaning_zh=("跑", "奔跑"),
        ipa="/rʌn/",
    ),
)


class InMemoryLexiconRepository:
    """Dictionary-backed :class:`~ai_dictionary.domain.protocols.LexiconRepository`."""

    def __init__(
        self,
        entries: tuple[LexicalEntry, ...] = (),
        *,
        lemma_map: dict[str, str] | None = None,
    ) -> None:
        self._entries = entries
        #: Inflected form (casefolded) → lemma headword; mirrors the SQLite
        #: repository's folded-form matching.
        self._lemma_map = {key.casefold(): value for key, value in (lemma_map or {}).items()}
        #: Recorded (term, language) calls, for test assertions.
        self.calls: list[tuple[str, Language]] = []

    async def lookup_exact(self, term: str, language: Language) -> tuple[LexicalEntry, ...]:
        self.calls.append((term, language))
        folded = term.casefold()
        return tuple(
            entry
            for entry in self._entries
            if entry.language is language and entry.headword.casefold() == folded
        )

    async def lookup_lemma_for(self, form: str, language: Language) -> str | None:
        if language is not Language.EN:
            return None  # inflection mapping is English-only in current data
        return self._lemma_map.get(form.casefold())


class FakeLLMProvider:
    """Canned structured-output provider supporting latency and cancellation.

    Returns queued :class:`ModelLookupDraft` responses in order (repeating the
    last one), optionally after a simulated delay so tests can exercise
    cancellation of superseded requests. If ``error`` is set, every call raises
    it instead — used to verify honest failure modes.
    """

    def __init__(
        self,
        *,
        drafts: tuple[ModelLookupDraft, ...] = (ModelLookupDraft(),),
        delay_seconds: float = 0.0,
        examples: tuple[ModelExamplesDraft, ...] = (),
        error: Exception | None = None,
    ) -> None:
        if not drafts:
            raise ValueError("FakeLLMProvider requires at least one draft")
        self._examples = examples or (ModelExamplesDraft(),)
        self._drafts = drafts
        self._delay_seconds = delay_seconds
        self._error = error
        #: Recorded generation requests, for test assertions.
        self.calls: list[GenerationRequest] = []

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        self.calls.append(request)
        if self._delay_seconds > 0:
            await asyncio.sleep(self._delay_seconds)
        if self._error is not None:
            raise self._error
        if response_model is ModelExamplesDraft:
            draft = self._examples[min(len(self.calls) - 1, len(self._examples) - 1)]
            return cast(T, draft)
        if response_model is not ModelLookupDraft:
            # The fake only understands lookup/examples drafts; anything else
            # is a test bug.
            raise TypeError(f"FakeLLMProvider cannot produce {response_model.__name__}")
        draft = self._drafts[min(len(self.calls) - 1, len(self._drafts) - 1)]
        return cast(T, draft)

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        # The fake has no reasoning channel; callers degrade honestly.
        return await self.generate(request, response_model), None

    async def close(self) -> None:
        """No resources to release; kept for protocol symmetry."""


class UnavailableProvider(FakeLLMProvider):
    """Provider that always reports the inference runtime as unavailable."""

    def __init__(self) -> None:
        super().__init__(error=InferenceUnavailableError("llama-server is not running"))


class FakeTranslationProvider:
    """Canned structured-output provider for translation tasks.

    Returns queued draft responses in order (repeating the last one),
    validating each against the requested response model exactly like the real
    provider — a wrong-shaped draft raises InvalidModelOutputError. Optional
    delay exercises cancellation; ``error`` makes every call raise it.
    """

    def __init__(
        self,
        *,
        drafts: tuple[BaseModel, ...] = (TranslationDraft(translation="你好"),),
        delay_seconds: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        if not drafts:
            raise ValueError("FakeTranslationProvider requires at least one draft")
        self._drafts = drafts
        self._delay_seconds = delay_seconds
        self._error = error
        #: Recorded requests, for test assertions.
        self.calls: list[GenerationRequest] = []

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        self.calls.append(request)
        if self._delay_seconds > 0:
            await asyncio.sleep(self._delay_seconds)
        if self._error is not None:
            raise self._error
        draft = self._drafts[min(len(self.calls) - 1, len(self._drafts) - 1)]
        try:
            return response_model.model_validate(draft.model_dump())
        except ValidationError as exc:
            raise InvalidModelOutputError("invalid draft shape") from exc

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        # The fake has no reasoning channel; callers degrade honestly.
        return await self.generate(request, response_model), None

    async def close(self) -> None:
        """No resources to release; kept for protocol symmetry."""
