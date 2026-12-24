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
- [ ] Translation view, history/cache/favourites, offline cache rules (§12).
- [ ] Managed llama-server lifecycle for the app (plan §10): loopback bind,
      health checks, idle unload, state machine.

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

## Environment notes

- pytest emits DeprecationWarnings from **pytest-asyncio itself** on Python
  3.15 (`get_event_loop_policy`) — upstream issue, resolves with a library
  update; not our code.
- macOS BSD grep misparses some ERE bracket expressions (e.g. `[^]]`) — use
  Python for format archaeology, not shell grep counts.

## Next actions

1. Managed llama-server lifecycle for the app (plan §10): process manager with
   state machine (UNINSTALLED/READY/STARTING/RUNNING/STOPPING/ERROR), loopback
   bind + free-port selection, health checks, idle unload (~5 min), crash
   recovery; wire into bootstrap/UI so enrichment works without manual
   `--server-url`. Use `LlamaServerProvider` +
   `chat_template_kwargs={"enable_thinking": False}` (qwen3.5-4b profile).
2. Translation view + history/cache (§12 cache-key rules) + favourites.
3. UI provenance labels for lexical vs AI results (§8/§11 status display).

Related: [[m0-status]], [[decisions]], [[../plans/PLAN-V1.md]] §7, §8, §12, §13
