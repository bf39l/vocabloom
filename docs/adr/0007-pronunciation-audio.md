# ADR-0007: Pronunciation audio from Wiktionary/Commons, cached persistently

**Date:** 2026-12-27
**Status:** Accepted (user decision via structured question; UK+US variants requested)
**Amends:** docs/retrieval-sources.md (new registered source); plan §8 retrieval posture unchanged

## Decision

Word pronunciation audio comes from **English Wiktionary's `{{audio}}` templates**,
which link human recordings hosted on **Wikimedia Commons**. For each headword the
fetcher parses the wikitext, keeps one recording per accent variant (UK and US first),
resolves each file's direct URL + license short name + artist via the Commons
`imageinfo` API, downloads the bytes under a 2 MB cap, and stores them in a cache
**separate from history**: files under `user-data/audio/` plus an index table
(`audio_cache`, migration 008). "Clear history" never touches audio; immutable
artifacts need no TTL.

## Why this source (research record)

- **dictionaryapi.dev**: free JSON + mp3 URLs, but the audio is Google-hosted
  (`ssl.gstatic.com`) with undocumented redistribution rights — rejected pending terms.
- **Forvo**: registration-gated API with restrictive caching/redistribution terms — no-go.
- **Unofficial Google Translate TTS endpoints**: ToS violation — excluded outright.
- **Offline TTS (Piper)**: viable fallback if Commons audio proves unreliable; deferred.
- Wiktionary/Commons: per-file licenses are queryable and attributable (verified live:
  "Public domain", "CC BY 3.0 us" for hello's UK/US recordings), matching the app's
  share-alike lexical-pack posture and the §8 fixed-registry retrieval architecture.

## Constraints honoured

- **§8 opt-in**: audio fetching runs only under the existing `retrieval_enabled`
  consent; disabled by default, honest empty tuple when off or unconfigured.
- **Fixed registry**: two registered sources (wiktionary-en for wikitext, new
  wikimedia-commons-audio for file metadata/media); scheme+host validated at fetch time.
- **Bounded budgets**: same throttle/retry/size caps as evidence retrieval; audio cap 2 MB.
- **Provenance (§12)**: every cached clip stores source URL, license short name, artist
  and sha256; UI labels playback with the per-file license attribution.
- Wikitext templates are the only signal: words without `{{audio}}` entries yield an
  honest "no recording" state — never synthesized or substituted audio presented as human.

## Consequences

- New PySide6 QtMultimedia dependency surface (same wheel, no new package) for playback.
- Audio cache grows unbounded per unique word until a pruning policy is decided; V1
  accepts this (user-initiated words only) and records it here for M4 review.

## Related

docs/retrieval-sources.md §"Registered source: Wikimedia Commons audio", plan §8, §12


## Amendment 2026-12-27 (user decision): consent lives on the speaker button

Stage A coupled audio to the web-evidence opt-in (`retrieval_enabled`), which made
the feature invisible for users who never enabled web lookup (user report: "no
button" on a verified hit). User chose instead: the 🔊 Pronounce button appears on
every verified hit with NO network activity; the first click asks once ("Fetch
pronunciation recordings … from Wikimedia Commons?"), and Yes persists
`audio_enabled=1` in app settings. Decline ⇒ zero requests, zero persistence.
Audio consent is deliberately its own setting — not coupled to web-evidence
retrieval. The coordinator's policy gate remains as defense-in-depth.
