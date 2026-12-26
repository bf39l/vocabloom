---
name: M1 status and next actions
description: Milestone M1 checklist state — rights verification, ingestion pipeline done; what remains
type: checkpoint
---

# M1 — First usable local dictionary (as of 2026-12-25)

## Checklist

- [x] **Lexical data rights verification** (plan §7 gate): CC-CEDICT verified
      CC BY-SA 4.0 (share-alike extends to derived data → separate pack
      artifact); ECDICT user-approved for inclusion with attribution + caveat;
      Wiktionary stays M2-retrieval-only. Evidence: `docs/data-licenses.md`.
- [x] **Source artifacts pinned & checksummed** in gitignored `data/`:
      CC-CEDICT txt sha256 `73abb1a8…` (125,640 lines); ECDICT CSV @ commit
      `39cfb967…` sha256 `d1ecbdf9…` (770,611 rows). Build re-verifies hashes.
- [x] **Ingestion pipeline**: schema v1 migration (`entries`,
      `headword_variants`, `inflections`, `schema_version`), CC-CEDICT parser,
      ECDICT importer (exchange codes p/d/i/3/r/t/s + lemma code 0),
      normalization (NFC+casefold fold keys), `SqliteLexiconRepository`
      (exact→folded→variant; `lookup_lemma_for`), `scripts/build_lexicon.py`.
      Real build: **896,251 entries, 79,141 inflections, 78,169 variants,
      0 rejected, ~7s** → `data/lexicon.sqlite` (240 MB dev build).
- [x] Domain adjustment: `ipa_uk`/`ipa_us` consolidated to single `ipa` —
      sources publish one phonetic representation; never fabricate dialect
      splits (plan §7).
- [~] **Coordinator/UI wiring — repository side DONE.** Lemma fallback in
      `LookupCoordinator.lookup` (exact → lemma re-lookup for EN inflected
      forms; headword shows lemma, query keeps input); `__main__` wires
      `SqliteLexiconRepository(data/lexicon.sqlite)` by default with
      `--lexicon` override and `--server-url` for manual AI enrichment
      (enable_thinking=False). Managed llama-server lifecycle still TODO.
- [x] **Managed llama-server lifecycle** (plan §10) — UDS variant per user
      decision 2026-12-25 (no TCP port; see [[decisions]]): `ServerManager`
      state machine + idle unload + crash→ERROR→explicit retry + stale-socket
      orphan recovery + per-launch key via 0600 file (never argv);
      `ManagedProvider` with credential-rotation client rebuild; graceful app
      exit via worker close hook. Validated against real b13698 over UDS;
      18 unit tests use injected fakes — CI never launches binaries/ports.
- [x] **Persistence + translation backend** (§11/§12): app.sqlite in a
      separate migration package (`migrations_app/`) — settings/history/
      favourites/lookup+translation caches; per-op connections, short txns.
      §12 cache keys (sha256 over query+direction+task+model fingerprint+
      prompt/schema/dataset versions) via `application/cache.py`; only
      completed successes stored; history toggle honoured; cache replays not
      re-recorded. TranslationCoordinator + versioned templates +
      AI_GENERATED provenance; honest never-cached failures. Coordinator
      records lookup history + caches model results (`cached=True` replay).
      Smoke-verified end-to-end on real lexicon (135 tests green).
- [x] **Qt views** (M1 COMPLETE): tabbed Dictionary | Translate | History &
      favourites window; provenance labels (verified lexical / AI-generated—
      unverified / no result + cached marker, §11); copy buttons; favourite
      add/remove; history reopen/delete/clear + storage toggle; cancel wiring.
      143 tests green incl. 9 UI tests (offscreen Qt, real app.sqlite on
      tmp_path, shipped fakes — no model/network).
- **Worker-bridge race found & fixed (2026-12-25):** the initial
      `refresh_app_state()` yields at its first `to_thread` hop; a slow stale
      read could emit AFTER a later refresh and overwrite populated lists with
      empty ones (caught via flaky UI tests — emissions observed as 1-item then
      0-item). Fix: all app-state ops serialised under one asyncio.Lock on the
      worker loop → each op reads+emits in scheduling order. Rule for future
      bridge work: any async state read that emits to the UI must be ordered
      against later mutations.

## Verified findings (data formats)

- **ECDICT encodes sense breaks as LITERAL `\n` text** (backslash-n), not real
  newlines, inside quoted CSV fields — importer normalises via
  `unescape_senses`; regression-tested. Caught by smoke query on real data.
- CC-CEDICT pinned file is 100% regular: `TRAD SIMP [pinyin] /def1/def2/`
  (all 125,640 lines match); pinyin ALWAYS bracketed; definitions may contain
  brackets/pinyin themselves; 44,702 lines have multi-sense `/`-separated
  blobs. Semicolons are punctuation WITHIN one definition — only `/` splits.
- ECDICT `exchange` format per upstream README: `code:form/…`; codes
  p/d/i/3/r/t/s = inflected forms of this headword, `0` = lemma, `1` unused.
- **Data-limit evidence (measured on pinned data, 2026-12-25):** ECDICT
  definition_en max 12,343 chars ("Sex Story"; 1,312 entries >500); up to 16
  senses/entry ("incitative"); ipa max 62; CC-CEDICT uncapped def join max
  675 ("训读"); max entries per (fold,language) = 8. Domain limits set from
  this: definition_en 16,384 / meaning_zh 32 items / ipa 128 on the curated
  record+display layer; **model-facing DTOs stay strict** (500/8 — prompt
  contract). Build no longer truncates joins (old [:500]/[:2000] caps lost
  real data).
- Inflected forms stored FOLDED in `inflections` (SQLite lacks Unicode
  casefold collation); repository folds query input to match.
- **UDS runtime validated against pinned b13698** (2026-12-25): `--host <sock>`
  works; httpx `AsyncHTTPTransport(uds=...)` is first-class; `/health` is
  auth-exempt, other endpoints 401 without key. llama-cpp-python rejected:
  zero cp315 wheels (PyPI verified), no official bindings.
- Coordinator: lexical hits return immediately (model only consulted for
  unknown terms) — engine start latency never blocks ordinary lookups (§8).

## Environment notes

- pytest emits DeprecationWarnings from **pytest-asyncio itself** on Python
  3.15 (`get_event_loop_policy`) — upstream issue, resolves with a library
  update; not our code.
- macOS BSD grep misparses some ERE bracket expressions (e.g. `[^]]`) — use
  Python for format archaeology, not shell grep counts.

## Next actions (M1 complete → M2/M3)

1. **M2 retrieval** (plan §9/§14): EvidenceFetcher for registered dictionary
   sources with fixed URL registry, web-cache TTL + provenance (§12),
   grounded-vs-AI-only distinction in results; Wiktionary terms review first.
2. **M3 delivery**: first-run model downloader (DOWNLOADING state reserved in
   ServerState), signed manifests, settings module replacing dev-path
   resolution + dataset_version stamping (currently "dev-20261225" placeholder
   in __main__), release packaging of the CC BY-SA lexical pack.
3. Polish backlog: ~~dark/light theme~~ DONE 2026-12-26 (Settings → Appearance:
   System/Light/Dark, explicit palettes both forced so the choice beats macOS
   OS-following; system mode tracks styleHints().colorSchemeChanged live;
   persisted via worker bridge; +4 UI tests), keyboard nav/IME audit (§11),
   human-rated bilingual quality pass on seed cases (M0 follow-up).

Related: [[m0-status]], [[decisions]], [[../plans/PLAN-V1.md]] §7, §8, §12, §13
