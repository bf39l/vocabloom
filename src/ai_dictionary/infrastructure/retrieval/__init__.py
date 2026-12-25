"""Bounded online retrieval for registered dictionary sources (plan §8).

Security and budget rules are encoded in the fetchers: fixed HTTPS hosts from
the registry, URL-encoded term only, redirects rejected, response size capped,
stable user agent, bounded retries, throttling. Retrieved strings are untrusted
data — normalised and length-capped, never interpreted as instructions.
"""

from ai_dictionary.infrastructure.retrieval.registry import (
    REGISTRY,
    WIKTIONARY_EN,
    SourceEntry,
    get_source,
)
from ai_dictionary.infrastructure.retrieval.wiktionary import WiktionaryFetcher

__all__ = [
    "REGISTRY",
    "WIKTIONARY_EN",
    "SourceEntry",
    "WiktionaryFetcher",
    "get_source",
]
