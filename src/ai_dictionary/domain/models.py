"""Typed, immutable domain models (plan §6).

Rules encoded here:

- Every model is strict, forbids extra fields and is frozen.
- Untrusted network/model JSON enters through narrow DTOs only; the
  application assembles final results and assigns provenance itself.
- Model-generated URLs, license labels or sources are never accepted as
  verified metadata (see :class:`Origin`).
"""

from pydantic import BaseModel, ConfigDict, Field

from ai_dictionary.domain.enums import EvidenceKind, Language, LookupStatus


class DomainModel(BaseModel):
    """Base for all domain models: strict validation, no extras, immutable."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


# ---------------------------------------------------------------------------
# Lexical records (offline dictionary data; populated in milestone M1)
# ---------------------------------------------------------------------------


class LexicalEntry(DomainModel):
    """A single sense-bearing record from the bundled lexical database.

    ``source_id`` identifies the licensed dataset a record came from
    (e.g. ``cc-cedict``); it is assigned at import time, never by a model.
    Pronunciation fields stay ``None`` when no reliable record exists —
    absent IPA/pinyin is shown as unavailable rather than guessed (plan §7).
    """

    entry_id: str = Field(min_length=1, max_length=128)
    headword: str = Field(min_length=1, max_length=128)
    language: Language
    source_id: str = Field(min_length=1, max_length=64)
    part_of_speech: str | None = Field(default=None, max_length=40)
    # Generous-but-bounded limits for CURATED PINNED sources (measured against
    # the 2026-12-25 pinned data: definition_en max 12,343 chars, up to 16
    # senses per entry). Model-facing DTOs stay strict — see ModelSenseDraft.
    definition_en: str | None = Field(default=None, max_length=16_384)
    meaning_zh: tuple[str, ...] = Field(default=(), max_length=32)
    #: Single phonetic representation as published by the source (ECDICT
    #: phonetic / CC-CEDICT pinyin). Sources do not provide UK/US splits;
    #: never fabricate a dialect distinction (plan §7).
    ipa: str | None = Field(default=None, max_length=128)
    pinyin: str | None = Field(default=None, max_length=128)


# ---------------------------------------------------------------------------
# Lookup results shown to the user
# ---------------------------------------------------------------------------


class Origin(DomainModel):
    """Provenance of a sense or example.

    Assigned by the application after resolving trusted evidence IDs; the
    model never supplies these fields (plan §6).
    """

    kind: EvidenceKind
    source_id: str = Field(min_length=1, max_length=64)
    entry_id: str | None = Field(default=None, max_length=128)
    url: str | None = Field(default=None, max_length=2048)
    license_id: str | None = Field(default=None, max_length=64)


class Sense(DomainModel):
    """One meaning of a headword, with its provenance.

    Display-layer limits mirror LexicalEntry (curated source fidelity);
    AI-generated senses remain bounded by the strict ModelSenseDraft DTO.
    """

    part_of_speech: str | None = Field(default=None, max_length=40)
    definition_en: str | None = Field(default=None, max_length=16_384)
    meaning_zh: tuple[str, ...] = Field(default=(), max_length=32)
    usage_note: str | None = Field(default=None, max_length=300)
    evidence_ids: tuple[str, ...] = Field(default=(), max_length=16)


class Example(DomainModel):
    """A bilingual example sentence; ``generated`` marks AI-authored examples."""

    english: str = Field(min_length=1, max_length=300)
    chinese: str = Field(min_length=1, max_length=300)
    generated: bool


class LookupResult(DomainModel):
    """Final typed result of a lookup; the only object the UI renders."""

    query: str = Field(min_length=1, max_length=256)
    headword: str = Field(min_length=1, max_length=128)
    source_language: Language
    target_language: Language
    status: LookupStatus
    senses: tuple[Sense, ...] = Field(default=(), max_length=12)
    ipa: str | None = Field(default=None, max_length=64)
    pinyin: str | None = Field(default=None, max_length=128)
    examples: tuple[Example, ...] = Field(default=(), max_length=5)
    origins: tuple[Origin, ...] = Field(default=(), max_length=32)
    caveat: str | None = Field(default=None, max_length=500)


# ---------------------------------------------------------------------------
# Model-facing request and DTOs (the only shapes a model may produce)
# ---------------------------------------------------------------------------


class GenerationRequest(DomainModel):
    """A bounded generation request built by the application prompt engine."""

    system_prompt: str = Field(min_length=1, max_length=8192)
    user_prompt: str = Field(min_length=1, max_length=8192)
    max_output_tokens: int = Field(gt=0, le=4096)


class ModelSenseDraft(DomainModel):
    """The subset of a sense the model is allowed to produce.

    No provenance fields here: the application attaches origins after
    validation (plan §6).
    """

    part_of_speech: str | None = Field(default=None, max_length=40)
    definition_en: str | None = Field(default=None, max_length=500)
    meaning_zh: tuple[str, ...] = Field(default=(), max_length=8)
    usage_note: str | None = Field(default=None, max_length=300)


class ModelExampleDraft(DomainModel):
    """An original illustrative example proposed by the model."""

    english: str = Field(min_length=1, max_length=300)
    chinese: str = Field(min_length=1, max_length=300)


class ModelLookupDraft(DomainModel):
    """Validated structured output expected from a word-lookup generation.

    An empty ``senses`` tuple is the model's honest "I don't know"; it maps
    to NOT_FOUND downstream and must never be padded with invented senses.
    """

    headword: str | None = Field(default=None, max_length=128)
    senses: tuple[ModelSenseDraft, ...] = Field(default=(), max_length=8)
    examples: tuple[ModelExampleDraft, ...] = Field(default=(), max_length=5)


# ---------------------------------------------------------------------------
# Controlled retrieval contracts (implemented in milestone M2; typed here so
# the boundary is fixed early — plan §8)
# ---------------------------------------------------------------------------


class FetchDictionaryEvidenceRequest(DomainModel):
    """A bounded evidence request; only the term itself leaves the machine."""

    term: str = Field(min_length=1, max_length=128)
    language: Language


class EvidenceRecord(DomainModel):
    """Normalised, untrusted-but-attributed evidence from a registered source.

    ``source_url`` and ``license_id`` are produced by the fetcher from its
    fixed registry entry — never taken from model output or scraped markup.
    """

    evidence_id: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=64)
    entry_title: str = Field(min_length=1, max_length=256)
    source_url: str = Field(min_length=1, max_length=2048)
    retrieved_at_utc: str = Field(min_length=1, max_length=40)
    license_id: str = Field(min_length=1, max_length=64)
    definition_excerpt: str = Field(min_length=1, max_length=2000)
