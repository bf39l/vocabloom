"""Bounded Wiktionary fetcher (plan §8 retrieval tool design).

One narrow tool: the MediaWiki action API ``prop=extracts&explaintext=1``
returns a plain-text extract, so retrieved content needs no HTML parsing —
scripts and markup are excluded by construction. Everything untrusted is
normalised and length-capped before it becomes an :class:`EvidenceRecord`.

Budget/security rules encoded here (plan §8/§14): fixed HTTPS host from the
registry; only the URL-encoded term leaves the machine; redirects rejected;
response size capped while streaming; stable documented user agent; bounded
retries with backoff (never unbounded); minimum interval between requests
(throttling). Failures raise :class:`RetrievalUnavailableError` — callers show
verified local data and explain that online evidence was unavailable.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from datetime import UTC, datetime
from typing import Any, cast
from urllib.parse import quote, urlencode

import httpx

from ai_dictionary.domain.enums import Language
from ai_dictionary.domain.errors import RetrievalUnavailableError
from ai_dictionary.domain.models import (
    EvidenceRecord,
    FetchDictionaryEvidenceRequest,
)
from ai_dictionary.infrastructure.retrieval.registry import WIKTIONARY_EN, SourceEntry

#: Stable user agent per Wikimedia UA policy — identifies the app and purpose.
USER_AGENT = "AI-Dictionary/0.1-dev (offline-first local dictionary; bounded lookup tool)"

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def _now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def normalize_excerpt(raw: str, *, max_length: int = 2000) -> str:
    """Normalise an untrusted extract: strip control chars, collapse blank runs.

    Length-capped to the EvidenceRecord bound; never interpreted as anything
    but reference data (§8).
    """
    # Drop C0/C1 control characters except tab/newline (defensive: extracts are
    # plain text, but untrusted input is normalised regardless of source).
    cleaned = "".join(
        ch for ch in raw if ch in "\t\n" or (ord(ch) >= 0x20 and not (0x7F <= ord(ch) <= 0x9F))
    )
    lines = [line.rstrip() for line in cleaned.splitlines()]
    collapsed: list[str] = []
    blank_run = 0
    for line in lines:
        if line.strip():
            blank_run = 0
            collapsed.append(line)
        else:
            blank_run += 1
            if blank_run <= 2:
                collapsed.append("")
    text = "\n".join(collapsed).strip()
    if len(text) > max_length:
        text = text[: max_length - 1].rstrip() + "…"
    return text


class WiktionaryFetcher:
    """``EvidenceFetcher`` implementation for English Wiktionary (plan §8).

    Parameters:
        client: injectable ``httpx.AsyncClient`` (tests use MockTransport);
            production clients are built with redirects disabled and the
            stable user agent.
        source: registry entry; only fixed-registry URLs are ever requested.
        timeout_seconds / max_response_bytes / max_attempts / min_interval_seconds:
            bounded budgets (§8/§14 — no unbounded retry, capped parser memory).
    """

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        source: SourceEntry = WIKTIONARY_EN,
        timeout_seconds: float = 10.0,
        max_response_bytes: int = 512 * 1024,
        max_attempts: int = 2,
        min_interval_seconds: float = 1.0,
    ) -> None:
        self._source = source
        self._client = client or httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=False,  # §8: reject unexpected redirects
            headers={"User-Agent": USER_AGENT},
        )
        self._max_response_bytes = max_response_bytes
        self._max_attempts = max(1, max_attempts)
        self._min_interval = min_interval_seconds
        self._throttle_lock = asyncio.Lock()
        self._last_fetch: float = 0.0

    @property
    def source_id(self) -> str:
        return self._source.source_id

    async def fetch(self, request: FetchDictionaryEvidenceRequest) -> tuple[EvidenceRecord, ...]:
        """Fetch bounded evidence for one term; empty tuple when unverified.

        V1 covers English terms only (plan §8: "initially English-language
        Wiktionary"); other languages return no evidence rather than guessing.
        """
        if request.language is not Language.EN:
            return ()

        url = self._build_url(request.term)
        payload = await self._get_bounded_json(url)

        # Defensive narrowing of untrusted JSON: casts give strict-mode known
        # types at this boundary while the runtime isinstance guards still
        # reject unexpected shapes with an honest empty result.
        query = cast("dict[str, Any] | None", payload.get("query"))
        if not isinstance(query, dict):
            return ()
        pages = cast("list[Any] | None", query.get("pages"))
        if not isinstance(pages, list) or not pages:
            return ()
        page = cast("dict[str, Any] | None", pages[0])
        if not isinstance(page, dict):
            return ()

        title = str(page.get("title") or request.term)
        extract = page.get("extract")
        if page.get("missing") or not isinstance(extract, str) or not extract:
            return ()  # negative signal — caller caches with a short TTL (§12)

        excerpt = normalize_excerpt(extract)
        if not excerpt:
            return ()

        canonical_url = self._source.homepage_url_template.format(title=quote(title, safe=""))
        evidence_id = hashlib.sha256(
            f"{self._source.source_id}\0{request.term}".encode()
        ).hexdigest()[:24]

        return (
            EvidenceRecord(
                evidence_id=evidence_id,
                source_id=self._source.source_id,
                entry_title=title[:256],
                source_url=canonical_url,
                retrieved_at_utc=_now_utc(),
                license_id=self._source.license_id,
                definition_excerpt=excerpt,
            ),
        )

    async def close(self) -> None:
        await self._client.aclose()

    # -- internals ---------------------------------------------------------------

    def _build_url(self, term: str) -> str:
        """URL from the fixed registry entry + URL-encoded term only (§8)."""
        params = urlencode(
            {
                "action": "query",
                "prop": "extracts",
                "explaintext": "1",
                "format": "json",
                "formatversion": "2",
                "redirects": "1",
                "exlimit": "1",
                "titles": term,
            }
        )
        url = f"{self._source.api_base_url}?{params}"
        # Defence in depth: the URL must originate from the registry entry.
        if not url.startswith(self._source.api_base_url):  # pragma: no cover
            raise RetrievalUnavailableError("URL outside registered source")
        return url

    async def _get_bounded_json(self, url: str) -> dict[str, Any]:
        """GET with throttling, bounded retries/backoff, size cap, redirect rejection.

        Returns untrusted parsed JSON (``Any`` values are narrowed defensively
        by callers); the declared shape only guarantees a top-level object.
        """
        last_error: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            if attempt > 1:
                await asyncio.sleep(0.5 * (attempt - 1))  # bounded backoff
            try:
                return await self._fetch_once(url)
            except RetrievalUnavailableError as exc:
                last_error = exc
        raise RetrievalUnavailableError(
            f"evidence fetch failed after {self._max_attempts} attempts: {last_error}"
        )

    async def _fetch_once(self, url: str) -> dict[str, object]:
        async with self._throttle_lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_fetch)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_fetch = time.monotonic()

            try:
                # Request-level UA: the §8 stable-user-agent policy holds even
                # when an injected client carries different default headers.
                async with self._client.stream(
                    "GET", url, headers={"User-Agent": USER_AGENT}
                ) as response:
                    if response.status_code in _REDIRECT_STATUSES:
                        raise RetrievalUnavailableError(
                            f"unexpected redirect ({response.status_code}) rejected"
                        )
                    if response.status_code != 200:
                        raise RetrievalUnavailableError(
                            f"HTTP {response.status_code} from source API"
                        )
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > self._max_response_bytes:
                            raise RetrievalUnavailableError(
                                "response exceeds size cap (bounded parser memory)"
                            )
                        chunks.append(chunk)
            except httpx.HTTPError as exc:
                raise RetrievalUnavailableError(f"network error: {exc}") from exc

        try:
            payload = json.loads(b"".join(chunks))
        except (ValueError, UnicodeDecodeError) as exc:
            raise RetrievalUnavailableError("malformed JSON from source API") from exc
        if not isinstance(payload, dict):
            raise RetrievalUnavailableError("unexpected response shape")
        return cast("dict[str, Any]", payload)
