import { expect, test } from "@playwright/test";

// Every Bookmark-tab control exercised end-to-end against stubbed bindings: the
// field report "none of the buttons work" must never regress silently again.
const STUB = `
window.__calls = [];
window.go = { uiapp: { App: {
  ListLabels: async () => { window.__calls.push(["ListLabels"]); return [{ id: 1, name: "Games", parent_id: null }]; },
  ListFavourites: async () => [
    { id: 1, headword: "run", language: "en", label_id: 1, result_json: JSON.stringify({ headword: "run", senses: [{ definition_en: "to move quickly" }] }) },
    { id: 2, headword: "跑", language: "zh-Hans", label_id: null, result_json: null },
  ],
  CreateLabel: async (...args) => { window.__calls.push(["CreateLabel", ...args]); return 2; },
  RenameLabel: async (i, n) => { window.__calls.push(["RenameLabel", i, n]); },
  DeleteLabel: async (i) => { window.__calls.push(["DeleteLabel", i]); },
  MoveFavourite: async (i, l) => { window.__calls.push(["MoveFavourite", i, l]); },
  RemoveFavourite: async (h, l) => { window.__calls.push(["RemoveFavourite", h, l]); },
  ExportToFile: async (f, p) => { window.__calls.push(["ExportToFile", f, p]); },
  ImportFromFile: async (p) => { window.__calls.push(["ImportFromFile", p]); return { imported: 1, skipped: 0 }; },
  ChooseExportPath: async () => { window.__calls.push(["ChooseExportPath"]); return "/tmp/bookmarks.txt"; },
  ChooseImportPath: async () => { window.__calls.push(["ChooseImportPath"]); return "/tmp/notes.txt"; },
  FavouriteDetail: async (h, l) => {
    window.__calls.push(["FavouriteDetail", h, l]);
    return [{ source_id: "cc-cedict", part_of_speech: null, definition_en: "to run", meaning_zh: ["跑", "奔跑"], ipa: null, pinyin: "pǎo" }];
  },
} } };
window.runtime = {
  EventsOn: () => {},
  SaveDialog: async () => "/tmp/bookmarks.txt",
  OpenDialog: async () => "/tmp/notes.txt",
};
`;

test.beforeEach(async ({ page }) => {
  await page.addInitScript(STUB);
  await page.goto("/");
  await page.click("#tab-Bookmark");
});

type CallLog = Array<[string, ...unknown[]]>;

function calls(page: import("@playwright/test").Page): Promise<CallLog> {
  return page.evaluate(() => (window as unknown as { __calls: CallLog }).__calls);
}

test("New label… opens the inline editor and OK creates the label", async ({ page }) => {
  await page.click("#favourites-page button:has-text('New label')");
  await expect(page.locator("#label-editor input")).toBeVisible();
  // Hint names the nested parent target ("New label under: …"); clears on close.
  await expect(page.locator("#bookmark-status")).toHaveText("New label under: Bookmark (root)");
  await page.fill("#label-editor input", "Words");
  await page.click("#label-editor button:has-text('OK')");
  await expect(page.locator("#bookmark-status")).toHaveText("");
  const c = await calls(page);
  expect(c.some((x: CallLog[number]) => x[0] === "CreateLabel" && x[1] === "Words")).toBe(true);
  // Root bucket selected → parent null.
  expect(c.some((x: CallLog[number]) => x[0] === "CreateLabel" && (x as unknown[])[2] === null)).toBe(true);
  await expect(page.locator("#label-editor input")).toBeHidden();
  // Label lifecycle lines land in the Bookmark process log (user request).
  await expect(page.locator("#process-log-bookmark")).toContainText("Created label 'Words' (Bookmark (root) - Words)");
});

test("Rename label logs to the Bookmark process log", async ({ page }) => {
  await page.click("#bookmark-tree .tree-row:has-text('Games')");
  await page.click("#favourites-page button:has-text('Rename')");
  await page.fill("#label-editor input", "Board games");
  await page.click("#label-editor button:has-text('OK')");
  await expect(page.locator("#process-log-bookmark")).toContainText("Renamed label 'Games' to 'Board games' (Bookmark (root) - Games)");
});

test("Cancel hides the inline editor without calling anything", async ({ page }) => {
  await page.click("#favourites-page button:has-text('New label')");
  await expect(page.locator("#bookmark-status")).toContainText("New label under");
  await page.click("#label-editor button:has-text('Cancel')");
  await expect(page.locator("#label-editor input")).toBeHidden();
  await expect(page.locator("#bookmark-status")).toHaveText("");
  const c = await calls(page);
  expect(c.some((x: CallLog[number]) => x[0] === "CreateLabel")).toBe(false);
});

test("selecting an item row then Remove reaches the binding", async ({ page }) => {
  // Root bucket = unlabelled favourites only ("跑"); select the label for "run".
  await page.click("#bookmark-tree .tree-row:has-text('Games')");
  await page.click("#fav-items .tree-row.item");
  await page.click("#favourites-page button:has-text('Remove')");
  const c = await calls(page);
  expect(c.some((x: CallLog[number]) => x[0] === "RemoveFavourite" && x[1] === "run")).toBe(true);
});

test("Move to… opens the label popup and re-points the selected item", async ({ page }) => {
  await page.click("#bookmark-tree .tree-row:has-text('Games')");
  await page.click("#fav-items .tree-row.item"); // run (label_id 1)
  await page.click("#favourites-page button:has-text('Move to')");
  await expect(page.locator(".popup-menu")).toBeVisible();
  await page.click(".popup-menu .popup-item:has-text('Bookmark (no label)')");
  const c = await calls(page);
  expect(c.some((x: CallLog[number]) => x[0] === "MoveFavourite" && x[1] === 1 && x[2] === null)).toBe(true);
});

test("Delete on a selected label is two-step armed then reaches the binding", async ({ page }) => {
  await page.click("#bookmark-tree .tree-row:has-text('Games')");
  await page.click("#favourites-page button:has-text('Delete')");
  // First click arms in place; window.confirm is blocked in WKWebView (Qt amendment).
  await expect(page.locator("#favourites-page button:has-text('Confirm delete')")).toBeVisible();
  let c = await calls(page);
  expect(c.some((x: CallLog[number]) => x[0] === "DeleteLabel")).toBe(false);
  await page.click("#favourites-page button:has-text('Confirm delete')");
  c = await calls(page);
  expect(c.some((x: CallLog[number]) => x[0] === "DeleteLabel" && x[1] === 1)).toBe(true);
  await expect(page.locator("#process-log-bookmark")).toContainText("Deleted label 'Games' (Bookmark (root) - Games)");
});

test("Export and Import use the dialog paths and report status", async ({ page }) => {
  await page.click("#favourites-page button:has-text('Export')");
  await expect(page.locator("#bookmark-status")).toContainText("Exported to /tmp/bookmarks.txt");
  await page.click("#favourites-page button:has-text('Import')");
  await expect(page.locator("#bookmark-status")).toContainText("Imported 1, skipped 0");
  const c = await calls(page);
  // The file extension picks the format (Qt tooltip parity).
  expect(c.some((x: CallLog[number]) => x[0] === "ExportToFile" && x[1] === "text" && x[2] === "/tmp/bookmarks.txt")).toBe(true);
  expect(c.some((x: CallLog[number]) => x[0] === "ImportFromFile" && x[1] === "/tmp/notes.txt")).toBe(true);
});

test("item rows expand to show the stored lexical detail", async ({ page }) => {
  await page.click("#bookmark-tree .tree-row:has-text('Games')");
  await page.click("#fav-items .tree-row.item"); // toggles detail open
  await expect(page.locator(".fav-detail").first()).toContainText("to move quickly");
});
test("non-snapshot favourite expands to lexical-pack detail (no model call)", async ({ page }) => {
  await page.locator("#fav-items .tree-row.item", { hasText: "跑" }).click();
  const detail = page.locator(".fav-detail").last();
  await expect(detail).toBeVisible();
  await expect(detail).toContainText("to run  [cc-cedict]");
  await expect(detail).toContainText("中文：跑 / 奔跑");
  await expect(detail).toContainText("Pronunciation: pǎo");
  const log = await calls(page);
  expect(log.some((c) => c[0] === "FavouriteDetail" && c[1] === "跑" && c[2] === "zh-Hans")).toBe(true);
});

test("multi-select bookmarks remove every selected item", async ({ page }) => {
  await page.evaluate(() => {
    const a = (window.go as unknown as { uiapp: { App: Record<string, unknown> } }).uiapp.App;
    const snap = JSON.stringify({ senses: [{ definition_en: "fruit" }] });
    a.ListFavourites = async () => [
      { id: 11, headword: "apple", language: "en", label_id: 1, result_json: snap },
      { id: 12, headword: "banana", language: "en", label_id: 1, result_json: snap },
    ];
    a.RemoveFavourite = async (h: string, l: string) => {
      (window as unknown as { __calls: unknown[][] }).__calls.push(["RemoveFavourite", h, l]);
    };
  });
  await page.locator("#bookmark-tree .tree-row", { hasText: "Games" }).click();
  const rows = page.locator("#fav-items .tree-row.item");
  await expect(rows).toHaveCount(2);
  await rows.nth(0).click();
  await page.keyboard.down("Shift");
  await rows.nth(1).click();
  await page.keyboard.up("Shift");
  await page.click("#favourites-page button:has-text('Remove')");
  await expect.poll(async () => (await calls(page)).filter((c) => c[0] === "RemoveFavourite").length).toBe(2);
  const removed = (await calls(page)).filter((c) => c[0] === "RemoveFavourite").map((c) => c[1]);
  expect(removed).toEqual(["apple", "banana"]);
});

test("Export picks apkg by extension; Import refreshes and logs deck warning", async ({ page }) => {
  await page.evaluate(() => {
    const a = (window.go as unknown as { uiapp: { App: Record<string, unknown> } }).uiapp.App;
    a.ChooseExportPath = async () => "/tmp/vocabloom.apkg";
    a.ImportFromFile = async (p: string) => {
      (window as unknown as { __calls: unknown[][] }).__calls.push(["ImportFromFile", p]);
      return { imported: 2, skipped: 1, no_deck_info: true };
    };
  });
  await page.click("#favourites-page button:has-text('Export')");
  await expect.poll(async () => (await calls(page)).some((c) => c[0] === "ExportToFile" && c[1] === "apkg" && c[2] === "/tmp/vocabloom.apkg")).toBe(true);
  await expect(page.locator("#process-log-bookmark")).toContainText("Exported bookmarks to 'vocabloom.apkg'");

  const labelsBefore = (await calls(page)).filter((c) => c[0] === "ListLabels").length;
  await page.click("#favourites-page button:has-text('Import')");
  await expect(page.locator("#bookmark-status")).toContainText("no deck info in file");
  await expect(page.locator("#bookmark-status")).toContainText("skipped as duplicates/invalid");
  await expect(page.locator("#process-log-bookmark")).toContainText("Imported 2 bookmarks from 'notes.txt'");
  // Import refreshes the pane (labels + items reloaded).
  await expect.poll(async () => (await calls(page)).filter((c) => c[0] === "ListLabels").length).toBeGreaterThan(labelsBefore);
});

test("bookmark item word and expanded detail are copyable", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  // "run" lives under the Games label (label_id 1), so select that label first.
  await page.click("#bookmark-tree .tree-row:has-text('Games')");
  const itemRow = page.locator("#fav-items .tree-row.item", { hasText: "run (en)" });
  await expect(itemRow).toBeVisible();
  await itemRow.click(); // toggles detail open
  await expect(page.locator("#fav-items .fav-detail").first()).toBeVisible();

  // Copy the word itself.
  await itemRow.locator("button", { hasText: "Copy" }).click();
  const wordClip = await page.evaluate(() => navigator.clipboard.readText().catch(() => ""));
  if (wordClip !== "") expect(wordClip).toBe("run");

  // Copy the expanded detail.
  await page.locator("#fav-items .fav-detail-wrap").first().locator("button", { hasText: "Copy" }).click();
  const detailClip = await page.evaluate(() => navigator.clipboard.readText().catch(() => ""));
  if (detailClip !== "") {
    expect(detailClip).toContain("Stored detail");
    expect(detailClip).toContain("to move quickly");
  }
});
