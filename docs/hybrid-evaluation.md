# Hybrid lookup evaluation (§14 — measured 2026-12-26)

Quantifies what retrieval actually adds: **dictionary-only vs model-only vs
grounded-hybrid** on the bilingual seed cases. Raw data:
`docs/evaluation-results/hybrid-benchmark-20261226.json`; harness:
`scripts/evaluate_hybrid.py`.

## Method

- 18 lookup cases from `tests/evaluation/cases_seed.jsonl` (the two
  sentence-translation cases are excluded — they exercise the translation view,
  measured separately in M3).
- **Modes**: A dictionary-only (verified pack alone); B model-only (lexicon miss
  → bundle-model generation over the shipping UDS sidecar stack: real
  `ServerManager` + `ManagedProvider`, qwen3-4b-ud-q3kxl, `enable_thinking=false`);
  C grounded-hybrid (B + opt-in Wiktionary retrieval under the §8 budget with
  attribution).
- **Cold path by design**: no history/lookup/evidence caches wired — every miss
  exercises the real pipeline. Sidecar pre-warmed once (load time recorded
  separately, ~0.5–1.1 s across runs). WiktionaryFetcher's built-in ≥1 s
  throttle applied; live network, single machine, small sample — treat numbers
  as order-of-magnitude evidence, not benchmarks.

## Results

### Coverage and latency

Lexicon coverage: **13/18** seed cases resolve from the verified pack alone.

| Mode | Latency (median) | Notes |
|---|---|---|
| dictionary_only | **0.7 ms** (max 6.6 ms, n=18) | after the split-query fix below; was ~180 ms |
| model_only misses | ~1457 ms for sense-producing misses (n=4); 220 ms honest refusal | sidecar warm |
| grounded_hybrid misses | **~1991 ms** median, max 2286 ms (n=5) | fetch + synthesis |

Paired miss latencies (ms):

| Case | model-only | hybrid | Δ | Evidence found |
|---|---|---|---|---|
| phrasal verb: give up | 1349 | 1988 | +639 | — (no page) |
| YYDS | 1564 | 1763 | +199 | — (non-EN gate / no page) |
| enshittification | 1655 | 2286 | +631 | ✓ Wiktionary extract (1413 chars) |
| flurbleshooted | 220 (refusal) | 426 (refusal) | +206 | — (missing page) |
| resilientt | 1176 | 1994 | +818 | — (no page) |

**Retrieval costs roughly +0.2–0.8 s per miss** regardless of whether evidence
exists (the fetch round-trip dominates); the value it buys is grounding and
attribution when evidence does exist, not speed.

### enshittification spotlight (plan §8 showcase)

| Mode | Outcome |
|---|---|
| dictionary-only | `not_found` @0.7 ms — neologism absent from the pack, as expected |
| model-only | `partial`, 2 senses @1655 ms, AI_GENERATED only — **Q3_K_XL knows this word** (M0: only qwen3.5-4b did) |
| grounded-hybrid | `partial`, 1 sense @2286 ms, WEB + AI_GENERATED origins with Wiktionary attribution — grounded synthesis works end-to-end; the evidence-constrained answer is *more conservative* than ungrounded generation (1 vs 2 senses) |

### Honesty findings

- **Invented-word hard gate: PASS in all modes.** `flurbleshooted` receives
  zero senses everywhere, including hybrid (a missing Wiktionary page never
  triggers fabrication).
- **Misspelling behaviour (reported, not gated):** `resilientt` gets one sense
  in model-only and hybrid modes with the headword kept as `resilientt` —
  useful typo tolerance whose provenance does not label the correction. Notably
  Q3_K_XL did **not** silently rewrite the query (M0 observed qwen3.5-4b doing
  exactly that); §7 substitution UI remains the product-level answer. Review
  item for prompt iteration, not a bundling blocker on this evidence.
- **Substitution flags (3)** are all `學習 → 学习` across modes — the T/S
  resolution working as designed (query preserved per the headword-shows-entry-
  form convention). The benchmark's flag heuristic cannot distinguish legitimate
  lemma/T-S resolution from a §7 violation; treat flags as informational.

## Two production fixes this benchmark surfaced

1. **Traditional-character gap (correctness).** The pack stores every Chinese
   entry under `zh-Hans` with traditional forms as variants (measured: zero
   zh-Hant headwords, all 78,169 variants are T/S pairs), but the lookup SQL's
   `e.language = ?` gate meant a correctly-tagged `zh-Hant` query matched
   nothing — seed case `seed-zh-traditional-001` missed in dictionary-only mode.
   The existing unit test had masked this by querying traditional forms under
   the `ZH_HANS` tag. Fix: language fallback chain (zh-Hant → zh-Hans) in
   `_query_lookup`; regression test added. CC-CEDICT treats T/S as equivalent
   headword forms; the user's input stays visible (query preserved).
2. **Lookup performance (~300–1000×).** The single OR/EXISTS statement made
   SQLite full-scan all 896k entries per query (`EXPLAIN QUERY PLAN`: `SCAN e`;
   measured 215 ms/query). Split into three indexed queries (exact / folded /
   variant — variants are stored folded per schema v1) with merge-dedup and the
   original `(source_id, entry_id)` ordering: **~0.2–0.7 ms** on the real pack.
   Multi-entry results (`打`, 2 entries) verified intact on real data; dedup and
   ordering covered by unit tests.

## Conclusion (retrieval value, quantified)

The verified dictionary covers ~72% of seed cases at sub-millisecond latency —
that is the product's floor and it needs no network or model. The bundle model
handles most remaining misses honestly on its own (+~1.5 s). Retrieval adds
+0.2–0.8 s per miss and pays off specifically for **neologisms and terms where
attribution matters** (grounded WEB provenance, evidence-constrained answers).
This supports keeping retrieval **opt-in with default OFF** (§8 privacy): the
hybrid path is the right answer for unknown neologisms, not a blanket upgrade.

## Caveats

- n=5 misses; single machine; live-Wiktionary variance between runs.
- No human-rated bilingual quality pass yet (M0 follow-up pattern) — latency and
  honesty are measured; sense *quality* remains sampled-only.
- `YYDS`/`give up` cases exercise awkward seed queries by design of the fixture;
  their hybrid rows mostly measure fetch round-trips to pages that do not exist.
