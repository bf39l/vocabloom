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
- [ ] **Benchmark candidate GGUF models — DEFERRED pending user approval**
      (multi-GB downloads of Qwen3.5-4B/2B, Qwen3-4B-Instruct-2507, Qwen3-4B).

## Verification results (all run locally on Python 3.15.3, 2026-12-25)

- `uv run ruff check .` → clean
- `uv run ruff format --check .` → 31 files formatted
- `uv run pyright` (strict) → 0 errors
- `uv run pytest -q` → **51 passed** (unit + UI offscreen + eval-case schema)

## Exit criteria status

"Typed skeleton passes tests" — met. "One working local model generates valid
bounded structured bilingual output without LM Studio" — blocked on the deferred
model benchmark/download approval.

## Next actions

1. Ask user to approve GGUF downloads, then run candidate benchmarks and record
   winner/revision/hash/flags/license in `docs/model-evaluation.md` (M0 exit).
2. User may want an initial git commit — repo initialised on branch `main`,
   working tree intentionally left uncommitted for review.
3. M1: lexical ingestion (CC-CEDICT/ECDICT rights verification first), SQLite
   migrations, managed llama-server provider, translation view, history/cache.

## Environment notes

- macOS 27.2 arm64 (M5 Max class dev machine per plan), uv 0.11.15 at
  `~/.local/bin/uv` (stale catalog: only knows 3.15 beta — see [[decisions]]);
  project python is Homebrew 3.15.3 discovered by uv; never invoke bare system
  python directly, always `uv run`.
- Qt tests require `QT_QPA_PLATFORM=offscreen` (set in `tests/conftest.py`).

Related: [[decisions]], [[../plans/PLAN-V1.md]] §13, §16
