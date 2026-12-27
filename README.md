# Vocabloom

Offline-first English–Chinese dictionary and learning application with a managed
local LLM. Working title; see `plans/PLAN-V1.md` for the full V1 specification.

**Status: M0 (foundation scaffold).** The typed domain/application skeleton,
fake provider and minimal PySide6 window exist and are tested. Lexical data
ingestion (M1), the managed llama-server runtime (M1/M3) and controlled online
retrieval (M2) are not implemented yet — lookups in the default build honestly
report "not found" until then.

## Features at M0

- Typed, immutable domain models with strict validation and provenance rules
  (plan §6): results carry evidence kind, source IDs and honest statuses;
  model output can never fabricate verified sources.
- Lookup coordinator state machine: lexical-first, optional local AI
  enrichment, consistency-checked results (plan §8 skeleton).
- Dedicated async worker thread with typed requests, cancellation of
  superseded lookups and stale-result discarding (plan §11 skeleton).
- Minimal PySide6 window (search + direction selector + result view).

## Development setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.15 — uv resolves the
version from `.python-version` using either a uv-managed or system install.

```bash
uv sync --all-groups          # create venv + install pinned deps
uv run ruff check .           # lint
uv run ruff format --check .  # format check
uv run pyright                # strict type check
uv run pytest                 # tests (Qt runs offscreen)
```

Run the demo UI (in-memory fixtures, no model or real data):

```bash
uv run vocabloom --demo
```

(`uv run python -m ai_dictionary` also works — the import package keeps its
historical name per ADR-0004; `vocabloom` is the user-facing entry point.)

## Project layout

```text
plans/PLAN-V1.md          V1 specification (authoritative)
src/ai_dictionary/
  domain/                 typed models, enums, errors, protocols, invariants
  application/            lookup coordinator, prompt engine
  infrastructure/         (M1+: inference sidecar, lexicon DB, retrieval)
  ui/                     PySide6 window + async worker bridge
  testing/                shipped test/demo doubles (clearly labelled fixtures)
  resources/prompts/      versioned prompt templates (plan §9)
tests/                    unit / UI / evaluation-seed tests
docs/                     architecture, model evaluation, data licenses
scripts/                  (M1+: lexicon build, model evaluation, packaging)
```

## License

MIT — see `LICENSE`. Bundled models and lexical datasets will carry their own
licenses and attribution notices (`docs/data-licenses.md`); nothing is shipped
with them until provenance and redistribution rights are verified.
