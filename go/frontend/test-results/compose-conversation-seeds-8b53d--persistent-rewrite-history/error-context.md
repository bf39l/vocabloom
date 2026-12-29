# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: compose.spec.ts >> conversation seeds once from persistent rewrite history
- Location: e2e/compose.spec.ts:34:1

# Error details

```
Error: expect(locator).toBeVisible() failed

Locator: locator('#compose-conversation p').filter({ hasText: 'You (neutral): older message' })
Expected: visible
Timeout: 5000ms
Error: element(s) not found

Call log:
  - Expect "toBeVisible" locator('#compose-conversation p').filter({ hasText: 'You (neutral): older message' }) with timeout 5000ms
  - waiting for locator('#compose-conversation p').filter({ hasText: 'You (neutral): older message' })

```

```yaml
- textbox "Look up a word…"
- button "Go"
- button "Cancel"
- textbox "Type or paste text…"
- button "Go"
- button "Cancel"
- textbox "Type or paste text to compose…"
- combobox:
  - option "neutral" [selected]
  - option "friendly"
  - option "formal"
- button "Compose"
- button "Cancel"
- combobox:
  - option "all kinds" [selected]
  - option "lookups"
  - option "translations"
  - option "composes"
- textbox "Search history…"
- button "Refresh"
- button "Clear all"
- textbox "New label name…"
- button "Create label"
- button "Refresh"
- combobox:
  - option "system" [selected]
  - option "light"
  - option "dark"
- text: Record history
- checkbox "Record history"
- heading "AI backend" [level=3]
- combobox:
  - option "OpenAI-compatible" [selected]
  - option "Anthropic"
- textbox "Base URL (optional override)…"
- textbox "Model name…"
- textbox "API key (stored owner-only)…"
- button "Save backend"
- button "Forget API key"
- heading "Bundle model" [level=3]
- paragraph
- button "Verify integrity"
- button "Download / repair"
- button "Cancel download"
- button "Process log ▸"
```

# Test source

```ts
  1  | import { expect, test } from "@playwright/test";
  2  | 
  3  | const STUB = `
  4  | window.__emitComposeReasoning = null;
  5  | window.go = { main: { App: {
  6  |   Compose: async (ctx, text, tone) => {
  7  |     // Stream two reasoning deltas through the event channel mid-flight.
  8  |     window.runtime.__fire("compose-reasoning", "step-1");
  9  |     window.runtime.__fire("compose-reasoning", "-2");
  10 |     return { result: { rewritten: "polished reply for " + text, status: "found", cached: false }, provenance_label: "AI-generated — unverified" };
  11 |   },
  12 |   CancelCompose: async () => {},
  13 | } } };
  14 | window.runtime = {
  15 |   EventsOn: (name, cb) => { if (name === "compose-reasoning") window.__emitComposeReasoning = cb; return () => {}; },
  16 |   __fire: (name, payload) => { if (name === "compose-reasoning" && window.__emitComposeReasoning) window.__emitComposeReasoning(payload); },
  17 | };
  18 | `;
  19 | 
  20 | test.beforeEach(async ({ page }) => {
  21 |   await page.addInitScript(STUB);
  22 |   await page.goto("/");
  23 | });
  24 | 
  25 | test("compose streams thinking deltas then shows the result", async ({ page }) => {
  26 |   await page.fill("#compose-input", "draft my reply about the quote");
  27 |   await page.click("#compose-conversation >> xpath=../..//button[text()='Compose']");
  28 |   // Thinking section fills from streamed events.
  29 |   await expect(page.locator("#compose-conversation details pre")).toHaveText("step-1-2");
  30 |   await expect(page.locator("#compose-conversation p", { hasText: "Provenance:" })).toContainText("AI-generated — unverified");
  31 |   await expect(page.locator("#compose-conversation p", { hasText: "polished reply" })).toBeVisible();
  32 | });
  33 | 
  34 | test("conversation seeds once from persistent rewrite history", async ({ page }) => {
  35 |   await page.evaluate(() => {
  36 |     const app = window.go!.main!.App as Record<string, unknown>;
  37 |     app.ListRewrites = async () => [
  38 |       { original_text: "older message", tone: "neutral", rewritten: "older reply" },
  39 |     ];
  40 |   });
  41 |   // Re-navigate so the mount-time seed runs against the extended stub.
  42 |   await page.goto("/");
> 43 |   await expect(page.locator("#compose-conversation p", { hasText: "You (neutral): older message" })).toBeVisible();
     |                                                                                                      ^ Error: expect(locator).toBeVisible() failed
  44 |   await expect(page.locator("#compose-conversation p", { hasText: "older reply" })).toBeVisible();
  45 |   await page.click("#compose-conversation button:has-text('Refine')");
  46 |   await expect(page.locator("#compose-input")).toHaveValue("older message");
  47 | });
  48 | 
```