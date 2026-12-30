# AGENTS.md — Vocabloom repository guide

Authoritative specification: `plans/PLAN-V2-GO.md` (the Go/Wails rewrite);
`plans/PLAN-V1.md` is the historical product/feature spec the Go app realises.
Project memory: `.memory/` (local-only, gitignored — never shipped in the public
repo).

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
cd go
gofmt -l .                  # expect no output
go vet ./...
go test ./...               # hermetic; no model/network/ports (plan §10 discipline)

cd frontend
npm run build               # tsc + vite build (type-safe)
npx vitest run
npx playwright test         # offscreen/CI
```

Do not claim success without actually running these. The Go CLI data tools
(`cmd/buildlexicon`, `cmd/downloadlexicon`, `cmd/downloadmodels`, `cmd/evaluate`)
are exercised against the real pinned data locally when present.

## Hard rules (plan §16 + repo conventions)

- Implement one milestone at a time; do not pull later-milestone work earlier.
- Do not install or modify system-wide software, alter LM Studio settings/models,
  contact Anki, or add paid/cloud dependencies without explicit approval.
- Never invent checksums, model revisions, dataset provenance or source IDs.
  Placeholders in release manifests are forbidden; "unknown" is an honest value.
- Demo/test data must be clearly labelled (`source_id="demo-fixture"`); never
  present fixtures as dictionary content.
- The model may never supply URLs, license labels or verified-source claims;
  provenance is assigned by the application after validation.
- Keep changes reviewable; separate unrelated refactors. Prefer pinned deps and
  reproducible commands.

## Architecture in one paragraph

Modular monolith in Go, dependencies point inward: `domain` ← `app` (coordinators)
← `uiapp`/`adapters`. The Wails **v3** frontend never talks to llama-server or
the network directly; the composition root (`go/main.go`) injects adapters.
Inference runs in a pinned llama.cpp sidecar over a UDS socket (plan §4/§10),
lexical data lives in a read-only versioned SQLite pack, user state in a
separate writable DB (plan §5, §7, §12).

## Build

Desktop builds use the Wails v3 CLI (pinned `v3.2.0`):

```bash
go install github.com/wailsapp/wails/v3/cmd/wails3@v3.2.0
cd go
wails3 task package          # macOS .app under go/bin/vocabloom.app
```

The frontend's generated bindings live in `go/frontend/bindings/` and are
committed (so the frontend-only CI job builds without Go/wails3); regenerate
them with `wails3 generate bindings -ts -i` after changing service methods.
`go/build/` is SOURCE (config.yml, Taskfiles, icons) and tracked; `go/bin/` is
the build output and gitignored.

## Current milestone status

See `.memory/go-rewrite-status.md` for the Go-rewrite checklist, verification
results and next actions. Update it at meaningful milestones.
