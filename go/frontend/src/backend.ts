// Single seam between the UI and the Wails v3 backend.
//
// Production path: the generated typed bindings (`../bindings/...`) and the
// `@wailsio/runtime` event bus.
//
// Test path: Playwright/vitest stub `window.go` and `window.runtime` via
// `page.addInitScript` — the same globals the v2 build injected — so the E2E
// suite exercises the real UI code without a live Go host. v3 never sets these
// globals, so they are unambiguous test seams.
import * as uiapp from "../bindings/github.com/bf39l/vocabloom/go/internal/uiapp";
import { Events } from "@wailsio/runtime";

export type BoundApp = Record<string, (...args: never[]) => Promise<unknown>>;

interface StubWindow {
  go?: Record<string, unknown>;
  runtime?: { EventsOn?: (name: string, cb: (payload: unknown) => void) => void };
}

// app returns the bound App service as a loose callable record (the UI predates
// the generated typings and calls methods by name through optional chaining).
export function app(): BoundApp | undefined {
  const go = (window as unknown as StubWindow).go;
  if (go) {
    for (const ns of Object.values(go)) {
      const candidate = (ns as Record<string, unknown>)?.App;
      if (candidate) return candidate as BoundApp;
    }
  }
  return uiapp.App as unknown as BoundApp;
}

// onRuntimeEvent subscribes to a Go-emitted event. Production goes through the
// v3 runtime (`event.data` carries the payload); tests stub `window.runtime`.
export function onRuntimeEvent(name: string, cb: (payload: unknown) => void): void {
  const rt = (window as unknown as StubWindow).runtime;
  if (rt?.EventsOn) {
    rt.EventsOn(name, cb);
    return;
  }
  Events.On(name, (event: { data?: unknown }) => cb(event.data));
}
