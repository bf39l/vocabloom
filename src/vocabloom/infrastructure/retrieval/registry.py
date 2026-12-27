"""Fixed registry of registered dictionary sources (plan §8).

Fetcher code generates URLs ONLY from these entries plus the URL-encoded term;
a model-supplied or arbitrary URL is never fetched. Each entry records the
attribution and licensing obligations that must travel with retrieved content
(§8: title, canonical link, retrieval date, applicable license).

V1 scope per plan §8: English-language Wiktionary via its supported MediaWiki
action API (``prop=extracts&explaintext=1`` — plain text, so no HTML parsing or
script stripping is needed by construction). A second licensed source is added
only after reliability and permissions testing; obligations are tracked in
docs/retrieval-sources.md.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SourceEntry:
    """One registered dictionary source with its fixed access parameters."""

    source_id: str
    name: str
    #: Fixed HTTPS API endpoint — scheme and host are validated at fetch time.
    api_base_url: str
    license_id: str
    #: Human-readable attribution line shown with retrieved content (§8).
    attribution: str
    #: Canonical page URL template; ``{title}`` is substituted with the
    #: URL-encoded page title. Built by the fetcher, never taken from markup.
    homepage_url_template: str


WIKTIONARY_EN = SourceEntry(
    source_id="wiktionary-en",
    name="English Wiktionary (MediaWiki action API)",
    api_base_url="https://en.wiktionary.org/w/api.php",
    license_id="CC BY-SA 4.0",
    attribution=(
        "Definition excerpt from English Wiktionary (en.wiktionary.org), "
        "© Wiktionary contributors, CC BY-SA 4.0"
    ),
    homepage_url_template="https://en.wiktionary.org/wiki/{title}",
)

COMMONS_AUDIO = SourceEntry(
    source_id="wikimedia-commons-audio",
    name="Wikimedia Commons pronunciation audio (MediaWiki action API)",
    api_base_url="https://commons.wikimedia.org/w/api.php",
    license_id="per-file (CC BY-SA / CC BY / public domain etc.)",
    attribution=(
        "Pronunciation recording from Wikimedia Commons; per-file license and "
        "author shown with playback"
    ),
    homepage_url_template="https://commons.wikimedia.org/wiki/File:{title}",
)

#: Registry lookup by source_id; the fetchers only ever use these entries.
REGISTRY: dict[str, SourceEntry] = {
    WIKTIONARY_EN.source_id: WIKTIONARY_EN,
    COMMONS_AUDIO.source_id: COMMONS_AUDIO,
}


def get_source(source_id: str) -> SourceEntry | None:
    return REGISTRY.get(source_id)
