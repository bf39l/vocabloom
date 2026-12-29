# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: dictionary.spec.ts >> pronounce control renders audio players from binding clips
- Location: e2e/dictionary.spec.ts:69:1

# Error details

```
Error: expect(locator).toBeVisible() failed

Locator: locator('#audio-clips button').filter({ hasText: '▶ US' })
Expected: visible
Timeout: 5000ms
Error: element(s) not found

Call log:
  - Expect "toBeVisible" locator('#audio-clips button').filter({ hasText: '▶ US' }) with timeout 5000ms
  - waiting for locator('#audio-clips button').filter({ hasText: '▶ US' })

```

```yaml
- button "Lookup"
- button "Bookmark"
- button "Compose"
- textbox "Look up a word…": run
- combobox:
  - option "EN → 中文" [selected]
  - option "中文 → EN"
- button "Search"
- heading "run [found]" [level=2]
- paragraph: "Provenance: Verified local dictionary data"
- paragraph: "IPA: /rʌn/"
- paragraph: 1. to move quickly on foot — 跑；奔跑
- button "Copy"
- button "☆ Bookmark"
- button "Cancel"
- paragraph: Verified local dictionary data
- textbox "Translate a sentence…"
- button "Translate"
- checkbox "Save lookup history"
- text: Save lookup history
- button "History ▸"
- button "⚙"
- button "Process log ▸"
```

# Test source

```ts
  1  | import { expect, test } from "@playwright/test";
  2  | 
  3  | const STUB = `
  4  | window.go = { main: { App: {
  5  |   Lookup: async () => ({
  6  |     result: { query: "run", headword: "run", status: "found",
  7  |       senses: [{ definition_en: "to move quickly on foot", meaning_zh: ["跑", "奔跑"] }],
  8  |       ipa: "/rʌn/", pinyin: null, examples: [], caveat: null, cached: false },
  9  |     provenance_label: "Verified local dictionary data",
  10 |   }),
  11 |   Translate: async () => ({ result: { source_text: "hello", translation: "你好", status: "found", cached: false }, provenance_label: "AI-generated — unverified" }),
  12 |   Pronunciations: async () => [{ variant: "us", ext: ".ogg" }],
  13 |   AudioDataURL: async () => "data:audio/ogg;base64,b2dn",
  14 |   CancelLookup: async () => {},
  15 |   CancelTranslate: async () => {},
  16 | } } };
  17 | window.runtime = { EventsOn: (name, cb) => { window.__emitLog = cb; return () => {}; } };
  18 | `;
  19 | 
  20 | test.beforeEach(async ({ page }) => {
  21 |   await page.addInitScript(STUB);
  22 |   await page.goto("/");
  23 | });
  24 | 
  25 | test("dictionary view renders senses and provenance label", async ({ page }) => {
  26 |   await page.fill("#dictionary-input", "run");
  27 |   await page.press("#dictionary-input", "Enter");
  28 |   await expect(page.locator("#dictionary-results h2")).toContainText("run  [found]");
  29 |   await expect(page.locator("#dictionary-results p", { hasText: "Provenance:" })).toContainText("Verified local dictionary data");
  30 |   await expect(page.locator("#dictionary-results p", { hasText: "to move quickly on foot — 跑；奔跑" })).toBeVisible();
  31 | });
  32 | 
  33 | test("copy button flashes Copied and writes clipboard", async ({ page, context }) => {
  34 |   await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  35 |   await page.fill("#dictionary-input", "run");
  36 |   await page.press("#dictionary-input", "Enter");
  37 |   // Wait for the committed result render before interacting (plan §5: async
  38 |   // assertions wait on committed state, never sleeps).
  39 |   await page.waitForSelector("#dictionary-results button");
  40 |   const copy = page.locator("#dictionary-results button", { hasText: "Copy" });
  41 |   await copy.click();
  42 |   // Sample the flash immediately: toHaveText's polling interval can miss a
  43 |   // 1200 ms confirmation window entirely (measured flake, 2026-12-30).
  44 |   const flashed = await page.evaluate(() => document.querySelector("#dictionary-results button")?.textContent);
  45 |   expect(flashed).toBe("Copied");
  46 |   const clip = await page.evaluate(() => navigator.clipboard.readText().catch(() => ""));
  47 |   // Headless shells may refuse clipboard reads even with granted permissions;
  48 |   // the flash assertion above is the UX contract, this verifies the payload when available.
  49 |   if (clip !== "") expect(clip).toContain("run  [found]");
  50 | });
  51 | 
  52 | test("process log panel toggles and receives emitted lines", async ({ page }) => {
  53 |   const toggle = page.locator("button", { hasText: "Process log" });
  54 |   await expect(page.locator("#process-log")).toBeHidden();
  55 |   await toggle.click();
  56 |   await expect(page.locator("#process-log")).toBeVisible();
  57 |   await page.evaluate(() => window.__emitLog?.("dictionary: found"));
  58 |   await expect(page.locator("#process-log")).toContainText("dictionary: found");
  59 | });
  60 | 
  61 | test("translate view renders translation with label", async ({ page }) => {
  62 |   // Second tab page is present in DOM; drive it directly.
  63 |   await page.fill("#translate-input", "hello");
  64 |   await page.press("#translate-input", "Enter");
  65 |   await expect(page.locator("#translate-results p", { hasText: "你好" })).toBeVisible();
  66 |   await expect(page.locator("#translate-results p", { hasText: "Provenance:" })).toContainText("AI-generated — unverified");
  67 | });
  68 | 
  69 | test("pronounce control renders audio players from binding clips", async ({ page }) => {
  70 |   await page.fill("#dictionary-input", "run");
  71 |   await page.press("#dictionary-input", "Enter");
  72 |   await page.waitForSelector("#dictionary-results button");
  73 |   // UK/US playback buttons appear once clips resolve for the headword (ADR-0007).
> 74 |   await expect(page.locator("#audio-clips button", { hasText: "▶ US" })).toBeVisible();
     |                                                                          ^ Error: expect(locator).toBeVisible() failed
  75 |   const src = await page.evaluate(() => document.getElementById("audio-us")?.getAttribute("src"));
  76 |   expect(src).toContain("data:audio/ogg;base64,");
  77 | });
  78 | 
```