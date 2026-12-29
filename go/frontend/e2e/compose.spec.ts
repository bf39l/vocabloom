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
} } };
window.runtime = {
  EventsOn: (name, cb) => { if (name === "compose-reasoning") window.__emitComposeReasoning = cb; return () => {}; },
  __fire: (name, payload) => { if (name === "compose-reasoning" && window.__emitComposeReasoning) window.__emitComposeReasoning(payload); },
};
`;

test.beforeEach(async ({ page }) => {
  await page.addInitScript(STUB);
  await page.goto("/");
});

test("compose streams thinking deltas then shows the result", async ({ page }) => {
  await page.fill("#compose-input", "draft my reply about the quote");
  await page.click("#compose-conversation >> xpath=../..//button[text()='Compose']");
  // Thinking section fills from streamed events.
  await expect(page.locator("#compose-conversation details pre")).toHaveText("step-1-2");
  await expect(page.locator("#compose-conversation p", { hasText: "Provenance:" })).toContainText("AI-generated — unverified");
  await expect(page.locator("#compose-conversation p", { hasText: "polished reply" })).toBeVisible();
});

test("conversation seeds once from persistent rewrite history", async ({ page }) => {
  await page.evaluate(() => {
    const app = window.go!.main!.App as Record<string, unknown>;
    app.ListRewrites = async () => [
      { original_text: "older message", tone: "neutral", rewritten: "older reply" },
    ];
  });
  // Re-navigate so the mount-time seed runs against the extended stub.
  await page.goto("/");
  await expect(page.locator("#compose-conversation p", { hasText: "You (neutral): older message" })).toBeVisible();
  await expect(page.locator("#compose-conversation p", { hasText: "older reply" })).toBeVisible();
  await page.click("#compose-conversation button:has-text('Refine')");
  await expect(page.locator("#compose-input")).toHaveValue("older message");
});
