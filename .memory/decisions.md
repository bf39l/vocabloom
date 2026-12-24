---
name: Project decisions
description: Key architectural and tooling decisions for the AI Dictionary repo, with rationale
type: decision-log
---

# Decisions

## License: MIT (user-approved 2026-12-25)

**Why:** User chose MIT over Apache-2.0/deferral when asked during M0 setup.
Maximally permissive alongside PySide6 (LGPL) and future bundled GGUF models /
lexical datasets, which keep their own licenses.

**How to apply:** `LICENSE` is MIT; pyproject declares `license = "MIT"`. Bundled
model/dataset artifacts must still carry their own license notices — see
`docs/data-licenses.md`; the app license does not cover them.

## Python 3.15 (latest stable) pinned via uv `.python-version`

**Why:** User directed "use latest python version" (2026-12-25), superseding the
original plan §3 target of 3.13. Verified feasible: full dependency stack
(pydantic, PySide6 6.12.1, pytest-qt, …) installs and resolves on 3.15.3;
stable CPython 3.15.3 standalone builds exist upstream in python-build-standalone
(release 20261215) for macOS/Windows/Linux.

**Gotcha:** local uv 0.11.15 ships a stale catalog that only knows 3.15.0b1 —
`uv python install 3.15` fetches the BETA. Locally this is fine: uv discovers
Homebrew's stable 3.15.3 for `.python-version=3.15`. CI relies on setup-uv
installing a *current* uv (unpinned) whose catalog has stable 3.15.

**How to apply:** Always `uv run`/`uv sync`; never invoke bare system python.
Do not raise to a newer minor without verifying dependency wheels + standalone
build availability on all target platforms first. Optional follow-up (needs user
approval — touches user-level tooling): update local uv so managed installs also
carry stable 3.15.

## Build backend: hatchling (src layout)

**Why:** Stable, well-understood; wheel packages `src/ai_dictionary`. Resources
under the package ship automatically via importlib.resources.

## Ruff: ambiguous-Unicode rules disabled project-wide

**Why:** RUF001/RUF002/RUF003 flag IPA phonetic symbols and CJK punctuation as
"confusable" — core content for a dictionary app, not typos. Documented in
pyproject.toml next to the ignore list.

## Pyright: inline file-scoped pragmas over config overrides

**Why:** `[[tool.pyright.override]]` with `include = ["tests"]` did not suppress
reportPrivateUsage in pyright 1.1.414 (verified empirically). UI smoke tests use
a documented `# pyright: reportPrivateUsage=false` pragma scoped to the single
test file instead.

**How to apply:** Prefer inline pragmas with an explanatory comment for narrow
exceptions; keep global strict mode untouched.

## Worker bridge pattern (plan §11)

**Why:** One QThread owning one asyncio loop; all mutable worker state lives on
that loop, UI thread only schedules via `call_soon_threadsafe` — no locks.
Superseded requests are cancelled and stale results discarded by request ID.
Provider errors are handled inside the coordinator (honest NOT_FOUND), so the
worker's `failed` signal is reserved for exceptions escaping the coordinator
(e.g. InvalidQueryError).

**How to apply:** M1 translation/history workers follow the same pattern; never
mutate widgets off the UI thread.

## Demo/test data labelling

**Why:** Plan §7/§16 forbid presenting fixtures as dictionary content. All demo
entries use `source_id="demo-fixture"` and live in `src/ai_dictionary/testing/`.

**How to apply:** Real lexical ingestion (M1) must keep provenance fields
assigned at import time; models never supply them.

Related: [[m0-status]], [[../plans/PLAN-V1.md]] §3, §6, §7, §11, §16
