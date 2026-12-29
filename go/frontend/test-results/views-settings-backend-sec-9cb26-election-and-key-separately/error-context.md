# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: views.spec.ts >> settings backend section persists selection and key separately
- Location: e2e/views.spec.ts:53:1

# Error details

```
Error: expect(received).toBe(expected) // Object.is equality

Expected: true
Received: false
```

# Page snapshot

```yaml
- generic [ref=e2]:
  - generic [ref=e3]:
    - generic [ref=e4]:
      - textbox "Look up a word…" [ref=e5]
      - button "Go" [ref=e6]
      - button "Cancel" [ref=e7]
    - generic [ref=e8]:
      - textbox "Type or paste text…" [ref=e9]
      - button "Go" [ref=e10]
      - button "Cancel" [ref=e11]
  - generic [ref=e12]:
    - textbox "Type or paste text to compose…" [ref=e13]
    - combobox [ref=e14]:
      - option "neutral" [selected]
      - option "friendly"
      - option "formal"
    - button "Compose" [ref=e15]
    - button "Cancel" [ref=e16]
  - generic [ref=e17]:
    - combobox [ref=e18]:
      - option "all kinds" [selected]
      - option "lookups"
      - option "translations"
      - option "composes"
    - textbox "Search history…" [ref=e19]
    - button "Refresh" [ref=e20]
    - button "Clear all" [ref=e21]
  - generic [ref=e22]:
    - textbox "New label name…" [ref=e23]
    - button "Create label" [ref=e24]
    - button "Refresh" [ref=e25]
    - paragraph [ref=e27]:
      - text: run [en] — Games
      - button "Remove" [ref=e28]
  - generic [ref=e29]:
    - combobox [ref=e30]:
      - option "system"
      - option "light"
      - option "dark" [selected]
    - text: Record history
    - checkbox "Record history" [checked] [ref=e31]
    - heading "AI backend" [level=3] [ref=e32]
    - combobox [ref=e33]:
      - option "OpenAI-compatible"
      - option "Anthropic" [selected]
    - textbox "Base URL (optional override)…" [ref=e34]
    - textbox "Model name…" [ref=e35]: claude-x
    - textbox "API key (stored owner-only)…" [ref=e36]
    - button "Save backend" [active] [ref=e37]
    - button "Forget API key" [ref=e38]
    - heading "Bundle model" [level=3] [ref=e39]
    - paragraph [ref=e40]: "Bundle model: missing"
    - button "Verify integrity" [ref=e41]
    - button "Download / repair" [ref=e42]
    - button "Cancel download" [ref=e43]
  - button "Process log ▸" [ref=e44]
```

# Test source

```ts
  1  | import { expect, test } from "@playwright/test";
  2  | 
  3  | const STUB = `
  4  | window.__calls = [];
  5  | window.go = { main: { App: {
  6  |   ListHistory: async (limit, kind, q) => { window.__calls.push(["ListHistory", limit, kind, q]); return [{ id: 7, query: "run", kind: "lookup", status: "found" }]; },
  7  |   DeleteHistory: async (id) => { window.__calls.push(["DeleteHistory", id]); },
  8  |   ClearHistory: async () => { window.__calls.push(["ClearHistory"]); },
  9  |   ListFavourites: async () => [{ id: 1, headword: "run", language: "en", label_path: ["Games"] }],
  10 |   RemoveFavourite: async (h, l) => { window.__calls.push(["RemoveFavourite", h, l]); },
  11 |   CreateLabel: async (n, p) => { window.__calls.push(["CreateLabel", n, p]); return 3; },
  12 |   ModelStatus: async (pid) => { window.__calls.push(["ModelStatus", pid]); return { state: "missing" }; },
  13 |   VerifyModel: async (c, pid) => { window.__calls.push(["VerifyModel", pid]); return false; },
  14 |   DownloadModel: async (c, pid) => { window.__calls.push(["DownloadModel", pid]); return "/tmp/m"; },
  15 |   CancelModelDownload: async () => { window.__calls.push(["CancelModelDownload"]); },
  16 |   GetBackend: async () => ({ provider_type: "openai_compat", base_url: "", model: "" }),
  17 |   SetBackend: async (t2, b, m) => { window.__calls.push(["SetBackend", t2, b, m]); },
  18 |   SaveRemoteKey: async (t2, k) => { window.__calls.push(["SaveRemoteKey", t2, k]); },
  19 |   ForgetRemoteKey: async (t2) => { window.__calls.push(["ForgetRemoteKey", t2]); },
  20 |   GetSetting: async (k, d) => ({ theme: "dark", history_enabled: "1" }[k] ?? d),
  21 |   SetSetting: async (k, v) => { window.__calls.push(["SetSetting", k, v]); },
  22 | } } };
  23 | window.runtime = { EventsOn: () => () => {}, SaveDialog: async () => "", OpenDialog: async () => "" };
  24 | `;
  25 | 
  26 | test.beforeEach(async ({ page }) => {
  27 |   await page.addInitScript(STUB);
  28 |   await page.goto("/");
  29 | });
  30 | 
  31 | test("history view lists rows and delete reaches the binding", async ({ page }) => {
  32 |   await page.click("#history-page button:has-text('Refresh')");
  33 |   await expect(page.locator("#history-list p")).toContainText("lookup: run [found]");
  34 |   await page.click("#history-list button:has-text('Delete')");
  35 |   const calls = await page.evaluate(() => window.__calls);
  36 |   expect(calls.some((c) => c[0] === "DeleteHistory" && c[1] === 7)).toBe(true);
  37 | });
  38 | 
  39 | test("favourites view shows label path and remove reaches the binding", async ({ page }) => {
  40 |   await expect(page.locator("#favourites-list p")).toContainText("run [en] — Games");
  41 |   await page.click("#favourites-list button:has-text('Remove')");
  42 |   const calls = await page.evaluate(() => window.__calls);
  43 |   expect(calls.some((c) => c[0] === "RemoveFavourite" && c[1] === "run")).toBe(true);
  44 | });
  45 | 
  46 | test("settings view loads persisted theme and persists changes", async ({ page }) => {
  47 |   await expect(page.locator("#theme-select")).toHaveValue("dark");
  48 |   await page.selectOption("#theme-select", "light");
  49 |   const calls = await page.evaluate(() => window.__calls);
  50 |   expect(calls.some((c) => c[0] === "SetSetting" && c[1] === "theme" && c[2] === "light")).toBe(true);
  51 | });
  52 | 
  53 | test("settings backend section persists selection and key separately", async ({ page }) => {
  54 |   await expect(page.locator("#backend-select")).toHaveValue("openai_compat");
  55 |   await page.selectOption("#backend-select", "anthropic");
  56 |   await page.fill("#backend-model", "claude-x");
  57 |   await page.fill("#backend-api-key", "sk-ant-test");
  58 |   await page.click("#settings-page button:has-text('Save backend')");
  59 |   const calls = await page.evaluate(() => window.__calls);
> 60 |   expect(calls.some((c) => c[0] === "SetSetting" && c[1] === "backend_type" && c[2] === "anthropic")).toBe(true);
     |                                                                                                       ^ Error: expect(received).toBe(expected) // Object.is equality
  61 |   expect(calls.some((c) => c[0] === "SaveRemoteKey" && c[1] === "anthropic" && c[2] === "sk-ant-test")).toBe(true);
  62 | });
  63 | 
  64 | test("model management section shows status and drives verify/download", async ({ page }) => {
  65 |   await expect(page.locator("#model-status")).toContainText("Bundle model:");
  66 |   await page.click("#settings-page button:has-text('Verify integrity')");
  67 |   await page.click("#settings-page button:has-text('Download / repair')");
  68 |   const calls = await page.evaluate(() => window.__calls);
  69 |   expect(calls.some((c) => c[0] === "ModelStatus")).toBe(true);
  70 | });
  71 | 
  72 | test("anki section exports through the save dialog and reports status", async ({ page }) => {
  73 |   await page.evaluate(() => {
  74 |     (window.runtime as unknown as Record<string, unknown>).SaveDialog = async () => "/tmp/bookmarks.txt";
  75 |     const app = window.go!.main!.App as Record<string, unknown>;
  76 |     app.ExportToFile = async (f: string, p: string) => { window.__calls.push(["ExportToFile", f, p]); };
  77 |   });
  78 |   await page.selectOption("#bookmark-format", "json");
  79 |   await page.click("#settings-page button:has-text('Export bookmarks')");
  80 |   const calls = await page.evaluate(() => window.__calls);
  81 |   expect(calls.some((c) => c[0] === "ExportToFile" && c[1] === "json" && c[2] === "/tmp/bookmarks.txt")).toBe(true);
  82 |   await expect(page.locator("#bookmark-status")).toContainText("Exported to");
  83 | });
  84 | 
```