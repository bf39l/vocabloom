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

test("compose streams thinking deltas then shows Slack-style rows", async ({ page }) => {
  await page.fill("#compose-input", "draft my reply about the quote");
  await page.locator("#compose-page button", { hasText: "Generate" }).click();
  // Final thinking frame holds the streamed deliberation (collapsed by default).
  await expect(page.locator("#compose-conversation details.thinking-process pre").last()).toHaveText("step-1-2");
  await expect(page.locator("#compose-conversation details summary").last()).toContainText("Thinking process ▸");
  // Slack-style rows: bold sender header + body, no per-message provenance line.
  await expect(page.locator(".compose-message-meta strong", { hasText: "AI-generated — unverified" }).last()).toBeVisible();
  await expect(page.locator(".compose-message-body", { hasText: "polished reply" })).toBeVisible();
});

test("conversation seeds once from persistent rewrite history (Slack rows)", async ({ page }) => {
  // The seed runs at mount against the file-level stub; no re-navigation needed.
  await expect(page.locator(".compose-message-meta strong", { hasText: "You · neutral" })).toBeVisible();
  await expect(page.locator(".compose-message-body", { hasText: "older message" })).toBeVisible();
  await expect(page.locator(".compose-message-body", { hasText: "older reply" })).toBeVisible();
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
  // No dead entry is left in the conversation (rows are added only on success).
  await expect(page.locator(".compose-message-body", { hasText: "test" })).toHaveCount(0);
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
    result: { original_text: "live stream test", tone: "neutral", rewritten: "done", note: null, status: "found", cached: false },
    provenance_label: "AI-generated — unverified",
  }));
  await expect(page.locator("#compose-conversation details summary").last()).toContainText("Thinking process ▸");
  await expect(page.locator(".compose-message-body", { hasText: "done" })).toBeVisible();
});
