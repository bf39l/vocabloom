"""ADR-0007 pronunciation audio: parsing, licensing metadata and the
cache-survives-clears guarantee (user requirement 2026-12-27).

No network: httpx MockTransport for the fetcher; a stub fetcher + real
AppStateRepository for coordinator semantics.
"""

from __future__ import annotations

from pathlib import Path

import httpx

from vocabloom.application.audio import PronunciationCoordinator
from vocabloom.domain.enums import Language, LookupStatus
from vocabloom.domain.models import AudioClip
from vocabloom.infrastructure.retrieval.audio import (
    PronunciationAudioFetcher,
    parse_audio_templates,
)
from vocabloom.infrastructure.storage.app_state import AppStateRepository

EN = Language.EN

WIKITEXT_FIXTURE = """
==English==

===Pronunciation===
* IPA(key): /həˈloʊ/
**** {{audio|en|En-uk-hello.ogg|a=UK}}
*** {{audio|en|En-au-hello.ogg|a=AU}}
| {{audio|en|en-us-hello.ogg|a=US}}
| {{audio|en|en-us-hello-2.ogg|a=US}}

===Noun===
# hello
"""


def _client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler, follow_redirects=False)


class TestTemplateParsing:
    def test_uk_us_first_and_one_file_per_variant(self) -> None:
        variants = parse_audio_templates(WIKITEXT_FIXTURE, EN)
        assert variants["uk"] == "En-uk-hello.ogg"
        assert variants["us"] == "en-us-hello.ogg"  # first file wins
        assert variants["au"] == "En-au-hello.ogg"

    def test_other_language_ignored(self) -> None:
        wikitext = "{{audio|fr|Fr-bonjour.ogg|a=FR}}"
        assert parse_audio_templates(wikitext, EN) == {}

    def test_filename_locale_wins_over_a_field_hint(self) -> None:
        # Field evidence 2026-12-29: 'world' ships En-us-world.oga tagged a=GA;
        # the curated filename prefix is the signal, not the a= hint.
        wikitext = "{{audio|en|En-us-world.oga|a=GA}}"
        assert parse_audio_templates(wikitext, EN) == {"us": "En-us-world.oga"}

    def test_a_field_used_when_filename_has_no_locale_token(self) -> None:
        wikitext = "{{audio|en|World-pronunciation.ogg|a=UK}}"
        assert parse_audio_templates(wikitext, EN) == {"uk": "World-pronunciation.ogg"}

    def test_unlabelled_english_recording_surfaces_as_en(self) -> None:
        # Never drop a recording silently; state the derived accent plainly.
        wikitext = "{{audio|en|Speaker-one-world.ogg}}"
        assert parse_audio_templates(wikitext, EN) == {"en": "Speaker-one-world.ogg"}

    def test_descriptive_a_hint_maps_to_code(self) -> None:
        # Field evidence 2026-12-29: 'yarn' ships LL-Q1860 (eng)-Vealhurl-yarn.wav
        # with a=Southern England — 16 chars, which crashed AudioClip validation.
        wikitext = "{{audio|en|LL-Q1860 (eng)-Vealhurl-yarn.wav|a=Southern England}}"
        assert parse_audio_templates(wikitext, EN) == {"gb": "LL-Q1860 (eng)-Vealhurl-yarn.wav"}

    def test_unmappable_hint_degrades_to_en_not_crash(self) -> None:
        wikitext = "{{audio|en|Speaker-world.ogg|a=Transylvanian Highlands}}"
        assert parse_audio_templates(wikitext, EN) == {"en": "Speaker-world.ogg"}

    def test_locale_token_matching_is_not_substring(self) -> None:
        # 'Canada-word' must not read as a CA accent.
        wikitext = "{{audio|en|Canada-word.ogg}}"
        assert parse_audio_templates(wikitext, EN) == {"en": "Canada-word.ogg"}


class TestFetcherMetadata:
    async def test_clips_resolve_license_and_artist(self) -> None:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            calls.append(url)
            if "en.wiktionary.org" in url:
                return httpx.Response(
                    200,
                    json={
                        "query": {
                            "pages": [
                                {"revisions": [{"slots": {"main": {"content": WIKITEXT_FIXTURE}}}]}
                            ]
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "imageinfo": [
                                    {
                                        "url": "https://upload.wikimedia.org/x/En-uk-hello.ogg",
                                        "extmetadata": {
                                            "LicenseShortName": {"value": "CC BY 3.0 us"},
                                            "Artist": {"value": "<a href='#'>Speaker</a>"},
                                        },
                                    }
                                ]
                            }
                        ]
                    }
                },
            )

        fetcher = PronunciationAudioFetcher(
            client=_client(httpx.MockTransport(handler)), min_interval_seconds=0.0
        )
        clips = await fetcher.fetch_clips("hello", EN, variants=("uk", "us"))
        assert [c.variant for c in clips] == ["uk", "us"]  # preferred order first
        uk = clips[0]
        assert uk.license_short == "CC BY 3.0 us"
        assert uk.artist == "Speaker"  # HTML stripped, never raw markup
        await fetcher.close()


class _StubFetcher:
    """Counts network touches so cache-first semantics are observable."""

    def __init__(self) -> None:
        self.fetch_calls = 0
        self.download_calls = 0

    async def fetch_clips(
        self, headword: str, language: Language, *, variants: tuple[str, ...] | None = None
    ):
        self.fetch_calls += 1
        return (
            AudioClip(
                variant="uk",
                filename="en-uk-hello.ogg",
                url="https://upload.wikimedia.org/x/en-uk-hello.ogg",
                license_short="CC BY 3.0 us",
                artist=None,
            ),
            AudioClip(
                variant="us",
                filename="en-us-hello.ogg",
                url="https://upload.wikimedia.org/x/en-us-hello.ogg",
                license_short="Public domain",
                artist=None,
            ),
        )

    async def download(self, clip: AudioClip) -> bytes:
        self.download_calls += 1
        return b"OGGS"


class _Policy:
    enabled = True


class TestCoordinatorCacheSemantics:
    async def test_policy_off_returns_empty_without_network(self, tmp_path: Path) -> None:
        fetcher = _StubFetcher()
        store = AppStateRepository(tmp_path / "app.sqlite")
        coordinator = PronunciationCoordinator(
            fetcher=fetcher,  # type: ignore[arg-type]
            store=store,
            policy=_Policy(),  # type: ignore[arg-type]
            audio_dir=tmp_path / "audio",
        )
        _Policy.enabled = False
        try:
            assert await coordinator.pronunciations("hello", EN) == ()
        finally:
            _Policy.enabled = True
        assert fetcher.fetch_calls == 0

    async def test_audio_survives_history_and_favourite_clears(self, tmp_path: Path) -> None:
        # User requirement 2026-12-27: clearing history OR bookmarks must never
        # force a re-fetch — audio lives in its own table + files.
        fetcher = _StubFetcher()
        store = AppStateRepository(tmp_path / "app.sqlite")
        coordinator = PronunciationCoordinator(
            fetcher=fetcher,  # type: ignore[arg-type]
            store=store,
            policy=_Policy(),  # type: ignore[arg-type]
            audio_dir=tmp_path / "audio",
        )

        first = await coordinator.pronunciations("hello", EN)
        assert len(first) == 2
        assert all(c.local_path and Path(c.local_path).is_file() for c in first)
        assert fetcher.download_calls == 2

        # Replay from cache: zero network.
        second = await coordinator.pronunciations("hello", EN)
        assert [c.variant for c in second] == ["uk", "us"]
        assert fetcher.fetch_calls == 1
        assert fetcher.download_calls == 2

        # Clear history AND remove every favourite row: audio untouched.
        from vocabloom.domain.models import HistoryRecord

        await store.record_history(
            HistoryRecord(
                query="hello",
                title="hello",
                source_language=EN,
                target_language=Language.ZH_HANS,
                kind="lookup",
                status=LookupStatus.FOUND,
                result_json="{}",
            )
        )
        await store.add_favourite("hello", EN)
        await store.clear_history()
        for item in await store.list_favourites():
            await store.remove_favourite(item.headword, Language(item.language))

        third = await coordinator.pronunciations("hello", EN)
        assert [c.variant for c in third] == ["uk", "us"]
        assert all(c.local_path and Path(c.local_path).is_file() for c in third)
        # Still zero additional network traffic.
        assert fetcher.fetch_calls == 1
        assert fetcher.download_calls == 2
