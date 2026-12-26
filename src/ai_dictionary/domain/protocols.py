"""Provider protocols (plan §5, §6, §8).

Infrastructure adapters implement these; the application depends only on the
protocols. Qt types must never appear here or in anything they reference.
"""

from typing import Literal, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from ai_dictionary.domain.enums import CacheKind, Language
from ai_dictionary.domain.models import (
    CachedEvidence,
    EvidenceRecord,
    FetchDictionaryEvidenceRequest,
    GenerationRequest,
    HistoryRecord,
    LexicalEntry,
)

T = TypeVar("T", bound=BaseModel)


@runtime_checkable
class LLMProvider(Protocol):
    """Typed structured-output interface over the local inference runtime.

    Implementations validate raw model JSON against ``response_model`` and
    raise :class:`~ai_dictionary.domain.errors.InvalidModelOutputError` on
    failure; they never return unvalidated payloads.
    """

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T: ...

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        """Like :meth:`generate`, also returning the model's reasoning text.

        ``None`` when the backend exposes no separate reasoning channel or
        thinking is not enabled for this request (plan §11 amendment
        2026-12-27). Remote providers currently return None — their thinking
        mechanisms differ and surfacing them is a backlog item.
        """
        ...

    async def close(self) -> None: ...


@runtime_checkable
class LexiconRepository(Protocol):
    """Read-only access to the bundled lexical database (plan §7).

    Implementations resolve exact case-preserving matches first, then folded
    keys and registered variants; ``lookup_lemma_for`` backs English
    lemma/inflection mapping.
    """

    async def lookup_exact(self, term: str, language: Language) -> tuple[LexicalEntry, ...]: ...

    async def lookup_lemma_for(self, form: str, language: Language) -> str | None: ...


@runtime_checkable
class EvidenceFetcher(Protocol):
    """Bounded fetcher for one registered dictionary source (M2).

    The implementation generates URLs from its fixed registry and the
    URL-encoded term only; it never fetches a model-supplied URL.
    ``source_id`` identifies the registry entry so cache keys stay
    source-agnostic (§8/§12).
    """

    @property
    def source_id(self) -> str: ...

    async def fetch(
        self, request: FetchDictionaryEvidenceRequest
    ) -> tuple[EvidenceRecord, ...]: ...


@runtime_checkable
class HistoryStore(Protocol):
    """Append-only history of COMPLETED lookups/translations (plan §12).

    Implementations must never store cancelled, invalid, failed or incomplete
    responses; the toggle for disabling history storage lives inside them.
    """

    async def record_history(self, record: HistoryRecord) -> None: ...


@runtime_checkable
class LookupCache(Protocol):
    """Offline lookup-result cache keyed by the full §12 component set."""

    async def get_cached_lookup(self, cache_key: str) -> str | None: ...

    async def cache_lookup(self, cache_key: str, result_json: str, kind: CacheKind) -> None: ...


@runtime_checkable
class TranslationCache(Protocol):
    """Offline translation-result cache keyed by the full §12 component set."""

    async def get_cached_translation(self, cache_key: str) -> str | None: ...

    async def cache_translation(self, cache_key: str, result_json: str) -> None: ...


class RewriteCache(Protocol):
    """Offline rewrite-result cache (§12 task key "rewrite:<tone>:think")."""

    async def get_cached_rewrite(self, cache_key: str) -> str | None: ...

    async def cache_rewrite(self, cache_key: str, result_json: str) -> None: ...


class RewriteHistoryRecorder(Protocol):
    """Records COMPLETED rewrites for the persistent history list.

    Implementations honour the §12 history toggle internally and never store
    cancelled or failed responses (plan §11 amendment 2026-12-27).
    """

    async def record_rewrite(
        self,
        *,
        original_text: str,
        tone: str,
        rewritten: str,
        note: str | None,
        cached: bool,
    ) -> None: ...


@runtime_checkable
class EvidenceCacheStore(Protocol):
    """Web-evidence cache with TTL semantics (plan §8/§12).

    Expired rows read as absent; negative ('missing') entries use short TTLs.
    Only completed successful fetches are stored — failures/cancellations never
    are (§12).
    """

    async def get_cached_evidence(self, cache_key: str) -> CachedEvidence | None: ...

    async def put_cached_evidence(
        self,
        cache_key: str,
        *,
        source_id: str,
        term: str,
        language: Language,
        status: Literal["found", "missing"],
        evidence_json: str | None,
        ttl_seconds: float,
    ) -> None: ...
