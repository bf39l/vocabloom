---
name: M2 status and next actions
description: Milestone M2 retrieval state — V1 Wiktionary fetcher, grounded synthesis, opt-in privacy done; what remains
type: checkpoint
---

# M2 — Controlled retrieval (as of 2026-12-25)

## Checklist

- [x] **Fixed source registry + bounded WiktionaryFetcher** (§8): MediaWiki
      action API `prop=extracts&explaintext=1` (plain text — no HTML parsing,
      scripts excluded by construction); live-validated response shapes against
      production ("enshittification" 1,413-char extract; missing-page marker);
      stable UA enforced per-request (survives injected clients); redirects
      rejected; 512 KB cap; bounded retries (≤2, backoff); ≥1 s throttle;
      non-EN gate. Obligations: docs/retrieval-sources.md.
- [x] **Web cache** (`migrations_app/002_web_cache.sql`): TTL + provenance;
      negative entries short-TTL (§12 — never permanently suppress new words);
      only completed successful fetches cached (failures/cancellations never).
- [x] **Grounded synthesis flow** in LookupCoordinator: lexicon miss → opt-in
      retrieval under a 15 s wall-clock budget → `dictionary/grounded_v1.txt`
      prompt with delimited untrusted evidence → PARTIAL result with WEB +
      AI_GENERATED origins and attribution caveat (title/link/date/license).
      Distinct §12 task key `lookup_grounded` + CacheKind.GROUNDED so grounded
      results never replay as plain AI-only. UI provenance label:
      "Web-sourced — AI explanation" (WEB takes precedence over AI_GENERATED).
- [x] **Privacy default OFF** (§8): RetrievalPolicy seeded from persisted
      consent (`retrieval_enabled` in app.sqlite); Sources & privacy tab toggle;
      policy mutated on the worker loop only (bridge rule); no fetcher without
      user-state storage (consent can't persist → retrieval unavailable).
- [x] **Tests**: 18 retrieval unit tests (httpx MockTransport — CI never hits
      the network) + UI toggle persistence test; suite 162 green. Bug caught by
      the cache-hit test: `_gather_evidence` used `model_validate_json` on
      already-parsed dicts — would have crashed every cached-evidence replay.

## Verified findings

- MediaWiki action API shape (live, 2026-12-25): positive → `query.pages[0]`
  with `title` + plain-text `extract` (section headings preserved as text);
  missing page → `pages[0].missing: true`. `formatversion=2` gives bare dicts.
- httpx MockTransport works with the fetcher's streaming read path
  (`client.stream` + `aiter_bytes`) — size cap testable without a server.

- [x] **§14 hybrid comparison benchmark** (2026-12-26): 3 modes × 18 seed
      lookup cases on the shipping stack (real UDS sidecar + live throttled
      Wiktionary, cold path by design). Results: docs/hybrid-evaluation.md +
      evaluation-results/hybrid-benchmark-20261226.json. Coverage 13/18;
      dictionary-only 0.7 ms median; retrieval adds +0.2–0.8 s per miss and
      pays off for neologisms w/ attribution (enshittification: grounded WEB+
      AI origins, more conservative than ungrounded). Invented-word hard gate
      PASS all modes; resilientt typo-tolerance reported as §7 review item
      (Q3_K_XL does NOT silently rewrite queries — unlike qwen3.5-4b in M0).
      **Surfaced + fixed two production defects** (see [[decisions]]):
      zh-Hant lookup gap and 215 ms full-scan lookup query.

## Next actions

1. ~~§14 hybrid comparison benchmark~~ — DONE 2026-12-26 (above).
2. M3 retrieval UX polish: explicit per-lookup consent option, user-selected
   web-lookup trigger, "web-sourced" display refinement (§11 Sources view).
3. Second-source evaluation only after reliability + permissions testing (§8).
4. Wiktionary terms-of-use review before redistribution beyond
   cache-with-attribution (docs/data-licenses.md row updated accordingly).

Related: [[m1-status]], [[decisions]], [[../plans/PLAN-V1.md]] §8, §12, §14
