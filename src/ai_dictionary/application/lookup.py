"""Lookup coordinator: a small deterministic state machine (plan §8).

The model may propose candidate meanings, but application code decides what is
allowed and how results are assembled. Online retrieval is milestone M2; this
M0 skeleton covers lexical-first lookup with optional local AI enrichment and
honest failure modes throughout.
"""

from __future__ import annotations

import asyncio
import json
import unicodedata
from typing import Literal

from ai_dictionary.application.cache import CacheContext, compute_cache_key
from ai_dictionary.application.prompts import PromptEngine
from ai_dictionary.application.retrieval import (
    RetrievalPolicy,
    compute_evidence_cache_key,
)
from ai_dictionary.domain.consistency import check_lookup_result_consistency
from ai_dictionary.domain.enums import CacheKind, EvidenceKind, Language, LookupStatus
from ai_dictionary.domain.errors import (
    InvalidModelOutputError,
    InvalidQueryError,
    ProviderError,
    RetrievalUnavailableError,
)
from ai_dictionary.domain.models import (
    EvidenceRecord,
    Example,
    FetchDictionaryEvidenceRequest,
    HistoryRecord,
    LexicalEntry,
    LookupResult,
    ModelExamplesDraft,
    ModelLookupDraft,
    Origin,
    Sense,
)
from ai_dictionary.domain.protocols import (
    EvidenceCacheStore,
    EvidenceFetcher,
    HistoryStore,
    LexiconRepository,
    LLMProvider,
    LookupCache,
)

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
        history: HistoryStore | None = None,
        lookup_cache: LookupCache | None = None,
        cache_context: CacheContext | None = None,
        fetcher: EvidenceFetcher | None = None,
        evidence_cache: EvidenceCacheStore | None = None,
        retrieval_policy: RetrievalPolicy | None = None,
    ) -> None:
        self._lexicon = lexicon
        self._provider = provider
        self._prompts = prompts if prompts is not None else PromptEngine()
        self._history = history
        self._lookup_cache = lookup_cache
        self._cache_context = cache_context
        # §8 retrieval: disabled unless a policy explicitly opts in; the fetcher
        # only ever runs for lexicon misses (trigger rules) under the budget.
        self._fetcher = fetcher
        self._evidence_cache = evidence_cache
        self._retrieval_policy = retrieval_policy

    async def generate_examples(self, headword: str) -> tuple[Example, ...]:
        """Background usage-example enrichment (ADR-0005).

        Honest empty tuple on every failure mode: no backend, cache unavailable,
        provider error or invalid model output. Never cached failures; never
        invented examples presented as lexical content.
        """
        if self._provider is None:
            return ()
        normalized = headword.strip()
        if not normalized:
            return ()

        cache_key: str | None = None
        if self._lookup_cache is not None and self._cache_context is not None:
            cache_key = compute_cache_key(
                task="lookup_examples",
                query_norm=normalized.casefold(),
                target_language=Language.ZH_HANS,
                context=self._cache_context,
            )
            cached_json = await self._lookup_cache.get_cached_lookup(cache_key)
            if cached_json is not None:
                draft = ModelExamplesDraft.model_validate_json(cached_json)
                return tuple(
                    Example(english=e.english, chinese=e.chinese, generated=True)
                    for e in draft.examples
                )

        request = self._prompts.render_examples(term=normalized, target_language=Language.ZH_HANS)
        try:
            draft = await self._provider.generate(request, ModelExamplesDraft)
        except InvalidModelOutputError, ProviderError:
            return ()
        if not draft.examples:
            return ()

        examples = tuple(
            Example(english=e.english, chinese=e.chinese, generated=True) for e in draft.examples
        )
        if cache_key is not None and self._lookup_cache is not None:
            await self._lookup_cache.cache_lookup(
                cache_key, draft.model_dump_json(), CacheKind.EXAMPLES
            )
        return examples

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

        # §8 trigger: no dictionary match → bounded online retrieval when the
        # user opted in. Common verified words never reach this path.
        retrieval_note: str | None = None
        evidence: tuple[EvidenceRecord, ...] = ()
        if not entries and self._retrieval_policy is not None and self._retrieval_policy.enabled:
            try:
                evidence = await asyncio.wait_for(
                    self._gather_evidence(normalized, source_language),
                    timeout=self._retrieval_policy.wall_clock_budget_seconds,
                )
            except TimeoutError:
                retrieval_note = "online evidence lookup timed out"
            except RetrievalUnavailableError as exc:
                retrieval_note = f"online evidence unavailable ({exc})"

        if entries:
            result = self._from_lexical(
                query=normalized,
                headword=entries[0].headword,
                entries=entries,
                source_language=source_language,
                target_language=target_language,
            )
        elif evidence and self._provider is not None:
            result = await self._from_grounded_model(
                term=normalized,
                source_language=source_language,
                target_language=target_language,
                evidence=evidence,
            )
        elif self._provider is not None:
            result = await self._from_model(
                term=normalized,
                source_language=source_language,
                target_language=target_language,
            )
            if retrieval_note is not None and result.caveat is not None:
                result = result.model_copy(update={"caveat": f"{result.caveat} {retrieval_note}"})
        else:
            caveat = "No local dictionary entry is available for this term."
            if retrieval_note is not None:
                caveat = f"{caveat} {retrieval_note}"
            result = self._not_found(
                query=normalized,
                headword=normalized,
                source_language=source_language,
                target_language=target_language,
                caveat=caveat,
            )

        check_lookup_result_consistency(result)
        if (
            self._history is not None
            and result.status in (LookupStatus.FOUND, LookupStatus.PARTIAL)
            and not result.cached
        ):
            # §12: only completed successful results reach history; NOT_FOUND,
            # cancelled and failed lookups never do. Cache replays are skipped —
            # the original success was already recorded.
            await self._history.record_history(
                HistoryRecord(
                    query=result.query,
                    title=result.headword,
                    source_language=result.source_language,
                    target_language=result.target_language,
                    kind="lookup",
                    status=result.status,
                    result_json=result.model_dump_json(),
                )
            )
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
        cache_key: str | None = None
        if self._lookup_cache is not None and self._cache_context is not None:
            # §12 key: query + direction + task + model/prompt/schema/dataset.
            cache_key = compute_cache_key(
                task="lookup",
                query_norm=term,
                source_language=source_language,
                target_language=target_language,
                context=self._cache_context,
            )
            cached_json = await self._lookup_cache.get_cached_lookup(cache_key)
            if cached_json is not None:
                result = LookupResult.model_validate_json(cached_json)
                return result.model_copy(update={"cached": True})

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
        result = LookupResult(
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
        if cache_key is not None and self._lookup_cache is not None:
            # §12: only validated successful results are cached — the failure
            # paths above returned early without storing anything.
            await self._lookup_cache.cache_lookup(
                cache_key, result.model_dump_json(), CacheKind.AI_ONLY
            )
        return result

    async def _gather_evidence(self, term: str, language: Language) -> tuple[EvidenceRecord, ...]:
        """Cache-first bounded evidence retrieval (§8/§12).

        Only completed successful fetches are cached; failures raise (nothing
        stored) and cancellation propagates through the worker bridge.
        """
        assert self._fetcher is not None
        assert self._retrieval_policy is not None
        cache_key = compute_evidence_cache_key(self._fetcher.source_id, language, term)

        if self._evidence_cache is not None:
            cached = await self._evidence_cache.get_cached_evidence(cache_key)
            if cached is not None:
                if cached.status == "found" and cached.evidence_json is not None:
                    # model_validate (not _json): the outer array was already
                    # parsed, so each item is a dict.
                    return tuple(
                        EvidenceRecord.model_validate(item)
                        for item in json.loads(cached.evidence_json)
                    )
                # Cached negative (short TTL) — skip the fetch (§12: negatives
                # suppress briefly, never permanently).
                return ()

        records = await self._fetcher.fetch(
            FetchDictionaryEvidenceRequest(term=term, language=language)
        )

        if self._evidence_cache is not None:
            status: Literal["found", "missing"] = "found" if records else "missing"
            ttl = (
                self._retrieval_policy.positive_ttl_seconds
                if records
                else self._retrieval_policy.negative_ttl_seconds
            )
            await self._evidence_cache.put_cached_evidence(
                cache_key,
                source_id=self._fetcher.source_id,
                term=term,
                language=language,
                status=status,
                evidence_json=(
                    json.dumps([record.model_dump() for record in records]) if records else None
                ),
                ttl_seconds=ttl,
            )
        return records

    async def _from_grounded_model(
        self,
        *,
        term: str,
        source_language: Language,
        target_language: Language,
        evidence: tuple[EvidenceRecord, ...],
    ) -> LookupResult:
        """§8 grounded local synthesis: the model explains using ONLY retrieved
        evidence. Provenance (WEB + AI) is assigned here — never model-reported.
        """
        assert self._provider is not None  # narrowed by caller

        cache_key: str | None = None
        if self._lookup_cache is not None and self._cache_context is not None:
            # Distinct §12 task key: grounded synthesis must never replay a
            # plain AI-only result for the same term/direction.
            cache_key = compute_cache_key(
                task="lookup_grounded",
                query_norm=term,
                source_language=source_language,
                target_language=target_language,
                context=self._cache_context,
            )
            cached_json = await self._lookup_cache.get_cached_lookup(cache_key)
            if cached_json is not None:
                result = LookupResult.model_validate_json(cached_json)
                return result.model_copy(update={"cached": True})

        request = self._prompts.render_grounded_lookup(
            term=term,
            source_language=source_language,
            target_language=target_language,
            evidence=evidence,
        )
        try:
            draft = await self._provider.generate(request, ModelLookupDraft)
        except InvalidModelOutputError, ProviderError:
            # Evidence exists but synthesis failed → honest provisional outcome;
            # never present ungrounded text as web-verified.
            return self._not_found(
                query=term,
                headword=term,
                source_language=source_language,
                target_language=target_language,
                caveat=(
                    "Web evidence was retrieved, but the local model could not "
                    "produce a valid explanation."
                ),
            )

        if not draft.senses:
            return self._not_found(
                query=term,
                headword=draft.headword or term,
                source_language=source_language,
                target_language=target_language,
                caveat="Retrieved web evidence did not yield a verifiable meaning.",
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
        web_origins = tuple(
            Origin(
                kind=EvidenceKind.WEB,
                source_id=record.source_id,
                entry_id=record.evidence_id,
            )
            for record in evidence
        )
        origins = (
            *web_origins,
            Origin(kind=EvidenceKind.AI_GENERATED, source_id=LOCAL_MODEL_SOURCE_ID),
        )
        result = LookupResult(
            query=term,
            headword=draft.headword or term,
            source_language=source_language,
            target_language=target_language,
            # AI explanation over web evidence — never "verified found".
            status=LookupStatus.PARTIAL,
            senses=senses,
            examples=examples,
            origins=origins,
            caveat=(
                "AI explanation synthesized from retrieved web evidence. "
                + self._attribution_caveat(evidence)
            ),
        )
        if cache_key is not None and self._lookup_cache is not None:
            await self._lookup_cache.cache_lookup(
                cache_key, result.model_dump_json(), CacheKind.GROUNDED
            )
        return result

    @staticmethod
    def _attribution_caveat(evidence: tuple[EvidenceRecord, ...]) -> str:
        """§8 attribution: title, canonical link, retrieval date, license.

        Bounded to leave headroom inside the 500-char caveat limit; at most two
        sources are cited per result (V1 has one registered source).
        """
        parts = [
            f"{record.entry_title} ({record.source_url}, "
            f"retrieved {record.retrieved_at_utc[:10]}, {record.license_id})"
            for record in evidence[:2]
        ]
        return ("Source: " + "; ".join(parts))[:480]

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
