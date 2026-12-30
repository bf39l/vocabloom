import { expect, test } from "@playwright/test";

const STUB = `
window.__calls = [];
window.go = { main: { App: {
  ListHistory: async (limit, kind, q) => { window.__calls.push(["ListHistory", limit, kind, q]); return [{ id: 7, query: "run", kind: "lookup", status: "found", created_at_utc: "2026-12-30T01:02:00Z" }]; },
  DeleteHistory: async (id) => { window.__calls.push(["DeleteHistory", id]); },
  ClearHistory: async (...args) => { window.__calls.push(["ClearHistory", ...args]); },
  ListFavourites: async () => [{ id: 1, headword: "run", language: "en", label_id: 1 }],
  ListLabels: async () => [{ id: 1, name: "Games", parent_id: null }],
  RenameLabel: async (id, n) => { window.__calls.push(["RenameLabel", id, n]); },
  DeleteLabel: async (id) => { window.__calls.push(["DeleteLabel", id]); },
  RemoveFavourite: async (h, l) => { window.__calls.push(["RemoveFavourite", h, l]); },
  CreateLabel: async (n, p) => { window.__calls.push(["CreateLabel", n, p]); return 3; },
  ModelStatus: async (pid) => { window.__calls.push(["ModelStatus", pid]); return { state: "missing" }; },
  VerifyModel: async (c, pid) => { window.__calls.push(["VerifyModel", pid]); return false; },
  DownloadModel: async (c, pid) => { window.__calls.push(["DownloadModel", pid]); return "/tmp/m"; },
  CancelModelDownload: async () => { window.__calls.push(["CancelModelDownload"]); },
  GetBackend: async () => ({ backend: (window.__backend ?? "remote"), provider_type: (window.__ptype ?? "openai_compat"), base_url: "", model: (window.__model ?? ""), has_openai_key: false, has_anthropic_key: false }),
  SetBackend: async (b) => { window.__calls.push(["SetBackend", b]); window.__backend = b; },
  SaveRemoteConfig: async (t2, b, m) => { window.__calls.push(["SaveRemoteConfig", t2, b, m]); window.__ptype = t2; window.__model = m; },
  SaveRemoteKey: async (t2, k) => { window.__calls.push(["SaveRemoteKey", t2, k]); },
  ForgetRemoteKey: async (t2) => { window.__calls.push(["ForgetRemoteKey", t2]); },
  GetSetting: async (k, d) => ((window.__settings ??= { theme: "dark", history_enabled: "1" })[k] ?? d),
  SetSetting: async (k, v) => { window.__calls.push(["SetSetting", k, v]); (window.__settings ??= { theme: "dark", history_enabled: "1" })[k] = v; },
  SetRetrievalEnabled: async (v) => { window.__calls.push(["SetRetrievalEnabled", v]); (window.__settings ??= { theme: "dark", history_enabled: "1" }).retrieval_enabled = v ? "1" : "0"; },
} } };
window.runtime = { EventsOn: () => () => {} };
`;

test.beforeEach(async ({ page }) => {
  await page.addInitScript(STUB);
  await page.goto("/");
});

async function openSettings(page) {
  await page.click("#open-settings");
}

test("history view lists rows and delete reaches the binding", async ({ page }) => {
  await page.click("#history-page > button:has-text('History')"); // expand collapsible panel
  await expect(page.locator("#history-list p")).toContainText("[lookup] run [found]");
  // Row carries a local date+time stamp (user request: date shown).
  await expect(page.locator("#history-list p")).toContainText("· 20");
  await page.click("#history-list p"); // select the row (Qt acts on selection)
  await page.click("#history-page button:has-text('Delete')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "DeleteHistory" && c[1] === 7)).toBe(true);
});

test("bookmark two-pane layout lists labels left and items right", async ({ page }) => {
  await page.click("#tab-Bookmark");
  // Qt parity: root bucket is "Bookmark"; item rows read 'headword (language)'.
  await expect(page.locator("#bookmark-tree .tree-row")).toContainText(["Bookmark", "Games"]);
  await page.click("#bookmark-tree .tree-row:has-text('Games')");
  await expect(page.locator("#fav-items .tree-row")).toContainText("run (en)");
  await page.click("#fav-items .tree-row.item");
  await page.click("#favourites-page button:has-text('Remove')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "RemoveFavourite" && c[1] === "run")).toBe(true);
});

test("history Clear calls ClearHistory with the kind argument", async ({ page }) => {
  // Wails rejects a 0-arg call for a 1-arg Go binding (silent no-op): the binding
  // expects ClearHistory(kind *string) — null clears all streams.
  await page.click("#history-page > button:has-text('History')");
  await page.click("#history-page button:has-text('Clear')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "ClearHistory" && c[1] === null && c.length === 2)).toBe(true);
  // The list box keeps a usable height even when emptied by Clear (user report).
  const height = await page.locator("#history-list").evaluate((el) => el.getBoundingClientRect().height);
  expect(height).toBeGreaterThanOrEqual(90);
});

test("settings view stages theme changes until Save and reports status", async ({ page }) => {
  await openSettings(page);
  await expect(page.locator("#theme-select")).toHaveValue("dark");
  await expect(page.locator("#settings-status")).toContainText("No unsaved changes");
  await page.selectOption("#theme-select", "light");
  // Staged, not persisted until Save.
  let calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "SetSetting" && c[1] === "theme")).toBe(false);
  await expect(page.locator("#settings-status")).toContainText("Unsaved changes");
  await page.click("#settings-save");
  await expect(page.locator("#settings-status")).toContainText("Settings saved");
  calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "SetSetting" && c[1] === "theme" && c[2] === "light")).toBe(true);
  // Cancel reverts staged changes, closes the dialog and shows a toast indicator.
  await page.selectOption("#theme-select", "system");
  await expect(page.locator("#settings-status")).toContainText("Unsaved changes");
  await page.click("#settings-cancel");
  await expect(page.locator("#settings-overlay")).toBeHidden();
  await expect(page.locator("#app-toast")).toContainText("Settings changes discarded");
  calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "SetSetting" && c[1] === "theme" && c[2] === "system")).toBe(false);
  await openSettings(page);
  await expect(page.locator("#theme-select")).toHaveValue("light");
});

test("settings Cancel closes even with no unsaved changes", async ({ page }) => {
  // Regression: Cancel was disabled when the form was clean, so it could not
  // close the dialog. It must always dismiss.
  await openSettings(page);
  await expect(page.locator("#settings-status")).toContainText("No unsaved changes");
  await page.click("#settings-cancel");
  await expect(page.locator("#settings-overlay")).toBeHidden();
});

test("all text inputs disable macOS auto-suggestions", async ({ page }) => {
  await page.click("#tab-Bookmark");
  await page.click("#favourites-page button:has-text('New label')");
  const bad = await page.evaluate(() => {
    const fields = Array.from(document.querySelectorAll("input, textarea")).filter(
      (el) => !(el instanceof HTMLInputElement && el.type === "checkbox"),
    );
    return fields
      .filter(
        (el) =>
          el.getAttribute("autocomplete") !== "off" ||
          el.getAttribute("spellcheck") !== "false" ||
          el.getAttribute("autocorrect") !== "off" ||
          el.getAttribute("autocapitalize") !== "off",
      )
      .map((el) => el.id || el.getAttribute("placeholder") || el.tagName);
  });
  expect(bad).toEqual([]);
});

test("Escape cancels Settings like the Cancel button", async ({ page }) => {
  await openSettings(page);
  await page.selectOption("#theme-select", "light");
  await expect(page.locator("#settings-status")).toContainText("Unsaved changes");
  await page.keyboard.press("Escape");
  await expect(page.locator("#settings-overlay")).toBeHidden();
  await expect(page.locator("#app-toast")).toContainText("Settings changes discarded");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "SetSetting" && c[1] === "theme")).toBe(false);
  await openSettings(page);
  await expect(page.locator("#theme-select")).toHaveValue("dark");
  // Escape when clean just closes the dialog.
  await page.keyboard.press("Escape");
  await expect(page.locator("#settings-overlay")).toBeHidden();
});

test("settings close is a cross button and discards unsaved edits", async ({ page }) => {
  await openSettings(page);
  await expect(page.locator("#settings-close")).toHaveText("✕");
  await page.selectOption("#theme-select", "light");
  await expect(page.locator("#settings-status")).toContainText("Unsaved changes");
  await page.click("#settings-close");
  await expect(page.locator("#settings-overlay")).toBeHidden();
  await openSettings(page);
  await expect(page.locator("#theme-select")).toHaveValue("dark");
});

test("settings AI backend matches the Python three-way selector", async ({ page }) => {
  await openSettings(page);
  // "AI features use:" values: none | local | remote (Qt combo parity).
  await expect(page.locator("#backend-select")).toHaveValue("remote");
  await expect(page.locator("#key-status")).toContainText("No API key stored");
  await page.selectOption("#provider-select", "anthropic");
  await page.fill("#backend-model", "claude-x");
  await page.fill("#backend-api-key", "sk-ant-test");
  await page.click("#settings-save");
  await expect(page.locator("#settings-status")).toContainText("Settings saved");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "SaveRemoteConfig" && c[1] === "anthropic" && c[3] === "claude-x")).toBe(true);
  expect(calls.some((c) => c[0] === "SaveRemoteKey" && c[1] === "anthropic" && c[2] === "sk-ant-test")).toBe(true);
  // Switching the mode persists through SetBackend on Save (ai_backend setting).
  await page.selectOption("#backend-select", "none");
  await expect(page.locator("#settings-status")).toContainText("Unsaved changes");
  await page.click("#settings-save");
  const calls2 = await page.evaluate(() => window.__calls);
  expect(calls2.some((c) => c[0] === "SetBackend" && c[1] === "none")).toBe(true);
  // Remote fields disable when remote is not selected (Qt _update_backend_widgets).
  await expect(page.locator("#provider-select")).toBeDisabled();
});

test("model management section shows status and drives download (verify gated by state)", async ({ page }) => {
  await openSettings(page);
  await expect(page.locator("#settings-page h3", { hasText: "Local model" })).toBeVisible();
  await expect(page.locator("#model-status")).toContainText("Model not installed");
  // Qt parity: Verify integrity is disabled while the artifact is missing.
  await expect(page.locator("#settings-page button:has-text('Verify integrity')")).toBeDisabled();
  await page.click("#settings-page button:has-text('Download / repair')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "ModelStatus")).toBe(true);
  expect(calls.some((c) => c[0] === "DownloadModel")).toBe(true);
});

test("anki section exports through the save dialog and reports status", async ({ page }) => {
  await page.click("#tab-Bookmark");
  await page.evaluate(() => {
    const app = window.go!.main!.App as Record<string, unknown>;
    app.ChooseExportPath = async () => "/tmp/bookmarks.txt";
    app.ExportToFile = async (f: string, p: string) => { window.__calls.push(["ExportToFile", f, p]); };
  });
  // The file extension picks the format (Qt tooltip parity): .txt → text.
  await page.click("#favourites-page button:has-text('Export')");
  // Async handler: wait for the status line before reading the call log.
  await expect(page.locator("#bookmark-status")).toContainText("Exported to");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "ExportToFile" && c[1] === "text" && c[2] === "/tmp/bookmarks.txt")).toBe(true);
});

test("settings online-lookup consent saves live via SetRetrievalEnabled", async ({ page }) => {
  await openSettings(page);
  await expect(page.locator("#settings-page")).toContainText("CC BY-SA 4.0");
  await expect(page.locator("#retrieval-toggle")).not.toBeChecked();
  await page.check("#retrieval-toggle");
  await page.click("#settings-save");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "SetRetrievalEnabled" && c[1] === true)).toBe(true);
});

test("Cmd/Ctrl+1/2/3 switch tabs like the tab bar", async ({ page }) => {
  await expect(page.locator("#dictionary-page")).toBeVisible();
  await expect(page.locator("#favourites-page")).toBeHidden();
  await expect(page.locator("#compose-page")).toBeHidden();

  await page.keyboard.press("Control+2");
  await expect(page.locator("#favourites-page")).toBeVisible();
  await expect(page.locator("#dictionary-page")).toBeHidden();
  await expect(page.locator("#tab-Bookmark")).toHaveClass(/active/);

  await page.keyboard.press("Control+3");
  await expect(page.locator("#compose-page")).toBeVisible();
  await expect(page.locator("#tab-Compose")).toHaveClass(/active/);

  await page.keyboard.press("Control+1");
  await expect(page.locator("#dictionary-page")).toBeVisible();
  await expect(page.locator("#tab-Lookup")).toHaveClass(/active/);
});
