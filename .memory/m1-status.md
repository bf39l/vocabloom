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
- [ ] Wire repository + managed llama-server provider into coordinator/UI
      lookup flow (incl. lemma fallback for inflected forms via
      `lookup_lemma_for`).
- [ ] Translation view, history/cache/favourites, offline cache rules (§12).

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

## Environment notes

- pytest emits DeprecationWarnings from **pytest-asyncio itself** on Python
  3.15 (`get_event_loop_policy`) — upstream issue, resolves with a library
  update; not our code.
- macOS BSD grep misparses some ERE bracket expressions (e.g. `[^]]`) — use
  Python for format archaeology, not shell grep counts.

## Next actions

1. Coordinator wiring: real `SqliteLexiconRepository` in bootstrap; lemma
   fallback when exact lookup misses an inflected English form; UI shows
   lexical results immediately (§8 flow) with provenance labels.
2. Managed llama-server lifecycle for the app (loopback bind, health checks,
   idle unload — plan §10) using `LlamaServerProvider` +
   `chat_template_kwargs={"enable_thinking": False}` (qwen3.5-4b profile).
3. Translation view + history/cache (§12 cache-key rules).

Related: [[m0-status]], [[decisions]], [[../plans/PLAN-V1.md]] §7, §8, §12, §13
