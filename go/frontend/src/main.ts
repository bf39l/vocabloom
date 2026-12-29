// Vocabloom frontend entry: Dictionary + Translate views at parity with the Qt UI
// (plan §11): provenance labels arrive pre-computed from Go, copy buttons, cancel
// wiring and a capped process-log panel. Presentation only — no business logic here.

import "./style.css";
import { appendLog, copyText, formatSenses, type LookupResultView } from "./render";

interface LookupView {
  result: LookupResultView | null;
  provenance_label: string;
}

interface TranslateView {
  result: { source_text: string; translation?: string | null; note?: string | null; status: string; cached: boolean } | null;
  provenance_label: string;
}

declare global {
  interface Window {
    go?: { main?: { App?: Record<string, (...args: never[]) => Promise<unknown>> } };
    runtime?: {
      EventsOn(name: string, cb: (payload: unknown) => void): () => void;
      SaveDialog(options: unknown): Promise<string>;
      OpenDialog(options: unknown): Promise<string>;
    };
  }
}

interface ComposeView {
  result: { rewritten?: string | null; note?: string | null; status: string; cached: boolean } | null;
  provenance_label: string;
}

const app = () => window.go?.main?.App;

function el(tag: string, text?: string): HTMLElement {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

async function flashCopied(button: HTMLButtonElement): Promise<void> {
  const original = button.textContent ?? "";
  button.textContent = "Copied";
  window.setTimeout(() => {
    button.textContent = original;
  }, 1200);
}

function renderLookup(view: LookupView | null, error: string | null, host: HTMLElement): void {
  host.textContent = "";
  if (error) {
    host.appendChild(el("p", error));
    return;
  }
  if (!view || !view.result) {
    host.appendChild(el("p", "No result yet."));
    return;
  }
  const r = view.result;
  host.appendChild(el("h2", `${r.headword}  [${r.status}]`));
  host.appendChild(el("p", `Provenance: ${view.provenance_label}`));
  if (r.ipa) host.appendChild(el("p", `IPA: ${r.ipa}`));
  if (r.pinyin) host.appendChild(el("p", `Pinyin: ${r.pinyin}`));
  const senseLines = formatSenses(r.senses ?? []);
  for (const line of senseLines) host.appendChild(el("p", line));
  for (const example of r.examples ?? []) host.appendChild(el("p", `e.g. ${example.text}`));
  if (r.caveat) host.appendChild(el("p", `Caveat: ${r.caveat}`));

  const copy = el("button", "Copy") as HTMLButtonElement;
  copy.addEventListener("click", () => {
    // Flash first: the clipboard API can reject (permissions/headless), and the
    // confirmation must not depend on it succeeding.
    void flashCopied(copy);
    navigator.clipboard?.writeText(copyText(r.headword, r.status, senseLines, view.provenance_label)).catch(() => {});
  });
  host.appendChild(copy);

  // Pronunciation clips (ADR-0007): cache-first via the binding; honest empty when
  // unwired or consent-gated off. Clips play from data: URIs so user-data files
  // outside the embedded asset tree still work.
  const pronounce = el("button", "Pronounce") as HTMLButtonElement;
  const audioHost = el("div");
  audioHost.id = "audio-clips";
  pronounce.addEventListener("click", () => {
    void (async () => {
      const listApi = app()?.Pronunciations as ((ctx: unknown, h: string, l: string) => Promise<Array<{ variant: string; ext: string }>>) | undefined;
      const urlApi = app()?.AudioDataURL as ((clip: unknown) => Promise<string>) | undefined;
      if (!listApi || !urlApi) return;
      audioHost.textContent = "";
      const clips = await listApi(null, r.headword, "en");
      for (const clip of clips) {
        const url = await urlApi(clip);
        if (url === "") continue;
        const player = el("audio") as HTMLAudioElement;
        player.controls = true;
        player.src = url;
        player.title = `${r.headword} (${clip.variant})`;
        audioHost.appendChild(player);
      }
    })();
  });
  host.appendChild(pronounce);
  host.appendChild(audioHost);
}

function renderTranslate(view: TranslateView | null, error: string | null, host: HTMLElement): void {
  host.textContent = "";
  if (error) {
    host.appendChild(el("p", error));
    return;
  }
  if (!view || !view.result) {
    host.appendChild(el("p", "No translation yet."));
    return;
  }
  const r = view.result;
  host.appendChild(el("h2", `[${r.status}]`));
  host.appendChild(el("p", `Provenance: ${view.provenance_label}`));
  if (r.translation) host.appendChild(el("p", r.translation));
  if (r.note) host.appendChild(el("p", `Note: ${r.note}`));

  const copy = el("button", "Copy") as HTMLButtonElement;
  copy.addEventListener("click", () => {
    void flashCopied(copy);
    navigator.clipboard?.writeText(r.translation ?? "").catch(() => {});
  });
  host.appendChild(copy);
}

function buildView(name: string, run: (query: string) => Promise<void>, cancel: () => void): HTMLElement {
  const page = el("div");
  const input = el("input") as HTMLInputElement;
  input.id = `${name}-input`;
  input.placeholder = name === "dictionary" ? "Look up a word…" : "Type or paste text…";
  input.addEventListener("keydown", (e) => {
    if ((e as KeyboardEvent).key === "Enter") void run(input.value);
  });
  const submit = el("button", "Go");
  submit.addEventListener("click", () => void run(input.value));
  const cancelBtn = el("button", "Cancel");
  cancelBtn.addEventListener("click", cancel);
  const results = el("div");
  results.id = `${name}-results`;
  page.appendChild(input);
  page.appendChild(submit);
  page.appendChild(cancelBtn);
  page.appendChild(results);
  return page;
}

/** Compose chat view: bubbles + live thinking section fed by named events. */
function buildComposeView(root: HTMLElement): void {
  const page = el("div");
  const input = el("textarea") as HTMLTextAreaElement;
  input.id = "compose-input";
  input.rows = 4;
  input.placeholder = "Type or paste text to compose…";
  const toneSelect = el("select") as HTMLSelectElement;
  toneSelect.id = "compose-tone";
  for (const tone of ["neutral", "friendly", "formal"]) {
    const opt = el("option", tone) as HTMLOptionElement;
    opt.value = tone;
    toneSelect.appendChild(opt);
  }
  const send = el("button", "Compose");
  const cancelBtn = el("button", "Cancel");
  const conversation = el("div");
  conversation.id = "compose-conversation";

  let thinkingTarget: HTMLElement | null = null;
  // Seed conversation bubbles ONCE from persistent rewrite history (amendment
  // 2026-12-27). liveKeys guards the race where a fast live result lands before
  // the first history emission resolves — without it the just-recorded rewrite
  // would seed twice.
  const liveKeys = new Set<string>();
  let seeded = false;

  async function seedFromHistory(): Promise<void> {
    if (seeded) return;
    seeded = true;
    const api = app()?.ListRewrites as ((limit: number) => Promise<Array<{ original_text: string; tone: string; rewritten?: string | null }>>) | undefined;
    if (!api) return;
    const rows = await api(50);
    for (const row of rows.reverse()) { // oldest first reads naturally in chat order
      const key = `${row.original_text}|${row.tone}`;
      if (liveKeys.has(key)) continue;
      conversation.appendChild(el("p", `You (${row.tone}): ${row.original_text}`));
      const refine = el("button", "Refine");
      refine.addEventListener("click", () => {
        input.value = row.original_text;
        toneSelect.value = row.tone;
      });
      conversation.lastChild?.appendChild(refine);
      if (row.rewritten) {
        conversation.appendChild(el("p", `Vocabloom: ${row.rewritten}`));
        conversation.appendChild(el("p", "Provenance: AI-generated — unverified"));
      }
    }
  }

  send.addEventListener("click", () => {
    const text = input.value.trim();
    if (text === "") return;
    liveKeys.add(`${text}|${toneSelect.value}`);
    conversation.appendChild(el("p", `You (${toneSelect.value}): ${text}`));
    const bubble = el("div");
    const thinking = el("details");
    thinking.style.display = "none";
    const summary = el("summary", "Thinking…");
    const body = el("pre");
    thinking.appendChild(summary);
    thinking.appendChild(body);
    bubble.appendChild(thinking);
    conversation.appendChild(bubble);
    thinkingTarget = body;

    const api = app()?.Compose as ((ctx: unknown, text: string, tone: string) => Promise<ComposeView>) | undefined;
    if (!api) {
      bubble.appendChild(el("p", "Backend not connected — build with wails to enable compose."));
      return;
    }
    void api(null, text, toneSelect.value).then(
      (view) => {
        thinking.style.display = "";
        summary.textContent = "Thinking process";
        const label = el("p", `Provenance: ${view.provenance_label}`);
        bubble.appendChild(label);
        if (view.result?.rewritten) bubble.appendChild(el("p", view.result.rewritten));
        if (view.result?.note) bubble.appendChild(el("p", `Note: ${view.result.note}`));
      },
      (err: unknown) => {
        thinking.style.display = "";
        summary.textContent = "Thinking process";
        bubble.appendChild(el("p", String(err)));
      },
    );
  });

  cancelBtn.addEventListener("click", () => void (app()?.CancelCompose as (() => Promise<void>) | undefined)?.());

  // Live thinking deltas arrive as named events while a compose is in flight.
  window.runtime?.EventsOn("compose-reasoning", (payload) => {
    if (thinkingTarget && typeof payload === "string") {
      thinkingTarget.textContent = (thinkingTarget.textContent ?? "") + payload;
    }
  });

  page.appendChild(input);
  page.appendChild(toneSelect);
  page.appendChild(send);
  page.appendChild(cancelBtn);
  page.appendChild(conversation);
  root.appendChild(page);
  void seedFromHistory();
}

/** History view: newest-first rows, kind filter, literal search, delete/clear. */
function buildHistoryView(root: HTMLElement): void {
  const page = el("div");
  page.id = "history-page";
  const kindSelect = el("select") as HTMLSelectElement;
  for (const [value, label] of [["", "all kinds"], ["lookup", "lookups"], ["translation", "translations"], ["compose", "composes"]]) {
    const opt = el("option", label) as HTMLOptionElement;
    opt.value = value;
    kindSelect.appendChild(opt);
  }
  const search = el("input") as HTMLInputElement;
  search.id = "history-search";
  search.placeholder = "Search history…";
  const refresh = el("button", "Refresh");
  const clearAll = el("button", "Clear all");
  const list = el("div");
  list.id = "history-list";

  async function reload(): Promise<void> {
    const api = app()?.ListHistory as ((limit: number, kind: string | null, q: string) => Promise<unknown[]>) | undefined;
    if (!api) return;
    const kind = kindSelect.value === "" ? null : kindSelect.value;
    const rows = (await api(100, kind, search.value)) as Array<{ id: number; query: string; kind: string; status: string }>;
    list.textContent = "";
    for (const row of rows) {
      const line = el("p", `${row.kind}: ${row.query} [${row.status}]`);
      const del = el("button", "Delete") as HTMLButtonElement;
      del.addEventListener("click", () => void (app()?.DeleteHistory as ((id: number) => Promise<void>) | undefined)?.(row.id));
      line.appendChild(del);
      list.appendChild(line);
    }
  }

  refresh.addEventListener("click", () => void reload());
  clearAll.addEventListener("click", () => void (app()?.ClearHistory as (() => Promise<void>) | undefined)?.());
  page.appendChild(kindSelect);
  page.appendChild(search);
  page.appendChild(refresh);
  page.appendChild(clearAll);
  page.appendChild(list);
  root.appendChild(page);
}

/** Favourites view: label tree management + saved headwords with remove. */
function buildFavouritesView(root: HTMLElement): void {
  const page = el("div");
  page.id = "favourites-page";
  const labelName = el("input") as HTMLInputElement;
  labelName.id = "label-name";
  labelName.placeholder = "New label name…";
  const createLabel = el("button", "Create label");
  const list = el("div");
  list.id = "favourites-list";

  async function reload(): Promise<void> {
    const api = app()?.ListFavourites as (() => Promise<Array<{ id: number; headword: string; language: string; label_path?: string[] }>>) | undefined;
    if (!api) return;
    const rows = await api();
    list.textContent = "";
    for (const row of rows) {
      const path = (row.label_path ?? []).join(" / ");
      const line = el("p", `${row.headword} [${row.language}]${path ? " — " + path : ""}`);
      const del = el("button", "Remove") as HTMLButtonElement;
      del.addEventListener("click", () => void (app()?.RemoveFavourite as ((h: string, l: string) => Promise<void>) | undefined)?.(row.headword, row.language));
      line.appendChild(del);
      list.appendChild(line);
    }
  }

  createLabel.addEventListener("click", () => {
    const name = labelName.value.trim();
    if (name === "") return;
    void (app()?.CreateLabel as ((n: string, p: number | null) => Promise<number>) | undefined)?.(name, null);
    labelName.value = "";
  });
  const refresh = el("button", "Refresh");
  refresh.addEventListener("click", () => void reload());
  page.appendChild(labelName);
  page.appendChild(createLabel);
  page.appendChild(refresh);
  page.appendChild(list);
  root.appendChild(page);
  void reload(); // initial load so the view is current on open
}

/** Settings view: theme + history toggle persisted through the store bindings. */
function buildSettingsView(root: HTMLElement): void {
  const page = el("div");
  page.id = "settings-page";
  const themeSelect = el("select") as HTMLSelectElement;
  themeSelect.id = "theme-select";
  for (const mode of ["system", "light", "dark"]) {
    const opt = el("option", mode) as HTMLOptionElement;
    opt.value = mode;
    themeSelect.appendChild(opt);
  }
  const historyToggle = el("input") as HTMLInputElement;
  historyToggle.id = "history-toggle";
  historyToggle.type = "checkbox";
  const historyLabel = el("label", "Record history") as HTMLLabelElement;
  historyLabel.htmlFor = "history-toggle";

  async function load(): Promise<void> {
    const get = app()?.GetSetting as ((k: string, d: string) => Promise<string>) | undefined;
    if (!get) return;
    themeSelect.value = await get("theme", "system");
    historyToggle.checked = (await get("history_enabled", "1")) === "1";
  }
  themeSelect.addEventListener("change", () => void (app()?.SetSetting as ((k: string, v: string) => Promise<void>) | undefined)?.("theme", themeSelect.value));
  historyToggle.addEventListener("change", () => void (app()?.SetSetting as ((k: string, v: string) => Promise<void>) | undefined)?.("history_enabled", historyToggle.checked ? "1" : "0"));

  // AI backend section (ADR-0001): selection persists in settings; the API key
  // lives only in the owner-only keystore via dedicated bindings.
  const backendSelect = el("select") as HTMLSelectElement;
  backendSelect.id = "backend-select";
  for (const [value, label] of [["openai_compat", "OpenAI-compatible"], ["anthropic", "Anthropic"]]) {
    const opt = el("option", label) as HTMLOptionElement;
    opt.value = value;
    backendSelect.appendChild(opt);
  }
  const baseUrlInput = el("input") as HTMLInputElement;
  baseUrlInput.id = "backend-base-url";
  baseUrlInput.placeholder = "Base URL (optional override)…";
  const modelInput = el("input") as HTMLInputElement;
  modelInput.id = "backend-model";
  modelInput.placeholder = "Model name…";
  const keyInput = el("input") as HTMLInputElement;
  keyInput.id = "backend-api-key";
  keyInput.type = "password";
  keyInput.placeholder = "API key (stored owner-only)…";
  const saveBackend = el("button", "Save backend");
  const forgetKey = el("button", "Forget API key");

  async function loadBackend(): Promise<void> {
    const get = app()?.GetBackend as (() => Promise<{ provider_type: string; base_url: string; model: string }>) | undefined;
    if (!get) return;
    const view = await get();
    backendSelect.value = view.provider_type || "openai_compat";
    baseUrlInput.value = view.base_url ?? "";
    modelInput.value = view.model ?? "";
  }

  saveBackend.addEventListener("click", () => {
    void (app()?.SetBackend as ((t: string, b: string, m: string) => Promise<void>) | undefined)?.(
      backendSelect.value, baseUrlInput.value.trim(), modelInput.value.trim());
    const key = keyInput.value;
    if (key !== "") {
      void (app()?.SaveRemoteKey as ((t: string, k: string) => Promise<void>) | undefined)?.(backendSelect.value, key);
      keyInput.value = "";
    }
  });
  forgetKey.addEventListener("click", () => void (app()?.ForgetRemoteKey as ((t: string) => Promise<void>) | undefined)?.(backendSelect.value));

  page.appendChild(themeSelect);
  page.appendChild(historyLabel);
  page.appendChild(historyToggle);
  // Model management section: fast status label, verify + download with progress.
  const modelStatus = el("p");
  modelStatus.id = "model-status";
  const progressBar = el("progress") as HTMLProgressElement;
  progressBar.id = "model-progress";
  progressBar.style.display = "none";
  const verifyBtn = el("button", "Verify integrity");
  const downloadBtn = el("button", "Download / repair");
  const cancelBtn2 = el("button", "Cancel download");

  async function refreshModelStatus(): Promise<void> {
    const api = app()?.ModelStatus as ((p: string) => Promise<{ state: string }>) | undefined;
    if (!api) return;
    const view = await api("qwen3-4b-ud-q3kxl");
    modelStatus.textContent = `Bundle model: ${view.state}`;
  }

  verifyBtn.addEventListener("click", () => void (app()?.VerifyModel as ((c: unknown, p: string) => Promise<boolean>) | undefined)?.(null, "qwen3-4b-ud-q3kxl"));
  downloadBtn.addEventListener("click", () => {
    progressBar.style.display = "";
    void (app()?.DownloadModel as ((c: unknown, p: string) => Promise<string>) | undefined)?.(null, "qwen3-4b-ud-q3kxl");
  });
  cancelBtn2.addEventListener("click", () => void (app()?.CancelModelDownload as (() => void) | undefined)?.());

  page.appendChild(el("h3", "AI backend"));
  page.appendChild(backendSelect);
  page.appendChild(baseUrlInput);
  page.appendChild(modelInput);
  page.appendChild(keyInput);
  page.appendChild(saveBackend);
  page.appendChild(forgetKey);
  // Anki bookmarks section: native dialogs choose paths; the bindings do the IO.
  const formatSelect = el("select") as HTMLSelectElement;
  formatSelect.id = "bookmark-format";
  for (const [value, label] of [["text", "Anki notes (.txt)"], ["json", "JSON"], ["csv", "CSV"]]) {
    const opt = el("option", label) as HTMLOptionElement;
    opt.value = value;
    formatSelect.appendChild(opt);
  }
  const exportBtn = el("button", "Export bookmarks");
  const importBtn = el("button", "Import bookmarks");
  const bookmarkStatus = el("p");
  bookmarkStatus.id = "bookmark-status";

  exportBtn.addEventListener("click", () => {
    void (async () => {
      const saveDialog = window.runtime?.SaveDialog as ((o: unknown) => Promise<string>) | undefined;
      if (!saveDialog) return;
      const path = await saveDialog({ filters: [{ name: "Bookmark export", pattern: ["txt", "json", "csv"] }] });
      if (path === "") return; // user cancelled
      const api = app()?.ExportToFile as ((f: string, p: string) => Promise<void>) | undefined;
      if (!api) return;
      await api(formatSelect.value, path);
      bookmarkStatus.textContent = `Exported to ${path}`;
    })();
  });

  importBtn.addEventListener("click", () => {
    void (async () => {
      const openDialog = window.runtime?.OpenDialog as ((o: unknown) => Promise<string>) | undefined;
      if (!openDialog) return;
      const path = await openDialog({ filters: [{ name: "Anki notes", pattern: ["txt"] }] });
      if (path === "") return; // user cancelled
      const api = app()?.ImportFromFile as ((p: string) => Promise<{ imported: number; skipped: number }>) | undefined;
      if (!api) return;
      try {
        const result = await api(path);
        bookmarkStatus.textContent = `Imported ${result.imported}, skipped ${result.skipped}`;
      } catch (err) {
        bookmarkStatus.textContent = String(err);
      }
    })();
  });

  page.appendChild(el("h3", "Anki bookmarks"));
  page.appendChild(formatSelect);
  page.appendChild(exportBtn);
  page.appendChild(importBtn);
  page.appendChild(bookmarkStatus);
  page.appendChild(el("h3", "Bundle model"));
  page.appendChild(modelStatus);
  page.appendChild(verifyBtn);
  page.appendChild(downloadBtn);
  page.appendChild(cancelBtn2);
  page.appendChild(progressBar);
  window.runtime?.EventsOn("model-progress", (payload) => {
    const p = payload as { done?: number; total?: number } | null;
    if (p && typeof p.total === "number" && p.total > 0) {
      progressBar.max = p.total;
      progressBar.value = Math.min(p.done ?? 0, p.total);
    }
  });
  root.appendChild(page);
  void refreshModelStatus();
  void load();
  void loadBackend();
}

function main(): void {
  const root = document.getElementById("app");
  if (!root) return;
  root.textContent = "";

  const tabs = el("div");
  const dictPage = buildView(
    "dictionary",
    async (query) => {
      const api = app()?.Lookup as ((ctx: unknown, q: string) => Promise<LookupView>) | undefined;
      if (!api) return renderLookup(null, "Backend not connected — build with wails to enable lookups.", dictResults);
      try {
        renderLookup(await api(null, query), null, dictResults);
      } catch (err) {
        renderLookup(null, String(err), dictResults);
      }
    },
    () => void (app()?.CancelLookup as (() => Promise<void>) | undefined)?.(),
  );
  const dictResults = dictPage.querySelector("#dictionary-results") as HTMLElement;

  const translatePage = buildView(
    "translate",
    async (text) => {
      const api = app()?.Translate as ((ctx: unknown, t: string, s: string, g: string) => Promise<TranslateView>) | undefined;
      if (!api) return renderTranslate(null, "Backend not connected — build with wails to enable translation.", translateResults);
      try {
        renderTranslate(await api(null, text, "en", "zh-Hans"), null, translateResults);
      } catch (err) {
        renderTranslate(null, String(err), translateResults);
      }
    },
    () => void (app()?.CancelTranslate as (() => Promise<void>) | undefined)?.(),
  );
  const translateResults = translatePage.querySelector("#translate-results") as HTMLElement;

  tabs.appendChild(dictPage);
  tabs.appendChild(translatePage);
  root.appendChild(tabs);
  buildComposeView(root);
  buildHistoryView(root);
  buildFavouritesView(root);
  buildSettingsView(root);

  // Process log panel: collapsed by default, capped at 200 lines (plan §11).
  let logLines: string[] = [];
  const logPanel = el("pre");
  logPanel.id = "process-log";
  logPanel.style.display = "none";
  const toggle = el("button", "Process log ▸");
  toggle.addEventListener("click", () => {
    const hidden = logPanel.style.display === "none";
    logPanel.style.display = hidden ? "" : "none";
    toggle.textContent = hidden ? "Process log ▾" : "Process log ▸";
  });
  root.appendChild(toggle);
  root.appendChild(logPanel);

  window.runtime?.EventsOn("process-log", (payload) => {
    if (typeof payload !== "string") return;
    logLines = appendLog(logLines, payload);
    logPanel.textContent = logLines.join("\n");
  });
}

main();

export { main };