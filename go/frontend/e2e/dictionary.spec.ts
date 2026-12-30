import { expect, test } from "@playwright/test";

const STUB = `
window.__calls = [];
window.go = { main: { App: {
  ListFavourites: async () => { window.__calls.push(["ListFavourites"]); return []; },
  ListLabels: async () => [{ id: 1, name: "Games", parent_id: null }],
  AddFavourite: async (...args) => { window.__calls.push(["AddFavourite", ...args]); },
  RemoveFavourite: async (h, l) => { window.__calls.push(["RemoveFavourite", h, l]); },
  Lookup: async () => ({
    result: { query: "run", headword: "run", status: "found",
      senses: [{ definition_en: "to move quickly on foot", meaning_zh: ["跑", "奔跑"] }],
      ipa: "/rʌn/", pinyin: null, examples: [], origins: [{ kind: "lexicon" }], caveat: null, cached: false },
    provenance_label: "Verified local dictionary data",
  }),
  Translate: async () => ({ result: { source_text: "hello", translation: "你好", status: "found", cached: false }, provenance_label: "AI-generated — unverified" }),
  Pronunciations: async () => [{ variant: "us", ext: ".ogg", license_short: "CC BY-SA 4.0", artist: "Speaker", local_path: "/tmp/x.ogg" }],
  AudioDataURL: async () => "data:audio/ogg;base64,b2dn",
  AudioEnabled: async () => window.__audioEnabled ?? false,
  SetAudioEnabled: async (v) => { window.__audioEnabled = v; window.__calls.push(["SetAudioEnabled", v]); },
  CancelLookup: async () => {},
  CancelTranslate: async () => {},
  Examples: async () => [],
  ListHistory: async () => (window.__history ?? []),
} } };
window.runtime = { EventsOn: (name, cb) => { window.__emitLog = cb; return () => {}; } };
`;

test.beforeEach(async ({ page }) => {
  await page.addInitScript(STUB);
  await page.goto("/");
});

test("dictionary view renders senses and provenance label", async ({ page }) => {
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#dictionary-results h2")).toHaveText("run");
  // Status + provenance share the bottom footer (user request).
  const footer = page.locator("#dictionary-results .result-footer");
  await expect(footer).toContainText("[found] · Provenance: Verified local dictionary data");
  // The footer is the LAST child of the result frame.
  const isLast = await page.locator("#dictionary-results").evaluate((el) => {
    const last = el.lastElementChild;
    return last?.classList.contains("result-footer") ?? false;
  });
  expect(isLast).toBe(true);
  const sense = page.locator("#dictionary-results p", { hasText: "to move quickly on foot" });
  await expect(sense).toBeVisible();
  expect((await sense.innerText()).trim()).toBe(
    "Definitions\n  to move quickly on foot\n\n中文\n  跑\n  奔跑",
  );
});

test("copy button flashes Copied and writes clipboard", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  // Wait for the committed result render before interacting (plan §5: async
  // assertions wait on committed state, never sleeps).
  await page.waitForSelector("#dictionary-results h2");
  // Copy lives in the action row beside ☆ Bookmark/Cancel (Qt parity).
  const copy = page.locator("#copy-result");
  await copy.click();
  // Sample the flash immediately: toHaveText's polling interval can miss a
  // 1200 ms confirmation window entirely (measured flake, 2026-12-30).
  const flashed = await page.evaluate(() => document.querySelector("#copy-result")?.textContent);
  expect(flashed).toBe("Copied");
  const clip = await page.evaluate(() => navigator.clipboard.readText().catch(() => ""));
  // Headless shells may refuse clipboard reads even with granted permissions;
  // the flash assertion above is the UX contract, this verifies the payload when available.
  if (clip !== "") expect(clip).toContain("run  [found]");
});

test("process log panel toggles and receives emitted lines", async ({ page }) => {
  // Per-tab panels: the Lookup tab owns dictionary/translate lines.
  const toggle = page.locator("#dictionary-page button", { hasText: "Process log" });
  await expect(page.locator("#process-log-lookup")).toBeHidden();
  await toggle.click();
  await expect(page.locator("#process-log-lookup")).toBeVisible();
  await page.evaluate(() => window.__emitLog?.("dictionary: found"));
  await expect(page.locator("#process-log-lookup")).toContainText("dictionary: found");
  // Lifecycle lines from view handlers land in the same panel (no Go event needed).
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#process-log-lookup")).toContainText("Submitted lookup 'run'");
  // Log text is user-selectable (WKWebView needs explicit user-select on read-only
  // content) and the native Edit menu restores keyboard ⌘C/⌘V.
  const select = await page.locator("#process-log-lookup").evaluate((el) => getComputedStyle(el).userSelect);
  expect(["text", "auto"]).toContain(select);
  // Every line carries a human-readable timestamp prefix (HH:MM:SS · …).
  const logText = await page.locator("#process-log-lookup").textContent();
  expect(logText ?? "").toMatch(/\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} · dictionary: Submitted lookup 'run'/);
});

test("star bookmark adds the current headword as a favourite", async ({ page }) => {
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#dictionary-results h2")).toContainText("run");
  await page.click("#dictionary-page button:has-text('Bookmark')");
  // Label picker popup (Qt QMenu parity): pick a concrete label.
  await expect(page.locator("#bookmark-menu")).toBeVisible();
  await page.click("#bookmark-menu .popup-item:has-text('Games')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "AddFavourite" && c[1] === "run" && c[5] === 1)).toBe(true);
  // Bookmarked state is visible: ★ text plus the yellow class (user request).
  const btn = page.locator("#dictionary-page button:has-text('Bookmarked')");
  await expect(btn).toHaveClass(/bookmarked/);
});

test("bookmark picker offers Remove bookmark once bookmarked", async ({ page }) => {
  // The stub returns an empty favourite list; simulate an existing bookmark.
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    a.ListFavourites = async () => [{ id: 9, headword: "run", language: "en", label_id: null }];
  });
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#dictionary-results h2")).toContainText("run");
  await page.click("#dictionary-page button:has-text('Bookmark')");
  await page.click("#bookmark-menu .popup-item:has-text('Remove bookmark')");
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "RemoveFavourite" && c[1] === "run")).toBe(true);
  await expect(page.locator("#dictionary-page button:has-text('★')")).toHaveCount(0);
});

test("lookup offers a Stop control while a lookup is in flight", async ({ page }) => {
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    a.Lookup = () => new Promise(() => {}); // never resolves: stay in flight
  });
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#dictionary-page button:has-text('Stop')")).toBeVisible();
});

test("hello and one render as sectioned cards (real ECDICT data)", async ({ page }) => {
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    const views: Record<string, unknown> = {
      hello: {
        result: { query: "hello", headword: "hello", status: "found",
          senses: [{ definition_en: "n. an expression of greeting", meaning_zh: ["interj. 喂, 嘿"] }],
          ipa: "hә'lәu", pinyin: null, examples: [], origins: [{ kind: "lexicon" }], caveat: null, cached: false },
        provenance_label: "Verified local dictionary data",
      },
      one: {
        result: { query: "one", headword: "one", status: "found",
          senses: [{
            definition_en: "n. the smallest whole number or a numeral representing this number\n" +
              "n. a single person or thing\n" +
              "s. used of a single unit or thing; not two or more\n" +
              "s. having the indivisible character of a unit",
            meaning_zh: ["n. 一(个)", "pron. 一, 任何人", "num. 一, 一个", "a. 一致的, 完整的"],
          }],
          ipa: "wʌn", pinyin: null, examples: [], origins: [{ kind: "lexicon" }], caveat: null, cached: false },
        provenance_label: "Verified local dictionary data",
      },
    };
    a.Lookup = async (query: string) => views[query] ?? views.hello;
    a.Examples = async (headword: string) =>
      headword === "hello"
        ? [{ english: "She greeted me with a cheerful hello.", chinese: "她用愉快的问候和我打招呼。", generated: true }]
        : [];
  });

  await page.fill("#dictionary-input", "hello");
  await page.press("#dictionary-input", "Enter");
  const hello = page.locator("#dictionary-results p", { hasText: "expression of greeting" });
  await expect(hello).toBeVisible();
  expect((await hello.innerText()).trim()).toBe(
    "Definitions\n  n. an expression of greeting\n\n中文\n  interj. 喂, 嘿",
  );
  const helloExamples = page.locator("#lookup-examples p");
  await expect(helloExamples).toBeVisible();
  expect((await helloExamples.innerText()).trim()).toBe(
    "Examples (AI-generated — unverified)\n" +
      "  • She greeted me with a cheerful hello. — 她用愉快的问候和我打招呼。",
  );

  await page.fill("#dictionary-input", "one");
  await page.press("#dictionary-input", "Enter");
  const one = page.locator("#dictionary-results p", { hasText: "smallest whole number" });
  await expect(one).toBeVisible();
  expect((await one.innerText()).trim()).toBe(
    "Definitions\n" +
      "  n. the smallest whole number or a numeral representing this number\n" +
      "  n. a single person or thing\n" +
      "  s. used of a single unit or thing; not two or more\n" +
      "  s. having the indivisible character of a unit\n" +
      "\n" +
      "中文\n" +
      "  n. 一(个)\n" +
      "  pron. 一, 任何人\n" +
      "  num. 一, 一个\n" +
      "  a. 一致的, 完整的",
  );
  // Empty background examples produce no section (honest degrade).
  await expect(page.locator("#lookup-examples p")).toHaveCount(0);
});

test("expanded history panel auto-updates after a lookup", async ({ page }) => {
  await page.evaluate(() => { (window as unknown as { __history: unknown[] }).__history = []; });
  await page.click("#history-page > button:has-text('History')"); // expand (empty)
  await expect(page.locator("#history-list p")).toHaveCount(0);
  // The store now records the lookup; the panel must refresh without collapsing.
  await page.evaluate(() => {
    (window as unknown as { __history: unknown[] }).__history = [
      { id: 1, query: "run", kind: "lookup", status: "found", created_at_utc: "2026-12-30T01:02:00Z" },
    ];
  });
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#history-list p")).toContainText("[lookup] run [found]");
});

test("merged input smart-routes sentence-like text to translation", async ({ page }) => {
  // Sentence-like (comma + >3 words) routes to translation per route_input.
  await page.fill("#dictionary-input", "hello, how are you today?");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#dictionary-results p").filter({ hasText: "你好" })).toBeVisible();
});

test("Clear empties lookup input/output and discards in-flight results", async ({ page }) => {
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#dictionary-results h2")).toHaveText("run");
  await page.click("#clear-lookup");
  expect(await page.inputValue("#dictionary-input")).toBe("");
  expect(await page.locator("#dictionary-results").evaluate((el) => el.textContent)).toBe("");
  expect(await page.locator("#lookup-status").evaluate((el) => el.textContent)).toBe("");

  // Clear during an in-flight lookup cancels it and ignores the late response.
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    a.Lookup = () => new Promise((resolve) => {
      (window as unknown as { __resolveLookup: (v: unknown) => void }).__resolveLookup = resolve;
    });
  });
  await page.fill("#dictionary-input", "pending");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#dictionary-results")).toContainText("Looking up");
  await page.click("#clear-lookup");
  expect(await page.inputValue("#dictionary-input")).toBe("");
  await expect(page.locator("#dictionary-page button:has-text('Stop')")).toBeHidden();
  await page.evaluate(() => (window as unknown as { __resolveLookup: (v: unknown) => void }).__resolveLookup({
    result: {
      query: "pending", headword: "pending", status: "found",
      senses: [{ definition_en: "late result" }], ipa: null, pinyin: null, examples: [],
      origins: [{ kind: "lexicon" }], caveat: null, cached: false,
    },
    provenance_label: "Verified local dictionary data",
  }));
  await page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 20)));
  expect(await page.locator("#dictionary-results").evaluate((el) => el.textContent)).toBe("");
});

test("Pronounce reacts on the initial pointer press, not only after focus", async ({ page }) => {
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  const pronounce = page.locator("#audio-clips button", { hasText: "Pronounce" });
  await expect(pronounce).toBeVisible();
  const box = await pronounce.boundingBox();
  if (!box) throw new Error("no pronounce bounding box");
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  // The first press already replaces the button with the consent prompt.
  await expect(page.locator("#audio-clips .confirm-message")).toBeVisible();
  await page.mouse.up();
});

test("resolving examples does not swallow the first Pronounce click", async ({ page }) => {
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    a.Examples = () => new Promise((resolve) => {
      (window as unknown as { __resolveExamples: (v: unknown) => void }).__resolveExamples = resolve;
    });
  });
  await page.fill("#dictionary-input", "hello");
  await page.press("#dictionary-input", "Enter");
  const pronounce = page.locator("#audio-clips button", { hasText: "Pronounce" });
  await expect(pronounce).toBeVisible();
  const box = await pronounce.boundingBox();
  if (!box) throw new Error("no pronounce bounding box");
  // Press the pointer down BEFORE the background examples land.
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.evaluate(() =>
    (window as unknown as { __resolveExamples: (v: unknown) => void }).__resolveExamples([
      { english: "She greeted me with a cheerful hello.", chinese: "她说你好。", generated: true },
    ]),
  );
  await expect(page.locator("#lookup-examples p")).toBeVisible();
  await page.mouse.up();
  // The button must not have moved under the pointer: the click registers and
  // opens the consent prompt (audio_enabled is false in the stub).
  await expect(page.locator("#audio-clips .confirm-message")).toBeVisible();
});

test("pronounce control follows the Python consent flow", async ({ page }) => {
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  // Verified lexical hit renders a single 🔊 Pronounce button (no auto fetch).
  const pronounce = page.locator("#audio-clips button", { hasText: "Pronounce" });
  await expect(pronounce).toBeVisible();
  // One click opens the explicit Wikimedia consent prompt (Yes/No), Python parity.
  await pronounce.click();
  await expect(page.locator("#audio-clips .confirm-message")).toContainText("Wikimedia Commons");
  await page.locator("#audio-clips button", { hasText: "Yes" }).click();
  // Variant playback buttons appear once clips resolve (ADR-0007).
  await expect(page.locator("#audio-clips button", { hasText: "🔊 US" })).toBeVisible();
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "SetAudioEnabled" && c[1] === true)).toBe(true);
  // The fetch task lands in the Lookup process log (Started + Completed).
  await expect(page.locator("#process-log-lookup")).toContainText("Started pronunciation fetch for 'run'");
  await expect(page.locator("#process-log-lookup")).toContainText("Completed pronunciation for 'run' (US");
  // After consent is stored, a fresh result fetches in a single click (no prompt).
  await page.fill("#dictionary-input", "yarn");
  await page.press("#dictionary-input", "Enter");
  // Hold the fetch open to prove the button shows a disabled busy state.
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    a.Pronunciations = () => new Promise((resolve) => {
      (window as unknown as { __resolveAudio: (v: unknown) => void }).__resolveAudio = resolve;
    });
  });
  await page.locator("#audio-clips button", { hasText: "Pronounce" }).click();
  const busy = page.locator("#audio-clips button", { hasText: "Fetching…" });
  await expect(busy).toBeVisible();
  await expect(busy).toBeDisabled();
  await page.evaluate(() => (window as unknown as { __resolveAudio: (v: unknown) => void }).__resolveAudio([
    { variant: "us", ext: ".ogg", license_short: "CC BY-SA 4.0", artist: "Speaker", local_path: "/tmp/x.ogg" },
  ]));
  await expect(page.locator("#audio-clips button", { hasText: "🔊 US" })).toBeVisible();
});

test("translation auto-swaps direction by script, shows note/caveat and copies them", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    const args: unknown[][] = [];
    (window as unknown as { __translateArgs: unknown[][] }).__translateArgs = args;
    a.Translate = async (txt: string, src: string, tgt: string) => {
      args.push([txt, src, tgt]);
      return {
        result: {
          source_text: txt, translation: "你好世界", note: "typo corrected: hello world today",
          caveat: "AI-generated explanation", status: "found", cached: false, evidence_kind: "ai_generated",
        },
        provenance_label: "AI-generated — unverified",
      };
    };
  });
  await page.selectOption("#direction-select", "zh-Hans|en");
  await page.fill("#dictionary-input", "This is a full sentence.");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#dictionary-results p", { hasText: "你好世界" })).toBeVisible();
  const args = await page.evaluate(() => (window as unknown as { __translateArgs: unknown[][] }).__translateArgs);
  expect(args[0]).toEqual(["This is a full sentence.", "en", "zh-Hans"]);
  const texts = await page.locator("#dictionary-results p").allInnerTexts();
  expect(texts.findIndex((x) => x.startsWith("Note:"))).toBeLessThan(texts.findIndex((x) => x.includes("你好世界")));
  await expect(page.locator("#dictionary-results")).toContainText("Caveat: AI-generated explanation");
  await expect(page.locator("#process-log-lookup")).toContainText("Adjusted translation direction");
  await page.click("#copy-result");
  const clip = await page.evaluate(() => navigator.clipboard.readText().catch(() => ""));
  if (clip !== "") {
    expect(clip).toContain("你好世界");
    expect(clip).toContain("Note: typo corrected");
    expect(clip).toContain("Caveat: AI-generated explanation");
  }
});

test("translation Stop calls CancelTranslate and marks the view Cancelled", async ({ page }) => {
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    const calls = (window as unknown as { __calls: unknown[][] }).__calls;
    a.CancelTranslate = async () => { calls.push(["CancelTranslate"]); };
    a.CancelLookup = async () => { calls.push(["CancelLookup"]); };
    a.Translate = () => new Promise(() => {});
  });
  await page.fill("#dictionary-input", "This is a full sentence.");
  await page.press("#dictionary-input", "Enter");
  const stop = page.locator("#dictionary-page button:has-text('Stop')");
  await expect(stop).toBeVisible();
  await stop.click();
  const calls = await page.evaluate(() => window.__calls);
  expect(calls.some((c) => c[0] === "CancelTranslate")).toBe(true);
  expect(calls.some((c) => c[0] === "CancelLookup")).toBe(false);
  await expect(page.locator("#lookup-status")).toHaveText("Cancelled");
  await expect(page.locator("#process-log-lookup")).toContainText("Cancelled translation");
});

test("failed lookup logs failure and disables Bookmark; not_found also disables it", async ({ page }) => {
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    a.Lookup = async () => { throw new Error("boom"); };
  });
  await page.fill("#dictionary-input", "run");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#lookup-status")).toContainText("Lookup failed:");
  await expect(page.locator("#process-log-lookup")).toContainText("dictionary: Failed lookup");
  await expect(page.locator("#dictionary-page button:has-text('Bookmark')")).toBeDisabled();
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    a.Lookup = async () => ({
      result: { query: "zzz", headword: "zzz", status: "not_found", senses: [], ipa: null, pinyin: null,
        examples: [], origins: [], caveat: "No local entry", cached: false },
      provenance_label: "No result",
    });
  });
  await page.fill("#dictionary-input", "zzz");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator("#dictionary-results h2")).toHaveText("zzz");
  await expect(page.locator("#dictionary-page button:has-text('Bookmark')")).toBeDisabled();
});

test("AI spelling suggestions show as Did you mean chips and re-lookup on click", async ({ page }) => {
  await page.evaluate(() => {
    const a = window.go!.main!.App as Record<string, unknown>;
    const calls: unknown[][] = [];
    (window as unknown as { __lookupArgs: unknown[][] }).__lookupArgs = calls;
    a.Lookup = async (q: string) => {
      calls.push([q]);
      if (q === "tesmony") {
        return {
          result: {
            query: q, headword: q, status: "not_found", senses: [], ipa: null, pinyin: null,
            examples: [], origins: [{ kind: "ai_generated" }],
            caveat: "No verified meaning found; the local model could not confirm this term.",
            suggestions: ["testimony", "testify"], cached: false,
          },
          provenance_label: "No result",
        };
      }
      return {
        result: {
          query: q, headword: q, status: "found",
          senses: [{ definition_en: "a formal statement", meaning_zh: ["证词"] }],
          ipa: null, pinyin: null, examples: [], origins: [{ kind: "lexicon" }], caveat: null, cached: false,
        },
        provenance_label: "Verified local dictionary data",
      };
    };
  });
  await page.fill("#dictionary-input", "tesmony");
  await page.press("#dictionary-input", "Enter");
  await expect(page.locator(".suggestion-row")).toContainText("Did you mean (AI-generated — unverified):");
  await expect(page.locator(".suggestion-chip")).toContainText(["testimony", "testify"]);
  await page.locator(".suggestion-chip", { hasText: "testimony" }).click();
  await expect(page.locator("#dictionary-input")).toHaveValue("testimony");
  await expect(page.locator("#dictionary-results")).toContainText("a formal statement");
  const calls = await page.evaluate(() => (window as unknown as { __lookupArgs: unknown[][] }).__lookupArgs);
  expect(calls).toEqual([["tesmony"], ["testimony"]]);
});
