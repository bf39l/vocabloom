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
    runtime?: { EventsOn(name: string, cb: (payload: unknown) => void): () => void };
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

  send.addEventListener("click", () => {
    const text = input.value.trim();
    if (text === "") return;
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
  buildComposeView(root);
  root.appendChild(tabs);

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