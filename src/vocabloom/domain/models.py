"""Typed, immutable domain models (plan §6).

Rules encoded here:

- Every model is strict, forbids extra fields and is frozen.
- Untrusted network/model JSON enters through narrow DTOs only; the
  application assembles final results and assigns provenance itself.
- Model-generated URLs, license labels or sources are never accepted as
  verified metadata (see :class:`Origin`).
"""

from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from vocabloom.domain.enums import EvidenceKind, Language, LookupStatus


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
    # Mirrors the curated-layer limit (measured source max 62; LexicalEntry
    # allows 128) so real records never fail display validation.
    ipa: str | None = Field(default=None, max_length=128)
    pinyin: str | None = Field(default=None, max_length=128)
    examples: tuple[Example, ...] = Field(default=(), max_length=5)
    origins: tuple[Origin, ...] = Field(default=(), max_length=32)
    caveat: str | None = Field(default=None, max_length=500)
    #: True when served from the offline cache (§12 distinction).
    cached: bool = False


class RewriteHistoryItem(DomainModel):
    """Read model for one persistent rewrite-history row (plan §11 amendment
    2026-12-27). Lives in the domain layer so UI/worker signals can carry it
    without importing infrastructure types.
    """

    id: int
    original_text: str = Field(min_length=1, max_length=4096)
    tone: str = Field(max_length=32)
    rewritten: str = Field(min_length=1, max_length=4096)
    note: str | None = Field(default=None, max_length=500)
    cached: bool = False
    created_at_utc: str


class ModelRewriteDraft(DomainModel):
    """What the model may produce for a rewrite task (§6 bounded DTO).

    No provenance fields: the application attaches origins after validation.
    """

    rewritten: str = Field(min_length=1, max_length=4096)
    #: Brief note on what changed; never a second version.
    note: str | None = Field(default=None, max_length=500)


class RewriteResult(DomainModel):
    """Final typed result of a rewrite; the only object the UI renders."""

    original_text: str = Field(min_length=1, max_length=4096)
    tone: str = Field(max_length=32)
    #: Reuses LookupStatus semantics: FOUND / NOT_FOUND (all-or-nothing).
    status: LookupStatus
    rewritten: str | None = Field(default=None, max_length=4096)
    note: str | None = Field(default=None, max_length=500)
    #: Model deliberation text when the backend exposes a separate reasoning
    #: channel (plan §11 amendment 2026-12-27). Display-only; not persisted to
    #: history in V1. Bounded defensively — server output can be long.
    reasoning: str | None = Field(default=None, max_length=16_384)
    caveat: str | None = Field(default=None, max_length=500)
    #: Provenance for display (§12): rewrites are always AI_GENERATED —
    #: never presented as verified lexical data.
    evidence_kind: EvidenceKind = EvidenceKind.AI_GENERATED
    cached: bool = False


class TranslationResult(DomainModel):
    """Final typed result of a translation; the only object the UI renders."""

    source_text: str = Field(min_length=1, max_length=4096)
    source_language: Language
    target_language: Language
    #: Reuses LookupStatus semantics: FOUND / NOT_FOUND (PARTIAL unused —
    #: M1 translations are all-or-nothing).
    status: LookupStatus
    translation: str | None = Field(default=None, max_length=4096)
    note: str | None = Field(default=None, max_length=500)
    caveat: str | None = Field(default=None, max_length=500)
    #: Provenance for display (§12): M1 translations are always AI_GENERATED
    #: — never presented as verified lexical data.
    evidence_kind: EvidenceKind = EvidenceKind.AI_GENERATED
    cached: bool = False


class HistoryRecord(DomainModel):
    """One COMPLETED lookup/translation entry destined for history storage.

    §12 forbids storing cancelled, invalid, failed or incomplete responses —
    callers construct this only after a validated successful result.
    """

    query: str = Field(min_length=1, max_length=4096)
    #: Headword for lookups; source text (truncated) for translations.
    title: str = Field(min_length=1, max_length=256)
    source_language: Language
    target_language: Language
    kind: Literal["lookup", "translation"]
    status: LookupStatus
    #: Serialized typed result (LookupResult / TranslationResult) for reopen.
    result_json: str = Field(min_length=1, max_length=1_048_576)


class HistoryItem(DomainModel):
    """Read model for one history row (list display + reopen).

    Lives in the domain layer so UI/worker signals can carry it without the
    presentation tier importing infrastructure types.
    """

    id: int
    query: str = Field(min_length=1, max_length=4096)
    title: str = Field(min_length=1, max_length=256)
    source_language: str
    target_language: str
    kind: Literal["lookup", "translation"]
    status: str
    result_json: str = Field(min_length=1, max_length=1_048_576)
    created_at_utc: str


class FavouriteItem(DomainModel):
    """Read model for one favourite row (ADR-0003).

    ``label_id`` NULL places the item in the unlabelled root bucket; otherwise
    it sits under that label node of the user's tree.
    """

    id: int
    headword: str = Field(min_length=1, max_length=256)
    language: str
    source_entry_id: str | None = None
    note: str | None = None
    label_id: int | None = None
    #: Serialized LookupResult cloned at favourite time (user decision
    #: 2026-12-27); None for rows predating migration 006.
    result_json: str | None = None
    created_at_utc: str


class FavouriteLabel(DomainModel):
    """Read model for one user-created favourite label (ADR-0003).

    Tree paths (``Games/Fire Emblem/…``) are computed from the parent chain at
    read time — never stored — so renames and re-parents cannot drift.
    """

    id: int
    name: str = Field(min_length=1, max_length=64)
    parent_id: int | None = None


class FavouritesState(DomainModel):
    """Atomic snapshot of the favourites tree + items (ADR-0003).

    Emitted as one payload so the UI can never render labels and items from
    different moments.
    """

    labels: tuple[FavouriteLabel, ...] = ()
    items: tuple[FavouriteItem, ...] = ()


class CachedEvidence(DomainModel):
    """One web-evidence cache row read model (plan §8/§12 TTL + provenance).

    ``status='missing'`` rows are negative-cache entries with a short TTL —
    they never permanently suppress new words (§12).
    """

    status: Literal["found", "missing"]
    evidence_json: str | None = None


# ---------------------------------------------------------------------------
# Model-facing request and DTOs (the only shapes a model may produce)
# ---------------------------------------------------------------------------


class TranslationDraft(DomainModel):
    """What the model may produce for a translation task (§6 bounded DTO)."""

    translation: str = Field(min_length=1, max_length=4096)
    #: Brief usage/literal note; never a second translation.
    note: str | None = Field(default=None, max_length=500)
    #: Source text the model actually translated when it fixed an obvious typo
    #: (user decision 2026-12-27); null when nothing was corrected. The app
    #: surfaces this as a disclosure note — never silently (plan §7 spirit).
    source_corrected: str | None = Field(default=None, max_length=4096)


class AudioClip(DomainModel):
    """One cached human pronunciation recording (ADR-0007).

    ``local_path`` is set once the bytes are stored under user-data/audio; a
    clip without it has metadata only. License/artist come from Commons
    imageinfo at fetch time — never invented later.
    """

    variant: str = Field(min_length=1, max_length=8)  # "uk", "us", ...
    filename: str = Field(min_length=1, max_length=256)
    url: str = Field(min_length=1, max_length=512)
    license_short: str = Field(min_length=1, max_length=64)
    artist: str | None = Field(default=None, max_length=256)
    local_path: str | None = Field(default=None, max_length=512)


class GenerationRequest(DomainModel):
    """A bounded generation request built by the application prompt engine."""

    system_prompt: str = Field(min_length=1, max_length=8192)
    user_prompt: str = Field(min_length=1, max_length=8192)
    max_output_tokens: int = Field(gt=0, le=4096)
    #: Per-request thinking override for hybrid local models (plan §11
    #: amendment 2026-12-27): None = provider/server default; rewrite sets
    #: True. Remote providers ignore this field.
    enable_thinking: bool | None = None
    #: Streaming hook (amendment 2026-12-27d): the local provider invokes this
    #: with each reasoning delta as it arrives over SSE, so the UI can show a
    #: live thinking section. Non-streaming providers ignore it; excluded from
    #: serialization because callables are not data.
    on_reasoning_delta: Callable[[str], None] | None = Field(default=None, exclude=True)


class ModelSenseDraft(DomainModel):
    """The subset of a sense the model is allowed to produce.

    No provenance fields here: the application attaches origins after
    validation (plan §6).
    """

    part_of_speech: str | None = Field(default=None, max_length=40)
    definition_en: str | None = Field(default=None, max_length=500)
    meaning_zh: tuple[str, ...] = Field(default=(), max_length=8)
    usage_note: str | None = Field(default=None, max_length=300)


class ModelExamplesDraft(DomainModel):
    """Validated structured output for the background examples task (ADR-0005)."""

    examples: tuple[ModelExampleDraft, ...] = Field(default=(), max_length=5)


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
