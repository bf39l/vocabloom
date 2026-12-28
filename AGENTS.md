# AGENTS.md — Vocabloom repository guide

Authoritative specification: `plans/PLAN-V1.md`. Project memory: `.memory/`
(local-only, gitignored — never shipped in the public repo).

## Commit attribution

Commits created by the pi agent in this repository carry two trailers, appended as a
trailer block at the end of the commit message body:

```text
Co-authored-by: pi <noreply@pi.dev>
Agent-Model: local/qwen4-35b-a3b
```

User decision 2026-12-28 (mirrors the community convention surveyed on GitHub: fixed
service identity for the co-author graph, exact model in a separate trailer). Human-only
commits carry no trailers; never rewrite history to add them retroactively.

## Verification commands (run before reporting done)

```bash
uv sync --all-groups
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
```

Do not claim success without actually running these. Qt tests run headless via
`QT_QPA_PLATFORM=offscreen` (set in `tests/conftest.py`).

## Hard rules from the plan (§16) and this repo's conventions

- Implement one milestone at a time; do not pull M2+ work into earlier milestones.
- Do not install or modify system-wide software, alter LM Studio settings/models,
  contact Anki, or add paid/cloud dependencies without explicit approval.
- Never invent checksums, model revisions, dataset provenance or source IDs.
  Placeholders in release manifests are forbidden; "unknown" is an honest value.
- Demo/test data must be clearly labelled (`source_id="demo-fixture"`); never
  present fixtures as dictionary content.
- Domain/application code: complete annotations, no `Any`, no raw dicts across
  boundaries, Pydantic strict + `extra="forbid"` + frozen models (plan §6).
- Provenance is assigned by the application after validation; model output may
  never supply URLs, license labels or verified-source claims.
- Keep changes reviewable; separate unrelated refactors. Prefer pinned deps and
  reproducible uv commands.

## Architecture in one paragraph

Modular monolith, dependencies point inward: `domain` ← `application` ←
(`ui`, `infrastructure`). The UI never talks to llama-server or the network
directly; a composition root (`bootstrap.py`) injects adapters. Inference runs
in a pinned llama.cpp sidecar (M1+), lexical data lives in a read-only versioned
SQLite pack, user state in a separate writable DB (plan §5, §7, §12).

## Current milestone status

See `.memory/m0-status.md` for the M0 checklist, verification results and next
actions. Update it at meaningful milestones.
