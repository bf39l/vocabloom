# PLAN V2 — Vocabloom in Go (Wails v2), version v0.2.0

Status: **planning only — no implementation started.** Branch `rewrite/golang-v0.2.0`
exists locally; nothing on this branch is pushed until the user explicitly approves
a push or the full local test gate passes (user decision 2026-12-29).

Authoritative predecessor: `plans/PLAN-V1.md` (Python/PySide6 implementation, shipped
as v0.1.x). This plan describes a **parity rewrite**, not a feature release: every
behaviour of the Python app must survive; nothing new is added mid-migration.

---

## 1. Why rewrite (decision record)

User decision 2026-12-29, after surveying GUI stacks in Python / Go / Rust:

1. **Ownership.** The maintainer does not fully own the Python codebase; a solo
   maintainer who cannot read their core language is the dominant risk. They are
   fluent in Go and not in Rust → Go wins on maintainability, not framework merit.
2. **Deployment elegance.** Single (or near-single) binary removes the PyInstaller /
   runner glue class of problems that consumed most of 2026-12-28's session.
3. **Performance expectations are calibrated:** interactive lookup latency is
   dominated by the llama.cpp sidecar and SQLite, not by Python; the felt gains are
   startup time, resident memory, tooling speed and packaging — not per-query CPU.

Chosen stack: **Go core + Wails v2 frontend** (system webview). Rationale recorded in
session survey: webview hybrids keep browser-grade text behaviour (CJK IME, selection,
accessibility) and mature headless UI testing (Vitest/Playwright), which custom-rendered
toolkits (GPUI, egui, Iced, Fyne, Gio) make the maintainer rebuild by hand.

## 2. Hard review of the current implementation (what must be ported)

Inventory at plan time (Python side): ~10.0k lines app code + 7.3k lines tests
(31 test files), all green on Python 3.15 with ruff/pyright-strict/pytest gates.

| Area | Current shape | Port notes |
|---|---|---|
| `domain` (687 ln) | Pydantic strict/frozen models, enums, errors, protocols | Go: plain structs + validation funcs or `go-playground/validator`; interfaces replace Protocols 1:1 |
| `application` (1.7k ln) | lookup / translation / rewrite(compose) / audio / cache / prompts / retrieval / settings / bookmarks coordinators | Direct ports; these are the behaviour spec |
| `infrastructure` (4.0k ln) | storage (SQLite, 2 migration packages), lexicon repo, sidecar client (UDS HTTP + SSE), providers (openai-compat/anthropic), retrieval fetchers, anki apkg import/export, audio cache+playback, secrets keystore, runtime manifest/downloader/server-manager | rusqlite; net/http over unix socket; zip+zstd crates for apkg; rodio or cpal for playback; all behind ports |
| `ui` (3.5k ln) | PySide6 tabs: Dictionary / Translate / Compose(chat) / History+favourites / Settings(+AI backend, model mgmt); process log panel; worker bridge with request-ID stale-result rule | Rebuilt as Wails frontend (TS/HTML/CSS) + thin Go binding layer; the worker-bridge discipline becomes Wails event emission rules |
| tests (7.3k ln) | unit + offscreen Qt UI + evaluation-case schema tests | Behaviour spec for TDD port; see §5 |

### Contracts that MUST survive verbatim (regression surface)

- **Cache key scheme** (§12): sha256 over query+direction+task+model fingerprint+
  prompt/schema/dataset versions, with historical task-string rotations
  (`compose:<tone>:think`, `:think` suffixes, grounded vs plain lookup kinds).
  Old cache rows must never replay under a new meaning.
- **Provenance rules:** AI_GENERATED-unverified labelling; WEB+AI grounding origins;
  model output may never supply URLs/licenses/verified claims; demo fixtures labelled.
- **§12 user controls:** history toggle honoured at write time (check-then-insert in
  one place), retrieval consent default OFF, cache replays not re-recorded.
- **ADR-0001 backend selection:** none/local/remote persisted setting; remote config +
  keystore (owner-only 0600 file); cache fingerprint `remote:<type>:<model>`; honest
  degradation when a piece is missing (per-piece warnings, never invented text).
- **Manifest pins:** model qwen3-4b-ud-q3kxl sha256 `fd11f2a0…`; llama.cpp b13698 CPU
  assets per platform with observed sha256 values recorded in `.memory/decisions.md`
  (macos-arm64 `d144adfb…`, ubuntu-x64 `1e44d9ab…`, ubuntu-arm64 `17de89ef…`,
  win-x64 `6c470e30…`). Never invent hashes.
- **Field-fix behaviours from 2026-12-28/29:** Anki import sanitizes rich-text headwords
  at import time; pronunciation accent derived from filename locale token with alias
  map and "en" floor, never crashing validation; unified model/runtime resolution
  (user-data first); versioned window title.

### Known pitfalls carried forward as requirements

- Packaging glue history (WiX schema quirks, create-dmg ≥1.3 arg order, candle CWD) —
  Wails changes the toolchain but installers (DMG/MSI/AppImage) still must be produced;
  budget for that glue again, smaller.
- UI test races: any async state emission ordered against later mutations (the
  history-toggle handshake lesson); frontend tests must wait on committed-state events,
  not wall-clock sleeps.
- SQLite: per-operation connections, short transactions; lexicon pack read-only.

## 3. Architecture for a desktop app in Go

The handler/domain/repository trio is a web-server shape (request lifecycle, HTTP
handlers). A desktop app has no request objects; it has **events from the UI** and
**long-lived services**. Recommended structure — ports & adapters (hexagonal), which
is what the Python code already approximates:

```
cmd/vocabloom/            composition root only (wiring, flags, lifecycle)
internal/domain/          pure types + rules; zero deps (enums, errors, models)
internal/app/             services/coordinators: LookupService, TranslateService,
                          ComposeService, AudioService, HistoryService, SettingsService…
                          depend ONLY on ports interfaces below
internal/ports/           interfaces: LLMProvider, LexiconRepository, EvidenceFetcher,
                          HistoryStore, *Cache stores, RewriteHistoryRecorder,
                          EvidenceCacheStore, AudioStore, SecretStore, ModelManager
internal/adapters/        implementations: sqlite storage (+migrations), lexicon repo,
                          sidecar client (UDS+SSE), openai-compat & anthropic providers,
                          wiktionary fetchers, apkg import/export, audio cache/playback,
                          file keystore, manifest/downloader/server-manager
internal/testing/fakes/   in-memory fakes for every port (mirrors Python testing/fakes)
frontend/                 Wails UI: TS + HTML/CSS; calls exposed service methods only
```

Rules that keep it testable and honest:

1. Dependencies point inward: adapters → ports ← app ← domain. `internal/app` never
   imports an adapter package directly (composition root injects).
2. Every port is an interface with a fake in `internal/testing/fakes`; unit tests use
   fakes only — no SQLite, no network, no sidecar binary in unit scope (same discipline
   as today's CI-never-launches rule).
3. The Wails binding layer is thin: it marshals frontend calls into app-service methods
   and emits events; no business logic lives there or in the frontend beyond presentation.
4. TDD per milestone: write the failing table-driven test against a port interface +
   fake first, then the adapter/service implementation (user decision 2026-12-29).

## 4. Security model for the llama.cpp sidecar (hard requirement)

Threat model: other processes/users on the same machine must not be able to drive or
read from our inference sidecar, nor obtain its credentials.

- **UNIX domain socket only**, never a TCP port (user decision 2026-12-25, unchanged).
- Socket lives in a per-user private directory created mode `0700`; socket file itself
  mode `0600` → other users cannot connect even if they guess the path.
- **Per-launch API key** written to an owner-only `0600` temp file and passed via
  `--api-key-file`, never argv (argv is visible in `ps`). Key rotated per launch;
  client rebuilds on rotation (credential-rotation pattern from M1).
- Stale socket unlinked before bind (orphan recovery); socket removed on clean exit.
- Sidecar spawned with a minimal environment; model artifact **sha256-verified against
  the manifest pin before spawn** (verify-before-activate, atomic rename for downloads).
- Idle unload: sidecar exits when idle so no listener persists between lookups.
- Remote providers: keys in owner-only `0600` keystore file; never logged; sent only to
  the configured provider URL. Retrieval stays consent-gated (default OFF).

## 5. Testing strategy (TDD, mock-friendly)

- **Unit:** table-driven Go tests per service/adapter against port fakes; target parity
  with the Python suite's behavioural coverage (359 tests today are the checklist —
  each maps to a named Go test case list in the milestone exit criteria).
- **Storage adapters:** real SQLite on `t.TempDir()` (integration scope, still hermetic);
  migration runner tested up/down/idempotent.
- **Sidecar client:** httptest-style server over a unix socket in tests; SSE reasoning
  stream covered including cancellation and stale-request-ID discard.
- **Frontend:** Vitest component tests + Playwright E2E for the five views; every async
  assertion waits on a committed-state event (never sleeps).
- **Gates per commit:** `go test ./...`, `go vet ./...`, `staticcheck`/golangci-lint,
  frontend lint+tests. Mirrors today's ruff/pyright/pytest discipline.

## 6. Migration milestones (each ends green locally; Python app keeps shipping)

- **M-G0 scaffold:** Go module, CI workflow (single ubuntu job per current CI policy),
  directory skeleton, fake ports, first TDD cycle proving the harness. Exit: `go test`
  runs in CI; no behaviour ported yet.
- **M-G1 domain + app services:** pure logic ports with full test parity for lookup /
  translation / compose / cache-key rules / provenance labelling. Exit: Python suite's
  application-layer tests have named Go counterparts, all green.
- **M-G2 adapters:** SQLite storage + both migration packages, lexicon repo (split
  indexed queries + zh-Hant fallback chain), sidecar client over UDS with the §4 security
  model, manifest/downloader/verifier. Exit: integration tests against real temp SQLite
  and a fake sidecar; security assertions (socket perms, key file mode) tested.
- **M-G3 Wails UI core:** Dictionary + Translate views at parity incl. provenance labels,
  copy buttons, process log panel, cancellation. Exit: Playwright flows green offscreen/CI.
- **M-G4 remaining surfaces:** Compose chat (streaming thinking section, history seeding),
  History+favourites, Settings (backend selection, model mgmt UI, theme), audio playback,
  Anki import/export with sanitization rules. Exit: full behavioural parity checklist signed off.
- **M-G5 packaging + release v0.2.0:** Wails build → DMG/MSI/AppImage; runtime fetch step
  reuses the pinned per-platform sha256 values; release workflow mirrors today's but with
  Go toolchain; version string v0.2.0 everywhere (title, manifest, installers). Exit: all
  four artifacts built and smoke-installed locally on this Mac before any push decision.

**Push rule (user decision 2026-12-29):** nothing from `rewrite/golang-v0.2.0` reaches
the remote until the user approves a push or M-G5's local test gate is fully green and
reported. Local commits on the branch are expected and fine.

## 7. Non-goals

- No new features during migration (parity only); feature work resumes after v0.2.0 ships.
- No cloud/paid dependencies; no bundled model weights in installers (ADR-0001 stands).
- No rewrite of the lexical data or its licensing obligations (CC BY-SA pack rules unchanged).

## 8. User decisions recorded 2026-12-29 (all three answered)

1. **Frontend:** minimal-CSS constraint set for v0.2.0 — agents carry the frontend,
   user reviews; no bespoke CSS architecture in this release.
2. **Theme scope:** light/dark parity only in v0.2.0; CSS-variable theming is a
   post-v0.2.0 milestone (backlog, not in migration scope).
3. **Windows degradation wording:** unchanged — "local inference needs POSIX sockets —
   configure a remote provider in Settings" carries over verbatim.