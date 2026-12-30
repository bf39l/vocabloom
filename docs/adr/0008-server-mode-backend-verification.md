# ADR-0008: Server mode as the backend verification harness

**Date:** 2026-12-30
**Status:** Accepted (user-directed recording after the Wails v3 migration)
**Relates to:** ADR-0001 (AI backend choice); the v3 migration commit `5876294`

## Decision

The real **binding round-trip** (frontend → `Call.ByID` → Go service → coordinator
→ pack) is verified through Wails v3 **server mode**, not by driving the native
webview. Server mode compiles the *same* Go application — identical composition
root, services, coordinators and bindings — but serves it over HTTP instead of a
native window:

```bash
cd go
go build -tags server,production -o bin/vocabloom-server .
./bin/vocabloom-server            # listens on 127.0.0.1:8080 (default ServerOptions)
```

The production frontend (no `window.go`/`window.runtime` stubs) is then driven
either directly over the `/wails/runtime` HTTP transport, or in a real browser
against `http://127.0.0.1:8080/`.

## Why

The E2E suite (Playwright) stubs `window.go` and `window.runtime`, so it exercises
the UI logic but not the genuine binding IDs or the Go-side transport. The native
WKWebView cannot be automated from this environment. Wails v3's server mode is a
first-class, supported build target (`ServerOptions`, `//go:build server`) that
exposes exactly the HTTP transport the webview itself uses, so a round-trip through
it verifies the real `Call.ByID` → service → coordinator → pack path end-to-end.

## Wire format (verified)

The v3 HTTP runtime handles binding calls as `POST /wails/runtime` with a JSON body:

```json
{ "object": 0, "method": 0, "args": { "call-id": "t", "methodID": 3510658323, "args": ["hello", "en", "zh-Hans"] } }
```

- `object` = `objectNames.Call` (0), `method` = `CallBinding` (0).
- `methodID` is the numeric ID from the generated `frontend/bindings/.../app.ts`
  (`$Call.ByID(N, ...)`), computed by `wails3 generate bindings` from the Go source.
- Response is the JSON-serialised Go return value (or a typed error object).

## Consequences

- The v3 migration trimmed the Taskfile's `build:server`/`run:server` convenience
  tasks, so the direct `go build -tags server,production` command above is the
  canonical invocation; it is not shipped as a product artifact.
- Server mode is now the documented seam for backend smoke-tests and for any future
  regression check that must touch the real coordinator/pack without a native window.

## Related

`.memory/decisions.md` (verification approach), `go/main.go` (composition root),
`frontend/src/backend.ts` (the stub seam server mode bypasses), Wails v3 docs
"server mode".
