"""Unit tests for M2 retrieval (plan §8): bounded fetcher, TTL web cache, and
the grounded-synthesis lookup flow. No live network — httpx.MockTransport for
the fetcher, fake fetchers/providers for the coordinator.

Coverage: URL construction from the fixed registry only, evidence parsing +
attribution fields, missing-page negatives, redirect rejection, response size
cap, malformed JSON, bounded retries (§14), non-English gate, excerpt
normalisation; web-cache TTL semantics (found/missing/expired); grounded flow
provenance, opt-in gating, cache hits skipping fetches, honest uncached
failures, and the wall-clock budget.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from ai_dictionary.application.lookup import LookupCoordinator
from ai_dictionary.application.retrieval import (
    RetrievalPolicy,
    compute_evidence_cache_key,
)
from ai_dictionary.domain.enums import EvidenceKind, Language, LookupStatus
from ai_dictionary.domain.errors import RetrievalUnavailableError
from ai_dictionary.domain.models import (
    EvidenceRecord,
    FetchDictionaryEvidenceRequest,
    ModelLookupDraft,
    ModelSenseDraft,
)
from ai_dictionary.infrastructure.retrieval.registry import WIKTIONARY_EN
from ai_dictionary.infrastructure.retrieval.wiktionary import (
    WiktionaryFetcher,
    normalize_excerpt,
)
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository
from ai_dictionary.testing.fakes import (
    DEMO_ENTRIES,
    FakeLLMProvider,
    InMemoryLexiconRepository,
)

# -- fetcher fixtures ------------------------------------------------------------------


def _api_payload(
    *,
    extract: str = "A neologism meaning X.",
    title: str = "enshittification",
    missing: bool = False,
) -> dict[str, Any]:
    page: dict[str, Any] = {"pageid": 1, "ns": 0, "title": title}
    if missing:
        page["missing"] = True
    else:
        page["extract"] = extract
    return {"batchcomplete": True, "query": {"pages": [page]}}


def _fetcher(handler: Any, **kwargs: Any) -> WiktionaryFetcher:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    return WiktionaryFetcher(client=client, min_interval_seconds=0.0, **kwargs)


def _request(
    term: str = "enshittification", language: Language = Language.EN
) -> FetchDictionaryEvidenceRequest:
    return FetchDictionaryEvidenceRequest(term=term, language=language)


# -- fetcher behaviour -------------------------------------------------------------------


async def test_fetch_positive_parses_evidence_record() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_api_payload())

    fetcher = _fetcher(handler)
    records = await fetcher.fetch(_request())

    assert len(records) == 1
    record = records[0]
    assert record.source_id == "wiktionary-en"
    assert record.license_id == "CC BY-SA 4.0"
    assert record.entry_title == "enshittification"
    # Canonical URL is built from the registry template — never response markup.
    assert record.source_url.startswith("https://en.wiktionary.org/wiki/")
    assert record.definition_excerpt == "A neologism meaning X."
    assert record.retrieved_at_utc  # stamped

    # Only the encoded term leaves the machine; fixed API host + stable UA (§8).
    assert len(seen) == 1
    url = str(seen[0].url)
    assert url.startswith(WIKTIONARY_EN.api_base_url)
    assert "titles=enshittification" in url
    assert seen[0].headers["user-agent"].startswith("AI-Dictionary/")


def _missing_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=_api_payload(missing=True))


async def test_fetch_missing_page_returns_empty() -> None:
    fetcher = _fetcher(_missing_handler)
    assert await fetcher.fetch(_request(term="zzflurbxyzqq")) == ()


async def test_non_english_language_skips_network() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("network must not be touched for non-EN terms")

    fetcher = _fetcher(handler)
    assert await fetcher.fetch(_request(term="五大连池", language=Language.ZH_HANS)) == ()


async def test_redirect_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://evil.example/x"})

    fetcher = _fetcher(handler, max_attempts=1)
    with pytest.raises(RetrievalUnavailableError, match="redirect"):
        await fetcher.fetch(_request())


async def test_response_size_cap_is_enforced() -> None:
    huge = _api_payload(extract="x" * 5000)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=huge)

    fetcher = _fetcher(handler, max_response_bytes=1024, max_attempts=1)
    with pytest.raises(RetrievalUnavailableError, match="size cap"):
        await fetcher.fetch(_request())


def _malformed_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="<html>not json</html>")


async def test_malformed_json_is_unavailable() -> None:
    fetcher = _fetcher(_malformed_handler, max_attempts=1)
    with pytest.raises(RetrievalUnavailableError):
        await fetcher.fetch(_request())


async def test_retries_are_bounded_not_unbounded() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(500)

    fetcher = _fetcher(handler, max_attempts=2)
    with pytest.raises(RetrievalUnavailableError, match="after 2 attempts"):
        await fetcher.fetch(_request())
    assert calls["n"] == 2  # §14: no unbounded retry


async def test_retry_recovers_on_later_attempt() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503)
        return httpx.Response(200, json=_api_payload())

    fetcher = _fetcher(handler, max_attempts=3)
    records = await fetcher.fetch(_request())
    assert len(records) == 1
    assert calls["n"] == 3


def test_normalize_excerpt_strips_controls_and_caps() -> None:
    raw = "line\x00 one\n\n\n\nline two \x7f tail" + " x" * 2000
    normalized = normalize_excerpt(raw, max_length=100)
    assert "\x00" not in normalized
    assert "\x7f" not in normalized
    assert len(normalized) <= 100
    assert normalized.endswith("…")


# -- web cache TTL semantics (§8/§12) -------------------------------------------------------


def _evidence(term: str = "enshittification") -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id="wiktionary-en:test1234",
        source_id="wiktionary-en",
        entry_title=term,
        source_url=f"https://en.wiktionary.org/wiki/{term}",
        retrieved_at_utc="2026-12-25T00:00:00+00:00",
        license_id="CC BY-SA 4.0",
        definition_excerpt=f"Definition of {term}.",
    )


async def test_web_cache_found_round_trip(tmp_path: Path) -> None:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    key = compute_evidence_cache_key("wiktionary-en", Language.EN, "enshittification")
    payload = json.dumps([_evidence().model_dump()])

    await repo.put_cached_evidence(
        key,
        source_id="wiktionary-en",
        term="enshittification",
        language=Language.EN,
        status="found",
        evidence_json=payload,
        ttl_seconds=3600,
    )
    cached = await repo.get_cached_evidence(key)
    assert cached is not None
    assert cached.status == "found"
    assert json.loads(cached.evidence_json or "[]")[0]["entry_title"] == "enshittification"


async def test_web_cache_missing_entry_and_expiry(tmp_path: Path) -> None:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    key = compute_evidence_cache_key("wiktionary-en", Language.EN, "zzznew")

    # Negative entries are stored with a short TTL and read back as 'missing'.
    await repo.put_cached_evidence(
        key,
        source_id="wiktionary-en",
        term="zzznew",
        language=Language.EN,
        status="missing",
        evidence_json=None,
        ttl_seconds=86400,
    )
    cached = await repo.get_cached_evidence(key)
    assert cached is not None
    assert cached.status == "missing"

    # Expired rows read as absent — never permanently suppress a new word (§12).
    expired_key = compute_evidence_cache_key("wiktionary-en", Language.EN, "zzzexpired")
    await repo.put_cached_evidence(
        expired_key,
        source_id="wiktionary-en",
        term="zzzexpired",
        language=Language.EN,
        status="missing",
        evidence_json=None,
        ttl_seconds=-1,
    )
    assert await repo.get_cached_evidence(expired_key) is None


def test_evidence_cache_key_sensitivity() -> None:
    base = compute_evidence_cache_key("wiktionary-en", Language.EN, "run")
    assert base != compute_evidence_cache_key("other-source", Language.EN, "run")
    assert base != compute_evidence_cache_key("wiktionary-en", Language.ZH_HANS, "run")
    assert base != compute_evidence_cache_key("wiktionary-en", Language.EN, "runs")


# -- coordinator grounded flow ------------------------------------------------------------------


class FakeFetcher:
    """Structural EvidenceFetcher double recording calls."""

    def __init__(
        self,
        records: tuple[EvidenceRecord, ...] = (),
        error: Exception | None = None,
        delay: float = 0.0,
    ) -> None:
        self._records = records
        self._error = error
        self._delay = delay
        self.calls: list[FetchDictionaryEvidenceRequest] = []

    @property
    def source_id(self) -> str:
        return "wiktionary-en"

    async def fetch(self, request: FetchDictionaryEvidenceRequest) -> tuple[EvidenceRecord, ...]:
        self.calls.append(request)
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error
        return self._records


def _grounded_draft() -> ModelLookupDraft:
    return ModelLookupDraft(
        headword="enshittification",
        senses=(ModelSenseDraft(meaning_zh=("腐化过程",), definition_en="the process of decay"),),
    )


def _coordinator(
    tmp_path: Path,
    *,
    fetcher: FakeFetcher | None = None,
    policy: RetrievalPolicy | None = None,
    provider: object | None = None,
) -> tuple[LookupCoordinator, AppStateRepository]:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    coordinator = LookupCoordinator(
        lexicon=InMemoryLexiconRepository(entries=DEMO_ENTRIES),
        provider=provider,  # type: ignore[arg-type]
        fetcher=fetcher,  # type: ignore[arg-type]
        evidence_cache=repo,
        retrieval_policy=policy if policy is not None else RetrievalPolicy(enabled=True),
    )
    return coordinator, repo


async def test_grounded_flow_produces_web_provenance_and_attribution(
    tmp_path: Path,
) -> None:
    fetcher = FakeFetcher(records=(_evidence(),))
    provider = FakeLLMProvider(drafts=(_grounded_draft(),))
    coordinator, _repo = _coordinator(tmp_path, fetcher=fetcher, provider=provider)

    result = await coordinator.lookup(
        "enshittification", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert result.status is LookupStatus.PARTIAL  # AI over web evidence — never "verified found"
    kinds = {origin.kind for origin in result.origins}
    assert EvidenceKind.WEB in kinds
    assert EvidenceKind.AI_GENERATED in kinds
    # §8 attribution travels with the result: license + canonical link.
    caveat = result.caveat or ""
    assert "CC BY-SA 4.0" in caveat
    assert "en.wiktionary.org" in caveat
    assert len(fetcher.calls) == 1


async def test_retrieval_disabled_never_fetches(tmp_path: Path) -> None:
    # §8 default OFF: explicit opt-in required — no silent network access.
    fetcher = FakeFetcher(records=(_evidence(),))
    provider = FakeLLMProvider(drafts=(_grounded_draft(),))
    coordinator, _repo = _coordinator(
        tmp_path, fetcher=fetcher, policy=RetrievalPolicy(enabled=False), provider=provider
    )

    result = await coordinator.lookup(
        "enshittification", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert fetcher.calls == []
    # Falls back to the plain AI-only path (still honest PARTIAL).
    kinds = {origin.kind for origin in result.origins}
    assert EvidenceKind.WEB not in kinds


async def test_evidence_cache_hit_skips_fetch(tmp_path: Path) -> None:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    key = compute_evidence_cache_key("wiktionary-en", Language.EN, "enshittification")
    await repo.put_cached_evidence(
        key,
        source_id="wiktionary-en",
        term="enshittification",
        language=Language.EN,
        status="found",
        evidence_json=json.dumps([_evidence().model_dump()]),
        ttl_seconds=3600,
    )

    fetcher = FakeFetcher(records=(_evidence(),))  # would succeed if called
    provider = FakeLLMProvider(drafts=(_grounded_draft(),))
    coordinator = LookupCoordinator(
        lexicon=InMemoryLexiconRepository(entries=DEMO_ENTRIES),
        provider=provider,  # type: ignore[arg-type]
        fetcher=fetcher,  # type: ignore[arg-type]
        evidence_cache=repo,
        retrieval_policy=RetrievalPolicy(enabled=True),
    )

    result = await coordinator.lookup(
        "enshittification", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert fetcher.calls == []  # served from the web cache
    kinds = {origin.kind for origin in result.origins}
    assert EvidenceKind.WEB in kinds


async def test_negative_cache_skips_fetch(tmp_path: Path) -> None:
    repo = AppStateRepository(tmp_path / "app.sqlite")
    key = compute_evidence_cache_key("wiktionary-en", Language.EN, "enshittification")
    await repo.put_cached_evidence(
        key,
        source_id="wiktionary-en",
        term="enshittification",
        language=Language.EN,
        status="missing",
        evidence_json=None,
        ttl_seconds=86400,
    )

    fetcher = FakeFetcher(records=(_evidence(),))  # would succeed if called
    coordinator, _repo = _coordinator(tmp_path, fetcher=fetcher)

    result = await coordinator.lookup(
        "enshittification", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert fetcher.calls == []  # cached negative suppresses briefly (§12)
    assert result.status is LookupStatus.NOT_FOUND  # no provider → honest not-found


async def test_fetch_error_is_honest_and_never_cached(tmp_path: Path) -> None:
    fetcher = FakeFetcher(error=RetrievalUnavailableError("network down"))
    coordinator, repo = _coordinator(tmp_path, fetcher=fetcher)

    result = await coordinator.lookup(
        "enshittification", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert result.status is LookupStatus.NOT_FOUND
    caveat = result.caveat or ""
    assert "online evidence unavailable" in caveat
    assert "network down" in caveat
    # §12: failed responses are never cached.
    key = compute_evidence_cache_key("wiktionary-en", Language.EN, "enshittification")
    assert await repo.get_cached_evidence(key) is None


async def test_wall_clock_budget_is_enforced(tmp_path: Path) -> None:
    fetcher = FakeFetcher(records=(_evidence(),), delay=0.5)
    policy = RetrievalPolicy(enabled=True, wall_clock_budget_seconds=0.05)
    coordinator, _repo = _coordinator(tmp_path, fetcher=fetcher, policy=policy)

    result = await coordinator.lookup(
        "enshittification", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert result.status is LookupStatus.NOT_FOUND
    assert "timed out" in (result.caveat or "")
