import { expect, test } from "@playwright/test";

// About dialog: opened from the native "About Vocabloom" menu item, which the Go
// side delivers as an "open-about" runtime event (no clickable button in the DOM).
const STUB = `
window.__events = {};
window.go = { main: { App: {
  Version: async () => "0.2.0",
} } };
window.runtime = {
  EventsOn: (name, cb) => { window.__events[name] = cb; return () => {}; },
  __fire: (name, payload) => { if (window.__events[name]) window.__events[name](payload); },
};
`;

test.beforeEach(async ({ page }) => {
  await page.addInitScript(STUB);
  await page.goto("/");
});

test("About Vocabloom shows icon, name, version and copyright, and closes", async ({ page }) => {
  await page.evaluate(() => (window as unknown as { runtime: { __fire: (n: string) => void } }).runtime.__fire("open-about"));
  await expect(page.locator("#about-overlay")).toBeVisible();
  await expect(page.locator("#about-dialog")).toContainText("Vocabloom");
  await expect(page.locator("#about-version")).toHaveText("Version 0.2.0");
  await expect(page.locator("#about-dialog")).toContainText("Copyright © 2026 Vocabloom contributors");
  const icon = page.locator("#about-dialog .about-icon");
  await expect(icon).toBeVisible();

  // Escape closes.
  await page.keyboard.press("Escape");
  await expect(page.locator("#about-overlay")).toBeHidden();

  // Reopen and close via the cross button.
  await page.evaluate(() => (window as unknown as { runtime: { __fire: (n: string) => void } }).runtime.__fire("open-about"));
  await expect(page.locator("#about-overlay")).toBeVisible();
  await page.click("#about-close");
  await expect(page.locator("#about-overlay")).toBeHidden();
});
