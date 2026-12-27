"""Typed enums shared across the domain and application layers."""

from enum import StrEnum


class Language(StrEnum):
    """Supported lookup languages.

    Traditional Chinese input is recognised and preserved; optional
    Traditional Chinese output is deferred until quality testing (plan §1).
    """

    EN = "en"
    ZH_HANS = "zh-Hans"
    ZH_HANT = "zh-Hant"


class LookupStatus(StrEnum):
    """Outcome of a lookup, derived from evidence — never self-reported by the model."""

    FOUND = "found"
    PARTIAL = "partial"
    NOT_FOUND = "not_found"


class EvidenceKind(StrEnum):
    """Provenance class attached to every sense or example shown to the user."""

    LEXICON = "lexicon"
    WEB = "web"
    AI_GENERATED = "ai_generated"


class CacheKind(StrEnum):
    """Cached-result class (plan §12): distinguish offline, grounded and
    AI-only results; never present a fetched result as local lexicon data."""

    OFFLINE = "offline"
    GROUNDED = "grounded"
    AI_ONLY = "ai_only"
    #: Background usage-example enrichment (ADR-0005).
    EXAMPLES = "examples"
