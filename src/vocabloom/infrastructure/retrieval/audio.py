"""Pronunciation-audio retrieval from Wiktionary wikitext + Commons metadata (ADR-0007).

Wiktionary entries carry ``{{audio|lang|File.ogg|a=UK}}`` templates linking human
recordings on Wikimedia Commons. This fetcher parses those templates, resolves each
file's direct URL and per-file license/artist via the Commons imageinfo API, and can
download the bytes under a bounded cap. Same §8 discipline as evidence retrieval:
fixed-registry URLs only, stable user agent, throttling, bounded retries, size caps,
redirect rejection, honest empty results on anything unverified.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, cast
from urllib.parse import urlencode

import httpx

from vocabloom.domain.enums import Language
from vocabloom.domain.errors import RetrievalUnavailableError
from vocabloom.domain.models import AudioClip
from vocabloom.infrastructure.retrieval.registry import (
    COMMONS_AUDIO,
    WIKTIONARY_EN,
    SourceEntry,
)
from vocabloom.infrastructure.retrieval.wiktionary import USER_AGENT

#: ``{{audio|en|En-uk-hello.ogg|a=UK}}`` — fields split on '|', variant via a=.
AUDIO_TEMPLATE_RE = re.compile(r"\{\{audio\|([^{}]*?)\}\}")

#: Recordings are short; anything larger is not a word pronunciation.
MAX_AUDIO_BYTES = 2 * 1024 * 1024

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

#: Accent variants surfaced first when present (user decision 2026-12-27).
_PREFERRED_VARIANTS: tuple[str, ...] = ("uk", "us")

#: Locale tokens recognized inside Commons filenames (En-us-word.ogg style).
_ACCENT_TOKENS: frozenset[str] = frozenset({"us", "gb", "uk", "au", "ca", "nz", "ie", "za", "in"})


#: Descriptive a= hints mapped to display codes. Only unambiguous names; an
#: unmappable hint degrades to "en" rather than crashing AudioClip validation
#: (field evidence 2026-12-29: 'yarn' ships a=Southern England, 16 chars).
_ACCENT_ALIASES: dict[str, str] = {
    "southern england": "gb",
    "england": "gb",
    "britain": "gb",
    "united kingdom": "gb",
    "america": "us",
    "united states": "us",
}


def normalize_variant(raw: str) -> str:
    """Coerce any accent hint to a displayable code (<=8 chars, never empty).

    Known locale tokens pass through; unambiguous descriptive aliases map to
    their code; anything else becomes "en" — the clip still surfaces, labelled
    honestly as plain English rather than failing validation.
    """
    low = raw.strip().lower()
    if low in _ACCENT_TOKENS:
        return low
    mapped = _ACCENT_ALIASES.get(low)
    if mapped is not None:
        return mapped
    return "en"


def _derived_variant(filename: str) -> str:
    """Accent code from the filename's locale token, else empty.

    Field evidence 2026-12-29: real Wiktionary audio templates tag accents as
    GA/CA/AU (or omit them), so the ``a=`` field alone discarded most clips —
    'world' has En-us-world.oga tagged a=GA and came back empty. The filename
    locale prefix is the curated signal; token-splitting avoids substring
    false positives ('Canada-word' must not read as CA).
    """
    stem = filename.rsplit(".", 1)[0]
    for token in re.split(r"[-_.]", stem):
        low = token.lower()
        if low in _ACCENT_TOKENS:
            return low
    return ""


def parse_audio_templates(wikitext: str, language: Language) -> dict[str, str]:
    """Map accent variant → first Commons filename for one language's entries.

    Untrusted wikitext is narrowed defensively: malformed templates are skipped,
    never guessed at. First file per variant wins (entries list alternates
    speakers; the first is the conventional primary recording).
    """
    found: dict[str, str] = {}
    for match in AUDIO_TEMPLATE_RE.finditer(wikitext):
        # The regex consumes "{{audio|", so group(1) starts at the language.
        fields = [part.strip() for part in match.group(1).split("|")]
        if len(fields) < 2:
            continue
        lang, filename = fields[0], fields[1]
        if lang.lower() != language.value or not filename:
            continue
        # Filename locale token first; the a= field is only a hint; an English
        # recording with neither still surfaces as plain "en" (user decision
        # 2026-12-29: clearly state the derived accent, never drop it silently).
        hint = next((f[2:] for f in fields[2:] if f.startswith("a=")), "")
        variant = normalize_variant(_derived_variant(filename) or hint)
        found.setdefault(variant, filename.removeprefix("File:"))
    return found


class PronunciationAudioFetcher:
    """Bounded fetcher for pronunciation clips (metadata + optional bytes)."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        wiktionary: SourceEntry = WIKTIONARY_EN,
        commons: SourceEntry = COMMONS_AUDIO,
        timeout_seconds: float = 10.0,
        max_response_bytes: int = 512 * 1024,
        max_audio_bytes: int = MAX_AUDIO_BYTES,
        max_attempts: int = 2,
        min_interval_seconds: float = 1.0,
    ) -> None:
        self._wiktionary = wiktionary
        self._commons = commons
        self._client = client or httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=False,  # §8: reject unexpected redirects
            headers={"User-Agent": USER_AGENT},
        )
        self._max_response_bytes = max_response_bytes
        self._max_audio_bytes = max_audio_bytes
        self._max_attempts = max(1, max_attempts)
        self._min_interval = min_interval_seconds
        self._throttle_lock = asyncio.Lock()
        self._last_fetch: float = 0.0

    async def fetch_clips(
        self, headword: str, language: Language, *, variants: tuple[str, ...] | None = None
    ) -> tuple[AudioClip, ...]:
        """Metadata-only clips (preferred order); empty when nothing is verifiable.

        ``variants`` restricts the result to specific accent codes (the
        coordinator asks for uk/us — user decision 2026-12-27).
        """
        params = urlencode(
            {
                "action": "query",
                "titles": headword,
                "prop": "revisions",
                "rvprop": "content",
                "rvslots": "main",
                "formatversion": "2",
                "format": "json",
            }
        )
        wikitext = await self._get_bounded_json(f"{self._wiktionary.api_base_url}?{params}")
        wikitext_text = _extract_wikitext(wikitext)
        if not wikitext_text:
            return ()

        parsed = parse_audio_templates(wikitext_text, language)
        ordered = [v for v in _PREFERRED_VARIANTS if v in parsed] + sorted(
            v for v in parsed if v not in _PREFERRED_VARIANTS
        )
        if variants is not None:
            ordered = [v for v in ordered if v in variants]

        clips: list[AudioClip] = []
        for variant in ordered:
            filename = parsed[variant]
            clip = await self._resolve_clip(variant, filename)
            if clip is not None:
                clips.append(clip)
        return tuple(clips)

    async def download(self, clip: AudioClip) -> bytes:
        """Bounded byte fetch for one resolved clip (cap enforced here)."""
        return await self._fetch_bytes(clip.url, cap=self._max_audio_bytes)

    async def close(self) -> None:
        await self._client.aclose()

    # -- internals ---------------------------------------------------------------

    async def _resolve_clip(self, variant: str, filename: str) -> AudioClip | None:
        params = urlencode(
            {
                "action": "query",
                "titles": f"File:{filename}",
                "prop": "imageinfo",
                "iiprop": "url|extmetadata",
                "formatversion": "2",
                "format": "json",
            }
        )
        url = f"{self._commons.api_base_url}?{params}"
        if not url.startswith(self._commons.api_base_url):  # pragma: no cover
            raise RetrievalUnavailableError("URL outside registered source")
        payload = await self._get_bounded_json(url)
        query = cast("dict[str, Any] | None", payload.get("query"))
        if not isinstance(query, dict):
            return None
        pages = cast("list[Any] | None", query.get("pages"))
        if not isinstance(pages, list) or not pages:
            return None
        page = cast("dict[str, Any]", pages[0])
        info_list = cast("list[Any] | None", page.get("imageinfo"))
        if not isinstance(info_list, list) or not info_list:
            return None  # missing file — honest skip
        info = cast("dict[str, Any]", info_list[0])
        media_url = str(info.get("url") or "")
        if not media_url.startswith("https://"):
            return None
        meta = cast("dict[str, Any]", info.get("extmetadata") or {})
        license_short = _meta_text(meta, "LicenseShortName") or "unknown"
        artist = _meta_text(meta, "Artist")
        return AudioClip(
            # Defense in depth: no malformed hint can ever reach the model.
            variant=normalize_variant(variant),
            filename=filename[:256],
            url=media_url[:512],
            license_short=license_short[:64],
            artist=(artist[:256] if artist else None),
        )

    async def _get_bounded_json(self, url: str) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            if attempt > 1:
                await asyncio.sleep(0.5 * (attempt - 1))
            try:
                return cast(
                    "dict[str, Any]", await self._fetch_once(url, cap=self._max_response_bytes)
                )
            except RetrievalUnavailableError as exc:
                last_error = exc
        raise RetrievalUnavailableError(
            f"audio fetch failed after {self._max_attempts} attempts: {last_error}"
        )

    async def _fetch_bytes(self, url: str, *, cap: int) -> bytes:
        body = await self._fetch_once(url, cap=cap)
        assert isinstance(body, bytes)  # narrowed by the is_json branch above
        return body

    async def _fetch_once(self, url: str, *, cap: int) -> dict[str, Any] | bytes:
        is_json = "api.php" in url
        async with self._throttle_lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_fetch)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_fetch = time.monotonic()
            try:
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
                        if total > cap:
                            raise RetrievalUnavailableError(
                                "response exceeds size cap (bounded memory)"
                            )
                        chunks.append(chunk)
            except httpx.HTTPError as exc:
                raise RetrievalUnavailableError(f"network error: {exc}") from exc

        body = b"".join(chunks)
        if not is_json:
            return body
        try:
            parsed = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise RetrievalUnavailableError(f"invalid JSON from source: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RetrievalUnavailableError("source returned a non-object payload")
        return cast("dict[str, Any]", parsed)


def _extract_wikitext(payload: dict[str, Any]) -> str | None:
    query = cast("dict[str, Any] | None", payload.get("query"))
    if not isinstance(query, dict):
        return None
    pages = cast("list[Any] | None", query.get("pages"))
    if not isinstance(pages, list) or not pages:
        return None
    page = cast("dict[str, Any]", pages[0])
    revisions = cast("list[Any] | None", page.get("revisions"))
    if not isinstance(revisions, list) or not revisions:
        return None
    revision = cast("dict[str, Any]", revisions[0])
    raw_slots = revision.get("slots")
    if not isinstance(raw_slots, dict):
        return None
    slots = cast("dict[str, Any]", raw_slots)
    main_raw = slots.get("main")
    if not isinstance(main_raw, dict):
        return None
    main = cast("dict[str, Any]", main_raw)
    content = main.get("content")
    return str(content) if isinstance(content, str) else None


def _meta_text(meta: dict[str, Any], key: str) -> str | None:
    raw_entry = meta.get(key)
    if not isinstance(raw_entry, dict):
        return None
    entry = cast("dict[str, Any]", raw_entry)
    value = entry.get("value")
    if not isinstance(value, str):
        return None
    # Commons metadata carries HTML fragments; strip tags for display safety.
    text = re.sub(r"<[^>]+>", "", value).strip()
    return text or None
