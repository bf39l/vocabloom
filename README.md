# Vocabloom

Offline-first English–Chinese dictionary and learning application with a managed
local LLM (or a user-supplied remote provider). Implemented in **Go + Wails**
(`go/`, module `github.com/bf39l/vocabloom/go`); the original Python prototype
was retired (see `plans/PLAN-V2-GO.md` for the rewrite plan and `plans/PLAN-V1.md`
for the product/feature specification the Go app realises).

## Development setup

Requires [Go](https://go.dev/) 1.27 and [Node.js](https://nodejs.org/) 22, plus
the [Wails v2](https://wails.io) CLI.

```bash
cd go
go vet ./...                 # static analysis
go test ./...                # Go unit/integration tests (hermetic; no model/network)
cd frontend
npm install                  # first time only
npm run build                # tsc + vite build
npx vitest run               # frontend unit tests
npx playwright test          # end-to-end flows (offscreen/CI)
```

Build the desktop app:

```bash
cd go
wails build                  # macOS .app under go/build/bin/vocabloom.app
```

## Reproducing the data artifacts

The lexical pack and pinned model artifacts are reproducible from the Go CLIs
(run from the repo root):

```bash
cd go
go run ./cmd/downloadlexicon     # fetch pinned CC-CEDICT + ECDICT source data
go run ./cmd/buildlexicon        # build data/lexicon.sqlite (hash-verified)
go run ./cmd/downloadmodels      # download + verify pinned GGUF models
go run ./cmd/evaluate -mode hybrid   # benchmark harness (lookup|translation|hybrid)
```

## Project layout

```text
plans/PLAN-V1.md          product/feature specification (historical; Go-realised)
plans/PLAN-V2-GO.md       Go/Wails rewrite plan (authoritative for the Go tree)
go/
  cmd/                    CLIs: buildlexicon, downloadlexicon, downloadmodels, evaluate
  internal/
    domain/               typed models, enums, errors, invariants
    ports/                interface boundaries (dependency inversion)
    app/                  coordinators: lookup, translation, compose, audio, bookmarks
    app/prompts/          versioned prompt templates
    adapters/             sqlite, lexicon, sidecar (UDS), providers, retrieval, runtime,
                          secrets, anki
    uiapp/                Wails binding layer (presentation DTOs, provenance labels)
  frontend/               Vite + TypeScript UI (Vitest + Playwright tests)
docs/                     architecture, ADRs, model/data evaluation, parity checklist
scripts/                  apply_macos_icon.sh, package_release_go.sh (bash)
```

## License

MIT — see `LICENSE`. Bundled models and lexical datasets carry their own
licenses and attribution notices (`docs/data-licenses.md`); nothing is shipped
with them until provenance and redistribution rights are verified.
