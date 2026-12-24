---
name: M0 status and next actions
description: Milestone M0 checklist state, verification results, deferred items and what to do next
type: checkpoint
---

# M0 — Foundation and feasibility (as of 2026-12-25)

## Checklist

- [x] uv project initialised (`pyproject.toml`, `uv.lock`, `.python-version`=3.15
      after user-directed bump from 3.13 on 2026-12-25; see [[decisions]]),
      hatchling src layout, README.md, AGENTS.md, LICENSE (MIT — user decision).
- [x] Pyright strict + Ruff configured; pytest CI workflow
      (`.github/workflows/ci.yml`, 3 OS × py3.15 matrix, Qt offscreen).
- [x] Domain types/interfaces scaffolded: `domain/{models,enums,errors,protocols,consistency}.py`,
      application `LookupCoordinator` + `PromptEngine`, composition root
      `bootstrap.py`, shipped doubles in `testing/fakes.py`.
- [x] Minimal PySide6 window (`ui/main_window.py`) + async worker bridge with
      cancellation and stale-result discarding (`ui/workers.py`).
- [x] llama.cpp feasibility: b13698 macos-arm64 binary downloaded to `tools/`
      (gitignored) and runs — see `docs/model-evaluation.md` for tag/hash/version.
- [x] Bilingual evaluation seed: 20 cases in `tests/evaluation/cases_seed.jsonl`
      with schema-validation tests; rubric + gates drafted in
      `docs/model-evaluation.md`.
- [x] **Benchmark candidate GGUF models — DONE (2026-12-25).** Official-only
      policy → 2 candidates benchmarked; both 100% schema compliance in
      json_schema mode with `enable_thinking=false`. Results + recommendation
      in `docs/model-evaluation.md`; raw data
      `docs/evaluation-results/m0-benchmark-20261224.json`.
      - qwen3.5-4b-q4km: p50 1682ms, RSS 6.5GB, richer output, knows
        "enshittification"; flags: empty-shell sense on invented word,
        silent typo correction (resilientt→resilient).
      - qwen3-4b-q4km: p50 1229ms, RSS 4.0GB, strict honest empties on all
        unknowns; sparser output.
      - User confirmed 2026-12-25: qwen3.5-4b-q4km PRIMARY, qwen3-4b-q4km
        low-memory fallback (see [[decisions]] for conditions).

## Verification results (all run locally on Python 3.15.3, 2026-12-25)

- `uv run ruff check .` → clean
- `uv run ruff format --check .` → 31 files formatted
- `uv run pyright` (strict) → 0 errors
- `uv run pytest -q` → **51 passed** (unit + UI offscreen + eval-case schema)

## Exit criteria status

Both met: typed skeleton passes tests (62); two official local models generate
valid bounded structured bilingual output via llama-server b13698 without LM
Studio (100% first-attempt schema compliance, measured).

## Next actions

1. ~~User decision: shipping model~~ — DONE 2026-12-25 (qwen3.5-4b primary).
2. Commit benchmark batch — in progress with this update.
3. M0 follow-ups (non-blocking): CPU-only + cold-start measurements, TTFT,
   human-rated bilingual quality pass on seed cases.
4. M1: lexical ingestion (CC-CEDICT/ECDICT rights verification first), SQLite
   migrations, wire LlamaServerProvider into managed lifecycle, translation
   view, history/cache.

## Environment notes

- macOS 27.2 arm64 (M5 Max class dev machine per plan), uv 0.11.15 at
  `~/.local/bin/uv` (stale catalog: only knows 3.15 beta — see [[decisions]]);
  project python is Homebrew 3.15.3 discovered by uv; never invoke bare system
  python directly, always `uv run`.
- Qt tests require `QT_QPA_PLATFORM=offscreen` (set in `tests/conftest.py`).

Related: [[decisions]], [[../plans/PLAN-V1.md]] §13, §16
