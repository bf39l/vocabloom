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

## Implemented at M0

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

- M1: SQLite lexical ingestion/migrations/query normalization; managed
  llama-server provider; translation view; history/cache/favourites.
- M2: lookup coordinator retrieval policy, Wiktionary evidence fetcher, consent
  flow, grounded synthesis with validated evidence IDs.
- M3: model download/verification/lifecycle UI; offline installer packaging.
- M4: cross-platform release, license audit, troubleshooting docs.
