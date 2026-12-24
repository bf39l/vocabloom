"""Lookup coordinator: a small deterministic state machine (plan §8).

The model may propose candidate meanings, but application code decides what is
allowed and how results are assembled. Online retrieval is milestone M2; this
M0 skeleton covers lexical-first lookup with optional local AI enrichment and
honest failure modes throughout.
"""

from __future__ import annotations

import unicodedata

from ai_dictionary.application.prompts import PromptEngine
from ai_dictionary.domain.consistency import check_lookup_result_consistency
from ai_dictionary.domain.enums import EvidenceKind, Language, LookupStatus
from ai_dictionary.domain.errors import (
    InvalidModelOutputError,
    InvalidQueryError,
    ProviderError,
)
from ai_dictionary.domain.models import (
    Example,
    LexicalEntry,
    LookupResult,
    ModelLookupDraft,
    Origin,
    Sense,
)
from ai_dictionary.domain.protocols import LexiconRepository, LLMProvider

#: Provenance label for AI-generated content. M3 replaces this with the real
#: model-manifest profile ID; it is an internal label, never a source claim.
LOCAL_MODEL_SOURCE_ID = "local-model"


def normalize_query(raw: str) -> str:
    """Trim whitespace and apply Unicode NFC (plan §7).

    NFKC is deliberately not applied here: selective normalization must be
    decided per lexical index in M1, not globally on user input.
    """
    return unicodedata.normalize("NFC", raw).strip()


class LookupCoordinator:
    """Coordinates lexical lookup and optional local-model enrichment."""

    def __init__(
        self,
        *,
        lexicon: LexiconRepository,
        provider: LLMProvider | None = None,
        prompts: PromptEngine | None = None,
    ) -> None:
        self._lexicon = lexicon
        self._provider = provider
        self._prompts = prompts if prompts is not None else PromptEngine()

    async def lookup(
        self,
        query: str,
        *,
        source_language: Language,
        target_language: Language,
    ) -> LookupResult:
        """Run one lookup and return a consistency-checked typed result."""
        normalized = normalize_query(query)
        if not normalized:
            raise InvalidQueryError("query is empty after normalization")

        entries = await self._lexicon.lookup_exact(normalized, source_language)
        if not entries and source_language is Language.EN:
            # Inflected-form fallback (plan §7 lemma/inflection mapping):
            # resolving "ran" → "run" is standard dictionary behaviour, not a
            # silent substitution of a different word. The result headword
            # shows the lemma; ``query`` keeps the user's input.
            lemma = await self._lexicon.lookup_lemma_for(normalized, source_language)
            if lemma is not None:
                entries = await self._lexicon.lookup_exact(lemma, source_language)
        if entries:
            result = self._from_lexical(
                query=normalized,
                headword=entries[0].headword,
                entries=entries,
                source_language=source_language,
                target_language=target_language,
            )
        elif self._provider is not None:
            result = await self._from_model(
                term=normalized,
                source_language=source_language,
                target_language=target_language,
            )
        else:
            result = self._not_found(
                query=normalized,
                headword=normalized,
                source_language=source_language,
                target_language=target_language,
                caveat="No local dictionary entry is available for this term.",
            )

        check_lookup_result_consistency(result)
        return result

    # -- assembly helpers ---------------------------------------------------

    def _from_lexical(
        self,
        *,
        query: str,
        headword: str,
        entries: tuple[LexicalEntry, ...],
        source_language: Language,
        target_language: Language,
    ) -> LookupResult:
        senses = tuple(
            Sense(
                part_of_speech=entry.part_of_speech,
                definition_en=entry.definition_en,
                meaning_zh=entry.meaning_zh,
                evidence_ids=(entry.entry_id,),
            )
            for entry in entries
        )
        origins = tuple(
            Origin(kind=EvidenceKind.LEXICON, source_id=entry.source_id, entry_id=entry.entry_id)
            for entry in entries
        )
        first = entries[0]
        has_core = any(sense.definition_en or sense.meaning_zh for sense in senses)
        return LookupResult(
            query=query,
            headword=headword,
            source_language=source_language,
            target_language=target_language,
            status=LookupStatus.FOUND if has_core else LookupStatus.PARTIAL,
            senses=senses,
            ipa=first.ipa,
            pinyin=first.pinyin,
            origins=origins,
        )

    async def _from_model(
        self,
        *,
        term: str,
        source_language: Language,
        target_language: Language,
    ) -> LookupResult:
        """Ask the local model for a draft; never trust it blindly (plan §6)."""
        assert self._provider is not None  # narrowed by caller
        request = self._prompts.render_lookup(
            term=term, source_language=source_language, target_language=target_language
        )
        try:
            draft = await self._provider.generate(request, ModelLookupDraft)
        except InvalidModelOutputError, ProviderError:
            # Honest outcome: no verified local entry and the model could not
            # produce a valid answer. Never invent a meaning to fill the gap.
            return self._not_found(
                query=term,
                headword=term,
                source_language=source_language,
                target_language=target_language,
                caveat="The local AI assistant was unavailable or returned an invalid response.",
            )

        if not draft.senses:
            return self._not_found(
                query=term,
                headword=draft.headword or term,
                source_language=source_language,
                target_language=target_language,
                caveat="No verified meaning found; the local model could not confirm this term.",
            )

        senses = tuple(
            Sense(
                part_of_speech=sense.part_of_speech,
                definition_en=sense.definition_en,
                meaning_zh=sense.meaning_zh,
                usage_note=sense.usage_note,
            )
            for sense in draft.senses
        )
        examples = tuple(
            Example(english=example.english, chinese=example.chinese, generated=True)
            for example in draft.examples
        )
        origin = Origin(kind=EvidenceKind.AI_GENERATED, source_id=LOCAL_MODEL_SOURCE_ID)
        return LookupResult(
            query=term,
            headword=draft.headword or term,
            source_language=source_language,
            target_language=target_language,
            status=LookupStatus.PARTIAL,  # AI-only content is never "verified found"
            senses=senses,
            examples=examples,
            origins=(origin,),
            caveat="AI-generated explanation without verified dictionary evidence.",
        )

    def _not_found(
        self,
        *,
        query: str,
        headword: str,
        source_language: Language,
        target_language: Language,
        caveat: str,
    ) -> LookupResult:
        return LookupResult(
            query=query,
            headword=headword,
            source_language=source_language,
            target_language=target_language,
            status=LookupStatus.NOT_FOUND,
            caveat=caveat,
        )
