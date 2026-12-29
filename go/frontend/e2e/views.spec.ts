import { expect, test } from "@playwright/test";

const STUB = `
window.__calls = [];
window.go = { main: { App: {
  ListHistory: async (limit, kind, q) => { window.__calls.push(["ListHistory", limit, kind, q]); return [{ id: 7, query: "run", kind: "lookup", status: "found" }]; },
  DeleteHistory: async (id) => { window.__calls.push(["DeleteHistory", id]); },
  ClearHistory: async () => { window.__calls.push(["ClearHistory"]); },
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
  GetBackend: async () => ({ provider_type: "openai_compat", base_url: "", model: "" }),
  SetBackend: async (t2, b, m) => { window.__calls.push(["SetBackend", t2, b, m]); },
  SaveRemoteKey: async (t2, k) => { window.__calls.push(["SaveRemoteKey", t2, k]); },
  ForgetRemoteKey: async (t2) => { window.__calls.push(["ForgetRemoteKey", t2]); },
  GetSetting: async (k, d) => ({ theme: "dark", history_enabled: "1" }[k] ?? d),
  SetSetting: async (k, v) => { window.__calls.push(["SetSetting", k, v]); },
} } };
window.runtime = { EventsOn: () => () => {}, SaveDialog: async () => "", OpenDialog: async () => "" };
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
  await page.click("#history-list p"); // select the row (Qt acts on selection)
  await page.click("#history-page button:has-text('Delete')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "DeleteHistory" && c[1] === 7)).toBe(true);
});

test("bookmark two-pane layout lists labels left and items right", async ({ page }) => {
  await page.click("#tab-Bookmark");
  await expect(page.locator("#bookmark-tree .tree-row")).toContainText(["All favourites", "Games"]);
  // Select the item row in the right pane, then Remove acts on the selection.
  await page.click("#fav-items .tree-row.item");
  await page.click("#favourites-page button:has-text('Remove')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "RemoveFavourite" && c[1] === "run")).toBe(true);
});

test("settings view loads persisted theme and persists changes", async ({ page }) => {
  await openSettings(page);
  await expect(page.locator("#theme-select")).toHaveValue("dark");
  await page.selectOption("#theme-select", "light");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "SetSetting" && c[1] === "theme" && c[2] === "light")).toBe(true);
});

test("settings backend section persists selection and key separately", async ({ page }) => {
  await openSettings(page);
  await expect(page.locator("#backend-select")).toHaveValue("openai_compat");
  await page.selectOption("#backend-select", "anthropic");
  await page.fill("#backend-model", "claude-x");
  await page.fill("#backend-api-key", "sk-ant-test");
  await page.click("#settings-page button:has-text('Save backend')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "SetBackend" && c[1] === "anthropic" && c[3] === "claude-x")).toBe(true);
  expect(calls.some((c) => c[0] === "SaveRemoteKey" && c[1] === "anthropic" && c[2] === "sk-ant-test")).toBe(true);
});

test("model management section shows status and drives verify/download", async ({ page }) => {
  await openSettings(page);
  await expect(page.locator("#model-status")).toContainText("Bundle model:");
  await page.click("#settings-page button:has-text('Verify integrity')");
  await page.click("#settings-page button:has-text('Download / repair')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "ModelStatus")).toBe(true);
});

test("anki section exports through the save dialog and reports status", async ({ page }) => {
  await page.click("#tab-Bookmark");
  await page.evaluate(() => {
    (window.runtime as unknown as Record<string, unknown>).SaveDialog = async () => "/tmp/bookmarks.txt";
    const app = window.go!.main!.App as Record<string, unknown>;
    app.ExportToFile = async (f: string, p: string) => { window.__calls.push(["ExportToFile", f, p]); };
  });
  // The file extension picks the format (Qt tooltip parity): .txt → text.
  await page.click("#favourites-page button:has-text('Export')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "ExportToFile" && c[1] === "text" && c[2] === "/tmp/bookmarks.txt")).toBe(true);
  await expect(page.locator("#bookmark-status")).toContainText("Exported to");
});
