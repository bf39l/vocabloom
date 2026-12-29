import { expect, test } from "@playwright/test";

const STUB = `
window.__emitComposeReasoning = null;
window.go = { main: { App: {
  Compose: async (ctx, text, tone) => {
    // Stream two reasoning deltas through the event channel mid-flight.
    window.runtime.__fire("compose-reasoning", "step-1");
    window.runtime.__fire("compose-reasoning", "-2");
    return { result: { rewritten: "polished reply for " + text, status: "found", cached: false }, provenance_label: "AI-generated — unverified" };
  },
  CancelCompose: async () => {},
  ListRewrites: async () => [
    { original_text: "older message", tone: "neutral", rewritten: "older reply" },
  ],
} } };
window.runtime = {
  EventsOn: (name, cb) => { if (name === "compose-reasoning") window.__emitComposeReasoning = cb; return () => {}; },
  __fire: (name, payload) => { if (name === "compose-reasoning" && window.__emitComposeReasoning) window.__emitComposeReasoning(payload); },
};
`;

test.beforeEach(async ({ page }) => {
  await page.addInitScript(STUB);
  await page.goto("/");
  await page.click("#tab-Compose");
});

test("compose streams thinking deltas then shows the result", async ({ page }) => {
  await page.fill("#compose-input", "draft my reply about the quote");
  await page.locator("#compose-page button", { hasText: "Generate" }).click();
  // Thinking section fills from streamed events.
  await expect(page.locator("#compose-conversation details pre")).toHaveText("step-1-2");
  // .last(): the seeded history bubble also carries a provenance line.
  await expect(page.locator("#compose-conversation p", { hasText: "Provenance:" }).last()).toContainText("AI-generated — unverified");
  await expect(page.locator("#compose-conversation p", { hasText: "polished reply" })).toBeVisible();
});

test("conversation seeds once from persistent rewrite history", async ({ page }) => {
  // The seed runs at mount against the file-level stub; no re-navigation needed.
  await expect(page.locator("#compose-conversation p", { hasText: "You (neutral): older message" })).toBeVisible();
  await expect(page.locator("#compose-conversation p", { hasText: "older reply" })).toBeVisible();
  await page.click("#compose-conversation button:has-text('Refine')");
  await expect(page.locator("#compose-input")).toHaveValue("older message");
});

test("unavailable result shows the caveat and removes the placeholder bubble", async ({ page }) => {
  // No AI backend configured: the binding answers NOT_FOUND with a caveat (honest
  // degradation). The status line must say so instead of an empty bubble.
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    a.Compose = async () => ({
      result: { rewritten: null, note: null, status: "not_found", cached: false, caveat: "No local model is available for rewriting." },
      provenance_label: "AI-generated — unverified",
    });
  });
  await page.fill("#compose-input", "test");
  await page.locator("#compose-page button", { hasText: "Generate" }).click();
  await expect(page.locator("#compose-status")).toHaveText("No local model is available for rewriting.");
  // The optimistic user bubble is removed so the chat is not left with a dead entry.
  await expect(page.locator("#compose-conversation p", { hasText: "You (neutral): test" })).toHaveCount(0);
});

test("clear history arms in place then wipes via the binding", async ({ page }) => {
  await page.evaluate(() => {
    (window.go!.main!.App as Record<string, unknown>).ClearRewriteHistory = async () => { (window as unknown as { __cleared: boolean }).__cleared = true; };
  });
  const clear = page.locator("#compose-page button", { hasText: "Clear history" });
  await clear.click();
  await expect(page.locator("#compose-page button", { hasText: "Confirm clear?" })).toBeVisible();
  // First click only arms — nothing reached the binding yet.
  expect(await page.evaluate(() => (window as unknown as { __cleared?: boolean }).__cleared ?? false)).toBe(false);
  await page.locator("#compose-page button", { hasText: "Confirm clear?" }).click();
  expect(await page.evaluate(() => (window as unknown as { __cleared?: boolean }).__cleared ?? false)).toBe(true);
});

test("found result renders rewritten text with provenance and Copy", async ({ page }) => {
  await page.fill("#compose-input", "hello");
  await page.locator("#compose-page button", { hasText: "Generate" }).click();
  await expect(page.locator("#compose-status")).toHaveText("");
  await expect(page.locator("#compose-conversation button", { hasText: "Copy" }).last()).toBeVisible();
});

test("thinking panel is visible and streams while generation is in flight", async ({ page }) => {
  // Hold the binding open so the live panel can be observed mid-flight.
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    a.Compose = () => new Promise((resolve) => {
      (window as unknown as { __resolveCompose: (v: unknown) => void }).__resolveCompose = resolve;
    });
  });
  await page.fill("#compose-input", "live stream test");
  await page.locator("#compose-page button", { hasText: "Generate" }).click();
  const details = page.locator("#compose-conversation details").last();
  await expect(details).toBeVisible(); // was hidden until completion
  await expect(details).toHaveAttribute("open", "");
  await page.evaluate(() => window.runtime.__fire("compose-reasoning", "delta-live"));
  await expect(details.locator("pre")).toHaveText("delta-live");
  await page.evaluate(() => (window as unknown as { __resolveCompose: (v: unknown) => void }).__resolveCompose({
    result: { rewritten: "done", note: null, status: "found", cached: false },
    provenance_label: "AI-generated — unverified",
  }));
  await expect(page.locator("#compose-conversation details summary").last()).toContainText("Thinking process ▸");
});
