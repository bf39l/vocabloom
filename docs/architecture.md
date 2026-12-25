# Architecture

Status: M0 scaffold. Authoritative specification: `plans/PLAN-V1.md` §5–§12.
This document records what is actually implemented and how it maps to the plan.

## Layering (plan §5)

Dependencies point inward: `domain` ← `application` ← (`ui`, `infrastructure`).

- `src/ai_dictionary/domain/` — typed models (`models.py`), enums, specific
  errors, provider protocols (`protocols.py`) and result invariants
  (`consistency.py`). No Qt, no infrastructure imports.
- `src/ai_dictionary/application/` — `LookupCoordinator` (deterministic state
  machine skeleton, plan §8) and `PromptEngine` (versioned templates under
  `resources/prompts`, plan §9).
- `src/ai_dictionary/ui/` — PySide6 window plus `LookupWorker`: a dedicated
  QThread owning one asyncio loop; typed requests, cancellation of superseded
  lookups, stale-result discarding by request ID (plan §11).
- `src/ai_dictionary/bootstrap.py` — composition root; injects adapters.
- `src/ai_dictionary/testing/` — shipped doubles for tests/demo only.
- `src/ai_dictionary/infrastructure/storage/` — SQLite connection helpers and
  explicit versioned SQL migrations (`migrations/NNN_*.sql`, tracked in
  `schema_version`; plan §12).
- `src/ai_dictionary/infrastructure/lexicon/` — normalization (NFC + casefold
  fold keys), source parsers (`importers.py`: CC-CEDICT line format, ECDICT CSV
  incl. literal-`\n` sense encoding and `exchange` inflection codes), and
  `SqliteLexiconRepository` (read-only per-query connections via
  `asyncio.to_thread`; exact → folded → variant lookup order; lemma mapping).
- `scripts/build_lexicon.py` — pinned-hash verification → migrations → batched
  import with provenance stamps (`source_id`, deterministic entry IDs) → stats.
  Dev build: ~896k entries (125,640 CC-CEDICT + 770,611 ECDICT), 0 rejected.
- `src/ai_dictionary/infrastructure/storage/app_state.py` +
  `migrations_app/` — **app.sqlite** (plan §12): settings, history,
  favourites, lookup/translation caches in a SEPARATE database from the
  immutable lexicon pack (own migration package + version lineage). Per-
  operation connections (threads never share one); short transactions only.
  §12 rules encoded: only completed successful results are stored; history
  honours the user toggle; cache keys = sha256 over query normalization +
  direction + task + model fingerprint + prompt version + schema version +
  dataset version (`application/cache.py`) — any component bump invalidates.
- `src/ai_dictionary/application/translation.py` — TranslationCoordinator:
  structured-output sentence translation with offline caching, honest
  never-cached failures, AI_GENERATED provenance labelling (§12), and history
  recording on validated success only. Versioned prompt templates under
  `resources/prompts/translation/`; `PROMPT_VERSION` feeds cache keys.
- Coordinator wiring: lookups record history (FOUND/PARTIAL, never replays);
  model-generated results are cached under the full §12 key and replayed with
  `cached=True`. Bootstrap composes both coordinators + app-state adapters.
- `src/ai_dictionary/infrastructure/runtime/` — managed llama-server lifecycle
  (plan §10): `ServerManager` state machine (UNINSTALLED/READY/STARTING/
  RUNNING/STOPPING/ERROR; DOWNLOADING reserved for M3) serving on a **UNIX
  domain socket** — no TCP port bound anywhere (user decision 2026-12-25;
  validated against pinned b13698: health, 401-without-key, generation).
  Per-launch random API key via `--api-key-file` (0600), never argv; stale
  socket cleanup for orphan recovery; idle unload (~5 min) with explicit
  `retry()` from ERROR (no restart thrash). Spawn/probe/clock are injectable —
  unit tests cover every transition without launching binaries or binding
  sockets. `ManagedProvider` bridges the LLMProvider protocol, rebuilding its
  client when the credential rotates after an idle restart.

## Implemented at M0 + M1 (ingestion)

- Strict immutable Pydantic domain models with bounded fields; model-facing DTOs
  (`ModelLookupDraft`) are separate from stored results (`LookupResult`).
- Semantic consistency checks: FOUND requires a core meaning; NOT_FOUND cannot
  present senses/examples; PARTIAL without senses requires a caveat.
- Lookup flow: normalize (trim + NFC) → exact lexical match → optional local AI
  enrichment → honest NOT_FOUND with caveat when nothing is verified. Provider
  failures degrade to NOT_FOUND, never fabricated content.
- Worker bridge with queued signals across threads; no widget mutation off the
  UI thread.

## Not yet implemented (by milestone)

- `src/ai_dictionary/ui/main_window.py` — **M1 views complete**: tabbed
  Dictionary | Translate | History & favourites window. Provenance is always
  displayed (§11): verified local lexical data / AI-generated—unverified /
  web-sourced (M2) / no result, with cached-replay markers; copy buttons;
  favourite add/remove; history reopen/delete/clear + storage toggle.
  All SQLite I/O and coordination run on the worker loop; app-state ops are
  serialised under one lock so a slow earlier read can never emit stale state
  over newer results (race caught by flaky UI tests, fixed 2026-12-25).
- `src/ai_dictionary/infrastructure/retrieval/` — **M2 bounded retrieval**
  (plan §8): fixed source registry + WiktionaryFetcher on the MediaWiki action
  API (`prop=extracts&explaintext` — plain text, no HTML parsing). Stable UA
  enforced per request; redirects rejected; response size capped; bounded
  retries with backoff; throttling; non-English terms skipped. Live-validated
  against production 2026-12-25; obligations in docs/retrieval-sources.md.
- `src/ai_dictionary/application/retrieval.py` — RetrievalPolicy (default OFF,
  explicit opt-in persisted as consent) + evidence-cache keys. Web cache lives
  in app.sqlite (`migrations_app/002`) with TTLs: positive 7 d, negative 24 h
  (§12 — negatives never permanently suppress new words).
- Grounded synthesis flow (coordinator): lexicon miss → opt-in retrieval →
  `dictionary/grounded_v1.txt` prompt with delimited untrusted evidence →
  PARTIAL result carrying WEB + AI_GENERATED origins and an attribution caveat
  (title/link/date/license). Distinct §12 task key (`lookup_grounded`) and
  CacheKind.GROUNDED so grounded results never replay as plain AI-only.
- M2: lookup coordinator retrieval policy, Wiktionary evidence fetcher, consent
  flow, grounded synthesis with validated evidence IDs.
- M3: model download/verification/lifecycle UI; offline installer packaging.
- M4: cross-platform release, license audit, troubleshooting docs.
