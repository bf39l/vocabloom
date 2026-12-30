// Vocabloom frontend entry. Structure mirrors the Qt implementation (ADR-0005/0006,
// user decisions 2026-12-27): tab bar Lookup | Bookmark | Compose; lookup history is a
// collapsible panel inside the Lookup tab with its storage toggle travelling with it;
// Settings lives in its own dialog surface opened from ⌘,/Ctrl+, or the gear button.
// Presentation only — every value comes from the bound Go services.

import "./style.css";
import appIcon from "./assets/vocabloom.png";
import {
  appendLog,
  formatExamples,
  formatSenses,
  type LookupExample,
  type LookupResultView,
} from "./render";

interface LookupView {
  result: LookupResultView | null;
  provenance_label: string;
}

interface TranslateView {
  result: {
    source_text?: string;
    translation?: string | null;
    note?: string | null;
    caveat?: string | null;
    status: string;
    cached?: boolean;
    evidence_kind?: string;
  } | null;
  provenance_label: string;
}

interface ComposeView {
  result: { original_text?: string; tone?: string; rewritten?: string | null; note?: string | null; caveat?: string | null; reasoning?: string | null; status: string; cached: boolean } | null;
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

// Wails injects bindings under the Go package of the bound type (internal/uiapp →
// window.go.uiapp.App); fall back across namespaces so a rename never silently
// degrades every control to "Backend not connected".
const app = () => {
  const go = window.go as Record<string, unknown> | undefined;
  if (!go) return undefined;
  for (const ns of Object.values(go)) {
    const candidate = (ns as Record<string, unknown>)?.App;
    if (candidate) return candidate as Record<string, (...args: never[]) => Promise<unknown>>;
  }
  return undefined;
};

// Every text input/textarea disables macOS auto-suggestions: no autocomplete,
// autocorrect, auto-capitalisation, smart substitutions or spell-check squiggles.
function disableTextSuggestions(node: HTMLElement): void {
  if (node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement) {
    node.autocomplete = "off";
    node.spellcheck = false;
    node.setAttribute("autocorrect", "off");
    node.setAttribute("autocapitalize", "off");
  }
}

function el(tag: string, text?: string): HTMLElement {
  const node = document.createElement(tag);
  disableTextSuggestions(node);
  if (text !== undefined) node.textContent = text;
  return node;
}

// Transient indicator for actions that close a dialog (e.g. Settings Cancel):
// the footer status disappears with the dialog, so surface the outcome globally.
let toastTimer: number | undefined;
function showToast(text: string): void {
  let toast = document.getElementById("app-toast");
  if (!toast) {
    toast = el("div");
    toast.id = "app-toast";
    document.body.appendChild(toast);
  }
  toast.textContent = text;
  toast.classList.add("show");
  if (toastTimer !== undefined) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast?.classList.remove("show"), 2000);
}

async function flashCopied(button: HTMLButtonElement): Promise<void> {
  const original = button.textContent ?? "";
  button.textContent = "Copied";
  window.setTimeout(() => {
    button.textContent = original;
  }, 1200);
}

// -- theme (parity: BOTH selections forced explicitly, ADR-0002) -------------------

let themeMode = "system";

function applyTheme(mode: string): void {
  const resolved =
    mode === "system"
      ? window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"
      : mode;
  document.documentElement.dataset.theme = resolved;
}

async function loadTheme(): Promise<void> {
  const get = app()?.GetSetting as ((k: string, d: string) => Promise<string>) | undefined;
  if (!get) return;
  themeMode = await get("theme", "system");
  applyTheme(themeMode);
}

// System mode tracks the OS appearance live (parity with styleHints().colorSchemeChanged).
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
  if (themeMode === "system") applyTheme("system");
});

// ADR-0005 smart-hybrid routing, ported from ui/main_window.route_input: short
// non-CJK input is word-shaped → dictionary-first; sentence-like or Han-containing
// input goes to the translation path.
const HAN_RANGES: Array<[number, number]> = [
  [0x4e00, 0x9fff],
  [0x3400, 0x4dbf],
];

function routeInput(text: string): "lookup" | "translate" {
  const stripped = text.trim();
  if (stripped === "") return "lookup";
  for (const [start, end] of HAN_RANGES) {
    for (const ch of stripped) {
      const code = ch.codePointAt(0) ?? 0;
      if (code >= start && code <= end) return "translate";
    }
  }
  if (/[.,!?;:]/.test(stripped) || stripped.includes("\n")) return "translate";
  if (stripped.split(/\s+/).length > 3) return "translate";
  return "lookup";
}

function hasHan(text: string): boolean {
  for (const ch of text) {
    const code = ch.codePointAt(0) ?? 0;
    if ((code >= 0x4e00 && code <= 0x9fff) || (code >= 0x3400 && code <= 0x4dbf)) return true;
  }
  return false;
}

// Python resolve_direction: script-aware guard — Han-dominant input against an
// EN-source pair runs ZH→EN and English input against a ZH-source pair runs EN→ZH,
// so a stale direction combo can never make the model echo its input back.
function resolveDirection(text: string, src: string, tgt: string): [string, string] {
  const detected = hasHan(text) ? "zh-Hans" : "en";
  if (detected !== src && detected === tgt) return [tgt, src];
  return [src, tgt];
}

// Wails injects window.runtime asynchronously in some production paths; subscribing
// before it exists would silently drop every event. Defer until it appears (bounded).
function onRuntimeEvent(name: string, cb: (payload: unknown) => void): void {
  let tries = 0;
  const attach = (): void => {
    if (window.runtime) {
      window.runtime.EventsOn(name, cb);
      return;
    }
    if (tries++ < 100) setTimeout(attach, 50);
  };
  attach();
}

// Busy state drives Cancel visibility: the button only exists while an operation is
// in flight (user decision — a permanent Cancel with nothing to cancel is noise).
const busyOps = new Set<string>();
const cancelButtons: Record<string, HTMLButtonElement> = {};
function setBusy(op: string, on: boolean): void {
  if (on) busyOps.add(op);
  else busyOps.delete(op);
  for (const [name, btn] of Object.entries(cancelButtons)) {
    btn.style.display = busyOps.has(name) ? "" : "none";
  }
}

// Provenance label from a stored result (port of Python provenance_label): used
// when reopening a history row whose result_json is rendered again.
function provenanceFromResult(r: { status?: string; origins?: Array<{ kind?: string }>; cached?: boolean }): string {
  if (r.status === "not_found") return "No result";
  const kinds = new Set((r.origins ?? []).map((o) => o.kind ?? ""));
  let label: string;
  if (kinds.size === 1 && kinds.has("lexicon")) label = "Verified local dictionary data";
  else if (kinds.has("web")) label = "Web-sourced — AI explanation";
  else if (kinds.has("ai_generated")) label = "AI-generated — unverified";
  else if (r.status === undefined) label = "Stored detail";
  else label = `Status: ${r.status}`;
  if (r.cached) label += " (cached)";
  return label;
}

// Set by buildHistorySection: reloads the panel when it is currently expanded, so
// new lookups/translations appear without collapsing it (user report).
let historyRefreshSink: (() => void) | null = null;

// Set by buildLookupPane: renders a stored history row back into the result frame.
let historyShowSink: ((row: { kind: string; result_json: string }) => void) | null = null;

// Per-tab process-log panels (Python parity: _dictionary_log, _compose_log,
// _fav_log, _settings_log). Each tab mounts its own panel; lines route by prefix.
const logPanels: Record<string, ProcessLog> = {};
function routeLogLine(line: string): void {
  const key = line.startsWith("bookmark:")
    ? "bookmark"
    : line.startsWith("compose:")
      ? "compose"
      : line.startsWith("model:") || line.startsWith("settings:")
        ? "settings"
        : "lookup"; // dictionary: / translate: share the Lookup tab panel
  (logPanels[key] ?? logPanels.lookup)?.append(line);
}

// Lifecycle log sink: main() installs the routed process-log writer so view
// handlers can append Qt-grammar lines (Submitted / Found / No-result / Cancelled)
// without threading a reference through every builder.
let lifecycleLog: ((line: string) => void) | null = null;

// -- tab bar ---------------------------------------------------------------------

const TABS = ["Lookup", "Bookmark", "Compose"] as const;
type TabName = (typeof TABS)[number];

function buildTabBar(onSelect: (tab: TabName) => void): HTMLElement {
  const bar = el("div");
  bar.id = "tab-bar";
  for (const name of TABS) {
    const button = el("button", name) as HTMLButtonElement;
    button.id = `tab-${name}`;
    button.addEventListener("click", () => onSelect(name));
    bar.appendChild(button);
  }
  return bar;
}

function showTab(panes: Record<TabName, HTMLElement>, tab: TabName): void {
  for (const name of TABS) {
    panes[name].style.display = name === tab ? "" : "none";
  }
  for (const name of TABS) {
    document.getElementById(`tab-${name}`)?.classList.toggle("active", name === tab);
  }
}

// -- Lookup pane ------------------------------------------------------------------

let lookupHeadwordSink: ((headword: string, lang: string, bookmarkable: boolean) => void) | null = null;
// Set by buildBookmarkPane: reloads labels + items (Python favourites_updated parity).
let bookmarkRefreshSink: (() => void) | null = null;
// Last rendered result, cloned into the favourite snapshot at star time (Qt parity).
let lastLookupResult: unknown = null;
// Render sequence guard: background examples only append to the still-current hit.
let lookupRenderSeq = 0;
// Search sequence guard: Clear invalidates any in-flight lookup/translation result.
let lookupSearchSeq = 0;
// Action-row Copy button payload sink (Qt keeps Copy beside ☆ Bookmark/Cancel).
let copySink: ((text: string) => void) | null = null;
let lookupStatusSink: ((text: string) => void) | null = null;
// Suggestion chip click: fill the lookup input and re-run the search.
let relookupSink: ((term: string) => void) | null = null;

function renderLookup(view: LookupView | null, error: string | null, host: HTMLElement): void {
  lookupRenderSeq += 1;
  const renderSeq = lookupRenderSeq;
  host.textContent = "";
  if (error) {
    lookupHeadwordSink?.("", "", false);
    lastLookupResult = null;
    copySink?.("");
    host.appendChild(el("p", error));
    return;
  }
  if (!view || !view.result) {
    lookupHeadwordSink?.("", "", false);
    lastLookupResult = null;
    copySink?.("");
    host.appendChild(el("p", "No result yet."));
    return;
  }
  const r = view.result;
  lastLookupResult = r;
  lookupHeadwordSink?.(r.headword, r.source_language ?? "en", r.status !== "not_found");
  lookupStatusSink?.("");
  lifecycleLog?.(`dictionary: ${r.status === "found" ? "Found" : "No-result"} '${r.headword}' (${view.provenance_label})`);
  host.appendChild(el("h2", r.headword));
  if (r.ipa) host.appendChild(el("p", `IPA: ${r.ipa}`));
  if (r.pinyin) host.appendChild(el("p", `Pinyin: ${r.pinyin}`));
  const senseLines = formatSenses(r.senses ?? []);
  for (const line of senseLines) host.appendChild(el("p", line));
  // AI spelling suggestions (unknown/misspelled term): clickable chips re-run the
  // lookup directly; labelled unverified so model output is never shown as fact.
  const suggestions = (r.suggestions ?? []).map((s) => s.trim()).filter((s) => s !== "");
  if (suggestions.length > 0) {
    const row = el("div");
    row.className = "suggestion-row";
    row.appendChild(el("span", "Did you mean (AI-generated — unverified):"));
    for (const suggestion of suggestions) {
      const chip = el("button", suggestion) as HTMLButtonElement;
      chip.className = "suggestion-chip";
      chip.title = `Look up '${suggestion}'`;
      chip.addEventListener("click", () => relookupSink?.(suggestion));
      row.appendChild(chip);
    }
    host.appendChild(row);
  }
  // Pronounce sits ABOVE the async examples host: when background examples
  // resolve they insert below the button, so the layout shift cannot move the
  // button between mousedown and mouseup and swallow the click (user report).
  const audioHost = el("div");
  audioHost.id = "audio-clips";
  host.appendChild(audioHost);
  const examplesHost = el("div");
  examplesHost.id = "lookup-examples";
  host.appendChild(examplesHost);
  // Copy payload mirrors Python format_lookup_result (everything visible in the
  // result: headword/status, provenance, IPA, senses, examples, caveat).
  const copyLines: string[] = [`${r.headword}  [${r.status}]`, `Provenance: ${view.provenance_label}`];
  if (r.ipa) copyLines.push(`IPA: ${r.ipa}`);
  if (r.pinyin) copyLines.push(`Pinyin: ${r.pinyin}`);
  copyLines.push(...senseLines);
  if (suggestions.length > 0) copyLines.push(`Did you mean: ${suggestions.join(", ")}`);
  const inlineExamples = r.examples ?? [];
  if (inlineExamples.length > 0) {
    const block = formatExamples(inlineExamples);
    if (block) {
      examplesHost.appendChild(el("p", block));
      copyLines.push(block);
    }
  }
  if (r.caveat) {
    host.appendChild(el("p", `Caveat: ${r.caveat}`));
    copyLines.push(`Caveat: ${r.caveat}`);
  }
  copySink?.(copyLines.join("\n"));

  // Pronunciation (ADR-0007) Python parity: a single 🔊 Pronounce button on every
  // verified lexical hit; the network fetch (with its one-time consent) happens on
  // click, never automatically. Variant buttons appear once clips resolve.
  const origins = (r as unknown as { origins?: Array<{ kind?: string }> }).origins ?? [];
  if (r.status === "found" && origins.some((o) => o.kind === "lexicon")) {
    renderPronounceButton(audioHost, r.headword, r.source_language ?? "en");
    // ADR-0005 background usage examples (Python request_examples parity);
    // only lexicon hits fetch them, and a stale response is discarded.
    const examplesApi = app()?.Examples as
      | ((headword: string) => Promise<LookupExample[] | null>)
      | undefined;
    if (examplesApi) {
      void examplesApi(r.headword)
        .then((examples) => {
          if (renderSeq !== lookupRenderSeq || !examples || examples.length === 0) return;
          const block = formatExamples(examples);
          if (!block) return;
          examplesHost.appendChild(el("p", block));
          copyLines.push(block);
          copySink?.(copyLines.join("\n"));
          lifecycleLog?.(`dictionary: Ready usage examples for '${r.headword}'`);
        })
        .catch(() => {
          // Honest silent degrade: the verified lexical result stands alone.
        });
    }
  }

  // Status and provenance together at the bottom of the output (user request).
  const footer = el("p");
  footer.className = "result-footer";
  footer.textContent = `[${r.status}] · Provenance: ${view.provenance_label}`;
  host.appendChild(footer);
}

// Translation provenance label from a stored result (Python format_translation_result):
// evidence_kind decides the label, cached suffix preserved.
function translationProvenanceLabel(r: { evidence_kind?: string; cached?: boolean }): string {
  let label = r.evidence_kind === "ai_generated" || r.evidence_kind === undefined ? "AI-generated — unverified" : String(r.evidence_kind);
  if (r.cached) label += " (cached)";
  return label;
}

function renderTranslateInto(view: TranslateView | null, host: HTMLElement): void {
  host.textContent = "";
  lookupHeadwordSink?.("", "", false);
  if (!view || !view.result) return;
  const r = view.result;
  lookupStatusSink?.("");
  lifecycleLog?.(`translate: ${r.status === "found" ? "Found" : "No-result"} (${view.provenance_label})`);
  // Disclosure first (user decision 2026-12-27 / Python format_translation_result):
  // a typo correction must be read BEFORE the translation it produced.
  const copyLines: string[] = [`[${r.status}]  Provenance: ${view.provenance_label}`];
  if (r.note) {
    host.appendChild(el("p", `Note: ${r.note}`));
    copyLines.push(`Note: ${r.note}`);
  }
  if (r.translation) {
    host.appendChild(el("p", r.translation));
    copyLines.push(r.translation);
  }
  if (r.caveat) {
    host.appendChild(el("p", `Caveat: ${r.caveat}`));
    copyLines.push(`Caveat: ${r.caveat}`);
  }
  const footer = el("p");
  footer.className = "result-footer";
  footer.textContent = `[${r.status}] · Provenance: ${view.provenance_label}`;
  host.appendChild(footer);
  copySink?.(copyLines.join("\n"));
}

// First physical press must start the fetch (user report: click sometimes only
// focused the button). pointerdown fires on the initial press; click remains for
// keyboard activation. A per-button guard prevents double starts.
function wirePronounceButton(button: HTMLButtonElement, host: HTMLElement, headword: string, language: string): void {
  let started = false;
  const start = (event?: Event): void => {
    if (event && event.type === "pointerdown") {
      const pointer = event as PointerEvent;
      if (pointer.button !== 0) return;
    }
    if (started) return;
    started = true;
    void onPronounceClick(host, headword, language);
  };
  button.addEventListener("pointerdown", start);
  button.addEventListener("click", start);
}

// Python _render_pronounce_button: single speaker button, consent prompt on click.
function renderPronounceButton(host: HTMLElement, headword: string, language: string): void {
  if (!app()?.Pronunciations) return; // demo/storage-less: honest nothing
  host.textContent = "";
  const button = el("button", "🔊 Pronounce") as HTMLButtonElement;
  button.title = "Play or download pronunciation recordings (Wikimedia Commons)";
  wirePronounceButton(button, host, headword, language);
  host.appendChild(button);
}

// Busy state renders synchronously in the button itself on click (cache hit or
// network fetch alike), blocking repeat clicks; the process log records the task
// (Python _run_pronunciations grammar: Started / Completed / No-result / Failed).
async function onPronounceClick(host: HTMLElement, headword: string, language: string): Promise<void> {
  const showBusy = (): HTMLButtonElement => {
    host.textContent = "";
    const busy = el("button", "🔊 Fetching…") as HTMLButtonElement;
    busy.disabled = true;
    host.appendChild(busy);
    return busy;
  };
  showBusy();
  // Consent gate (own setting, not coupled to web retrieval): first click opens
  // the Python-style Yes/No prompt (window.confirm is blocked in WKWebView).
  const enabled = await ((app()?.AudioEnabled as (() => Promise<boolean>) | undefined)?.() ?? false);
  if (!enabled) {
    const confirmed = await showConfirmPrompt(
      host,
      `Fetch pronunciation recordings for "${headword}" from Wikimedia Commons? Recordings are cached on this device.`,
    );
    if (!confirmed) {
      renderPronounceButton(host, headword, language);
      return;
    }
    await (app()?.SetAudioEnabled as ((v: boolean) => Promise<void>) | undefined)?.(true);
    showBusy();
  }
  await fetchPronunciations(host, headword, language);
}

// Inline Yes/No confirmation replacing the native modal (Python QMessageBox.question
// parity; WKWebView has no window.confirm). Resolves true on Yes, false on No.
function showConfirmPrompt(host: HTMLElement, message: string): Promise<boolean> {
  return new Promise((resolve) => {
    host.textContent = "";
    const messageEl = el("span", message);
    messageEl.className = "confirm-message";
    const yes = el("button", "Yes") as HTMLButtonElement;
    const no = el("button", "No") as HTMLButtonElement;
    yes.addEventListener("click", () => resolve(true));
    no.addEventListener("click", () => {
      host.textContent = "";
      resolve(false);
    });
    host.appendChild(messageEl);
    host.appendChild(yes);
    host.appendChild(no);
  });
}

// Python _on_pronunciations: variant playback buttons (UK/US) or an honest
// disabled Pronounce when no recordings were found.
async function fetchPronunciations(host: HTMLElement, headword: string, language: string): Promise<void> {
  const listApi = app()?.Pronunciations as ((h: string, l: string) => Promise<Array<{
    variant: string; ext: string; license_short?: string; artist?: string | null; local_path?: string | null; cached?: boolean;
  }>>) | undefined;
  const urlApi = app()?.AudioDataURL as ((clip: unknown) => Promise<string>) | undefined;
  if (!listApi || !urlApi) return;
  lifecycleLog?.(`dictionary: Started pronunciation fetch for '${headword}'`);
  const showBusy = (): void => {
    host.textContent = "";
    const busy = el("button", "🔊 Fetching…") as HTMLButtonElement;
    busy.disabled = true;
    host.appendChild(busy);
  };
  showBusy();
  let clips: Array<{ variant: string; ext: string; license_short?: string; artist?: string | null; local_path?: string | null; cached?: boolean }>;
  try {
    clips = await listApi(headword, language);
  } catch (err) {
    host.textContent = "";
    const retry = el("button", "🔊 Pronounce") as HTMLButtonElement;
    retry.title = `Fetch failed: ${String(err)}`;
    wirePronounceButton(retry, host, headword, language);
    host.appendChild(retry);
    lifecycleLog?.(`dictionary: Failed pronunciation fetch for '${headword}' (${String(err)})`);
    return;
  }
  host.textContent = "";
  if (clips.length === 0) {
    const none = el("button", "🔊 Pronounce") as HTMLButtonElement;
    none.disabled = true;
    none.title = "No pronunciation recordings found for this word";
    host.appendChild(none);
    lifecycleLog?.(`dictionary: No-result recordings for '${headword}'`);
    return;
  }
  const variants = clips.map((c) => c.variant.toUpperCase()).join(", ");
  const fromCache = clips.every((c) => c.cached === true);
  lifecycleLog?.(`dictionary: Completed pronunciation for '${headword}' (${variants}${fromCache ? " · cached" : ""})`);
  for (const clip of clips) {
    const button = el("button", `🔊 ${clip.variant.toUpperCase()}`) as HTMLButtonElement;
    button.title = `${clip.license_short ?? "Wikimedia Commons"} — Wikimedia Commons recording by ${clip.artist ?? "unknown speaker"}`;
    if (!clip.local_path) {
      button.disabled = true;
      host.appendChild(button);
      continue;
    }
    button.addEventListener("click", () => {
      void (async () => {
        try {
          const url = await urlApi(clip);
          if (url === "") return;
          const player = el("audio") as HTMLAudioElement;
          player.src = url;
          await player.play();
          lifecycleLog?.("audio: Started playback");
        } catch (err) {
          lifecycleLog?.(`audio: Failed playback (${String(err)})`);
        }
      })();
    });
    host.appendChild(button);
  }
}

function buildLookupPane(): HTMLElement {
  const page = el("div");
  page.id = "dictionary-page";

  const inputRow = el("div");
  inputRow.className = "row-flex";
  const input = el("input") as HTMLInputElement;
  input.id = "dictionary-input";
  input.placeholder = "Look up a word…";
  // Direction combo parity with _DIRECTIONS (user-visible language pair).
  const directionSelect = el("select") as HTMLSelectElement;
  directionSelect.id = "direction-select";
  for (const [label, src, tgt] of [["EN → 中文", "en", "zh-Hans"], ["中文 → EN", "zh-Hans", "en"]]) {
    const opt = el("option", label) as HTMLOptionElement;
    opt.value = `${src}|${tgt}`;
    directionSelect.appendChild(opt);
  }
  // Reopen a stored history row into the results frame (Python _on_dict_history_activate /
  // _on_translate_history_activate).
  historyShowSink = (row) => {
    try {
      const parsed = JSON.parse(row.result_json) as Record<string, unknown>;
      if (row.kind === "translation") {
        const r = parsed as {
          status?: string;
          translation?: string | null;
          note?: string | null;
          caveat?: string | null;
          cached?: boolean;
          evidence_kind?: string;
        };
        const view: TranslateView = {
          result: {
            status: r.status ?? "found",
            translation: r.translation ?? null,
            note: r.note ?? null,
            caveat: r.caveat ?? null,
            cached: r.cached === true,
            evidence_kind: r.evidence_kind,
          },
          provenance_label: translationProvenanceLabel(r),
        };
        lookupRenderSeq += 1;
        renderTranslateInto(view, results);
        return;
      }
      renderLookup({ result: parsed as never, provenance_label: provenanceFromResult(parsed as never) }, null, results);
    } catch (err) {
      renderLookup(null, `Stored result could not be read: ${String(err)}`, results);
    }
  };

  const submit = el("button", "Search");
  submit.addEventListener("click", () => void runSearch());
  const clearBtn = el("button", "Clear") as HTMLButtonElement;
  clearBtn.id = "clear-lookup";
  clearBtn.title = "Clear the input and result";
  input.addEventListener("keydown", (e) => {
    if ((e as KeyboardEvent).key === "Enter") void runSearch();
  });
  inputRow.appendChild(input);
  inputRow.appendChild(directionSelect);
  inputRow.appendChild(submit);
  inputRow.appendChild(clearBtn);

  const results = el("div");
  results.id = "dictionary-results";

  // ADR-0005: one input, smart-routed — word-shaped → dictionary with the chosen
  // direction; sentence-like/Han → translation with script auto-swap (Han-dominant
  // input against an EN-source pair runs ZH→EN so a CJK paste never mistranslates).
  // Which operation the shared Stop button must cancel (lookup vs translation).
  let activeSearchKind: "lookup" | "translate" | null = null;

  async function runSearch(): Promise<void> {
    const query = input.value.trim();
    if (query === "") return;
    // A new search invalidates pending background examples and prior in-flight
    // responses (Clear bumps the same counters).
    lookupRenderSeq += 1;
    const requestSeq = ++lookupSearchSeq;
    const [selSrc, selTgt] = directionSelect.value.split("|");
    if (routeInput(query) === "translate") {
      let [tSrc, tTgt] = resolveDirection(query, selSrc, selTgt);
      if (tSrc !== selSrc || tTgt !== selTgt) {
        lifecycleLog?.(
          `dictionary: Adjusted translation direction (${selSrc}→${selTgt} becomes ${tSrc}→${tTgt})`,
        );
      }
      activeSearchKind = "translate";
      lifecycleLog?.(`dictionary: Submitted translation (${query.length} chars)`);
      results.textContent = "";
      results.appendChild(el("p", "Translating…")); // progress lives in the result frame
      const api = app()?.Translate as ((t: string, s: string, g: string) => Promise<TranslateView>) | undefined;
      if (!api) return renderLookup(null, "Backend not connected — build with wails to enable translation.", results);
      setBusy("lookup", true);
      try {
        const view = await api(query, tSrc, tTgt);
        if (requestSeq !== lookupSearchSeq) return;
        renderTranslateInto(view, results);
        historyRefreshSink?.();
      } catch (err) {
        if (requestSeq !== lookupSearchSeq) return;
        lifecycleLog?.(`dictionary: Failed translation (${String(err)})`);
        lookupStatusSink?.(`Translation failed: ${String(err)}`);
        renderLookup(null, String(err), results);
      } finally {
        if (requestSeq === lookupSearchSeq) {
          activeSearchKind = null;
          setBusy("lookup", false);
        }
      }
      return;
    }
    activeSearchKind = "lookup";
    lifecycleLog?.(`dictionary: Submitted lookup '${query}'`);
    results.textContent = "";
    results.appendChild(el("p", "Looking up…")); // progress lives in the result frame
    const api = app()?.Lookup as ((q: string, src: string, tgt: string) => Promise<LookupView>) | undefined;
    if (!api) return renderLookup(null, "Backend not connected — build with wails to enable lookups.", results);
    setBusy("lookup", true);
    try {
      const view = await api(query, selSrc, selTgt);
      if (requestSeq !== lookupSearchSeq) return;
      renderLookup(view, null, results);
      historyRefreshSink?.();
    } catch (err) {
      if (requestSeq !== lookupSearchSeq) return;
      lifecycleLog?.(`dictionary: Failed lookup (${String(err)})`);
      lookupStatusSink?.(`Lookup failed: ${String(err)}`);
      renderLookup(null, String(err), results);
    } finally {
      if (requestSeq === lookupSearchSeq) {
        activeSearchKind = null;
        setBusy("lookup", false);
      }
    }
  }

  relookupSink = (term: string) => {
    input.value = term;
    void runSearch();
  };

  const statusLine = el("p");
  statusLine.id = "lookup-status";
  lookupStatusSink = (text) => {
    statusLine.textContent = text;
  };

  // Action row parity: Copy lives with the result; ☆ Bookmark and Cancel sit here.
  const actionRow = el("div");
  const bookmarkBtn = el("button", "☆ Bookmark") as HTMLButtonElement;
  bookmarkBtn.disabled = true; // Python parity: enabled only for a non-NOT_FOUND result
  let currentHeadword = "";
  let currentLang = "en";
  // Yellow ★ once the entry is bookmarked (user request); toggled on/off here.
  const setBookmarked = (on: boolean): void => {
    bookmarkBtn.textContent = on ? "★ Bookmarked" : "☆ Bookmark";
    bookmarkBtn.classList.toggle("bookmarked", on);
  };
  clearBtn.addEventListener("click", () => {
    input.value = "";
    lookupRenderSeq += 1;
    lookupSearchSeq += 1;
    const kind = activeSearchKind;
    activeSearchKind = null;
    if (busyOps.has("lookup")) {
      if (kind === "translate") {
        void (app()?.CancelTranslate as (() => Promise<void>) | undefined)?.();
      } else {
        void (app()?.CancelLookup as (() => Promise<void>) | undefined)?.();
      }
    }
    setBusy("lookup", false);
    results.textContent = "";
    lookupStatusSink?.("");
    copySink?.("");
    lastLookupResult = null;
    currentHeadword = "";
    bookmarkBtn.disabled = true;
    setBookmarked(false);
  });
  // ☆ Bookmark opens the label picker (Qt _populate_label_menu parity): pick a label
  // (or "Bookmark (no label)") to add the word there; an existing bookmark moves and
  // the snapshot is cloned from the displayed result at pick time.
  let bookmarkMenu: HTMLElement | null = null;
  const closeBookmarkMenu = (): void => {
    bookmarkMenu?.remove();
    bookmarkMenu = null;
  };
  document.addEventListener("click", () => closeBookmarkMenu());

  bookmarkBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (currentHeadword === "") return;
    closeBookmarkMenu();
    void (async () => {
      try {
        const labels = await ((app()?.ListLabels as (() => Promise<Array<{ id: number; name: string; parent_id?: number | null }>>) | undefined)?.() ?? []);
        const menu = el("div");
        menu.id = "bookmark-menu";
        menu.className = "popup-menu";
        const rect = bookmarkBtn.getBoundingClientRect();
        menu.style.left = `${rect.left}px`;
        menu.style.top = `${rect.bottom + 2}px`;

        // Remove bookmark option: shown only when this word is already bookmarked.
        const currentSaved = await ((app()?.ListFavourites as (() => Promise<Array<{ id: number; headword: string; language: string; label_id?: number | null }>>) | undefined)?.() ?? []);
        if (currentSaved.some((f) => f.headword === currentHeadword && f.language === currentLang)) {
          const removeRow = el("div", "Remove bookmark");
          removeRow.className = "popup-item popup-danger";
          removeRow.addEventListener("click", (ev) => {
            ev.stopPropagation();
            closeBookmarkMenu();
            void (app()?.RemoveFavourite as ((h: string, l: string) => Promise<void>) | undefined)?.(currentHeadword, currentLang).then(() => {
              lifecycleLog?.(`bookmark: Removed '${currentHeadword}'`);
              setBookmarked(false);
              bookmarkRefreshSink?.();
            });
          });
          menu.appendChild(removeRow);
        }

        const pick = async (labelID: number | null, labelName: string): Promise<void> => {
          const saved = await ((app()?.ListFavourites as (() => Promise<Array<{ id: number; headword: string; language: string; label_id?: number | null }>>) | undefined)?.() ?? []);
          const existing = saved.find((f) => f.headword === currentHeadword && f.language === currentLang);
          try {
            if (existing) {
              await (app()?.MoveFavourite as ((id: number, lid: number | null) => Promise<void>) | undefined)?.(existing.id, labelID);
              lifecycleLog?.(`bookmark: Moved '${currentHeadword}' (${labelName})`);
            } else {
              await (app()?.AddFavourite as ((h: string, l: string, s: string | null, n: string | null, lid: number | null, snap: string | null) => Promise<void>) | undefined)?.(
                currentHeadword, currentLang, null, null, labelID, lastLookupResult ? JSON.stringify(lastLookupResult) : null);
              lifecycleLog?.(`bookmark: Added '${currentHeadword}' (${labelName})`);
            }
            setBookmarked(true);
            bookmarkRefreshSink?.();
          } catch (err) {
            lifecycleLog?.(`bookmark: Failed (${String(err)})`);
            lookupStatusSink?.(`Bookmark failed: ${String(err)}`);
          }
        };
        const item = (text: string, depth: number, onClick: () => void): void => {
          const row = el("div", text);
          row.className = "popup-item";
          row.style.paddingLeft = `${8 + depth * 14}px`;
          row.addEventListener("click", (ev) => {
            ev.stopPropagation();
            closeBookmarkMenu();
            onClick();
          });
          menu.appendChild(row);
        };
        item("Bookmark (no label)", 0, () => void pick(null, "no label"));
        const renderLevel = (parent: number | null, depth: number): void => {
          for (const l of labels.filter((lb) => (lb.parent_id ?? null) === parent)) {
            item(l.name, depth, () => void pick(l.id, l.name));
            renderLevel(l.id, depth + 1);
          }
        };
        renderLevel(null, 1);
        document.body.appendChild(menu);
        bookmarkMenu = menu;
        // Clamp inside the viewport: long nested lists must stay fully reachable
        // (flip above the button / cap height and scroll).
        const mrect = menu.getBoundingClientRect();
        let left = rect.left;
        let top = rect.bottom + 2;
        if (top + mrect.height > window.innerHeight - 8) {
          top = Math.max(8, window.innerHeight - mrect.height - 8);
          if (top < rect.top) top = Math.max(8, rect.top - mrect.height - 2);
        }
        if (left + mrect.width > window.innerWidth - 8) {
          left = Math.max(8, window.innerWidth - mrect.width - 8);
        }
        menu.style.left = `${left}px`;
        menu.style.top = `${top}px`;
      } catch (err) {
        lifecycleLog?.(`bookmark: Failed (${String(err)})`);
      }
    })();
  });
  lookupHeadwordSink = (headword, lang, bookmarkable) => {
    bookmarkBtn.disabled = !bookmarkable;
    currentHeadword = bookmarkable ? headword : "";
    currentLang = lang;
    setBookmarked(false); // reset until the stored state is read
    if (!bookmarkable) return;
    void (async () => {
      try {
        const saved = await ((app()?.ListFavourites as (() => Promise<Array<{ headword: string; language: string }>>) | undefined)?.() ?? Promise.resolve([]));
        if (headword === currentHeadword && lang === currentLang) {
          setBookmarked(saved.some((f) => f.headword === headword && f.language === lang));
        }
      } catch {
        // keep the plain state when storage is unavailable
      }
    })();
  };
  // Action row: Copy + ☆ Bookmark + Cancel together (Qt action_row parity).
  const copyBtn = el("button", "Copy") as HTMLButtonElement;
  copyBtn.id = "copy-result"; // stable handle for tests and a11y
  let copyPayload = "";
  copySink = (text) => {
    copyPayload = text;
  };
  copyBtn.addEventListener("click", () => {
    void flashCopied(copyBtn);
    navigator.clipboard?.writeText(copyPayload).catch(() => {});
  });
  actionRow.appendChild(copyBtn);

  const cancelBtn = el("button", "Stop") as HTMLButtonElement; // cancel, renamed (user request)
  cancelButtons.lookup = cancelBtn;
  cancelBtn.style.display = "none"; // shown only while a lookup/translate is in flight
  cancelBtn.addEventListener("click", () => {
    const kind = activeSearchKind;
    lookupSearchSeq += 1; // discard any late response from the cancelled request
    activeSearchKind = null;
    setBusy("lookup", false);
    results.textContent = "";
    lookupStatusSink?.("Cancelled");
    if (kind === "translate") {
      lifecycleLog?.("dictionary: Cancelled translation");
      void (app()?.CancelTranslate as (() => Promise<void>) | undefined)?.();
    } else {
      lifecycleLog?.("dictionary: Cancelled lookup");
      void (app()?.CancelLookup as (() => Promise<void>) | undefined)?.();
    }
  });
  actionRow.appendChild(bookmarkBtn);
  actionRow.appendChild(cancelBtn);

  // History panel lives inside the Lookup tab only (user decision); recording is on
  // by default with no toggle.
  page.appendChild(inputRow);
  page.appendChild(results);
  page.appendChild(actionRow);
  page.appendChild(statusLine);
  // History is always saved (user decision 2026-12-30): no storage toggle.
  page.appendChild(buildHistorySection());
  const lookupLog = buildProcessLog("lookup");
  lookupLog.mount(page);
  logPanels.lookup = lookupLog;
  return page;
}

// -- History section (collapsible panel inside the Lookup tab) ---------------------

function buildHistorySection(): HTMLElement {
  const wrap = el("div");
  wrap.id = "history-page";
  const toggle = el("button", "History ▸") as HTMLButtonElement;
  toggle.className = "pane-toggle"; // full-width like Qt's layout-stretched button
  const body = el("div");
  body.style.display = "none";

  // Qt HistoryPanel parity: search row (search stretches, Delete, Clear) over a list.
  const searchRow = el("div");
  searchRow.className = "row-flex";
  const search = el("input") as HTMLInputElement;
  search.id = "history-search";
  search.placeholder = "Search history…";
  let selectedId: number | null = null;
  const deleteBtn = el("button", "Delete");
  const clearBtn = el("button", "Clear");
  searchRow.appendChild(search);
  searchRow.appendChild(deleteBtn);
  searchRow.appendChild(clearBtn);

  const list = el("div");
  list.id = "history-list";

  async function reload(): Promise<void> {
    const api = app()?.ListHistory as ((limit: number, kind: string | null, q: string) => Promise<unknown[]>) | undefined;
    if (!api) return;
    const rows = (await api(400, null, search.value)) as Array<{ id: number; query: string; title?: string; kind: string; status: string; result_json?: string; created_at_utc?: string }>;
    list.textContent = "";
    for (const row of rows) {
      // Stored UTC timestamp rendered as local date+time (user request: date shown).
      let when = "";
      if (row.created_at_utc) {
        const d = new Date(row.created_at_utc);
        if (!Number.isNaN(d.getTime())) {
          const pad = (n: number): string => String(n).padStart(2, "0");
          when = ` · ${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
        }
      }
      const line = el("p", `[${row.kind}] ${row.title || row.query} [${row.status}]${when}`);
      line.title = "Click to show this result again";
      const copyBtn = el("button", "Copy") as HTMLButtonElement;
      copyBtn.addEventListener("click", (e) => {
        e.stopPropagation(); // don't change selection when copying
        void flashCopied(copyBtn);
        navigator.clipboard?.writeText(row.title || row.query).catch(() => {});
      });
      line.appendChild(copyBtn);
      line.addEventListener("click", () => {
        selectedId = row.id;
        for (const child of Array.from(list.children)) child.classList.remove("selected");
        line.classList.add("selected");
        // Python item_activated: reopening a history row shows its stored result.
        if (row.result_json) historyShowSink?.({ kind: row.kind, result_json: row.result_json });
      });
      list.appendChild(line);
    }
  }

  deleteBtn.addEventListener("click", () => {
    if (selectedId === null) return;
    void (app()?.DeleteHistory as ((id: number) => Promise<void>) | undefined)?.(selectedId).then(() => {
      selectedId = null;
      void reload();
    });
  });
  clearBtn.addEventListener("click", () =>
    // Go binding signature is ClearHistory(kind *string): Wails rejects a 0-arg
    // call outright (silent no-op) — pass null to clear all kinds.
    void (app()?.ClearHistory as ((kind: string | null) => Promise<void>) | undefined)?.(null).then(() => {
      selectedId = null;
      void reload();
    }),
  );
  search.addEventListener("input", () => void reload());

  toggle.addEventListener("click", () => {
    const hidden = body.style.display === "none";
    body.style.display = hidden ? "" : "none";
    toggle.textContent = hidden ? "History ▾" : "History ▸";
    if (hidden) void reload();
  });

  // Auto-refresh while expanded: any new history row (lookup/translation) is shown
  // immediately (user report: panel stayed stale until toggled).
  historyRefreshSink = () => {
    if (body.style.display !== "none") void reload();
  };

  body.appendChild(searchRow);
  body.appendChild(list);
  wrap.appendChild(toggle);
  wrap.appendChild(body);
  return wrap;
}

// -- Bookmark pane ------------------------------------------------------------------


interface FavLabel {
  id: number;
  name: string;
  parent_id?: number | null;
}

interface FavItem {
  id: number;
  headword: string;
  language: string;
  label_id?: number | null;
  result_json?: string | null;
}

function buildBookmarkPane(): HTMLElement {
  const page = el("div");
  page.id = "favourites-page";

  // -- Left pane: label tree + actions + inline editor (no modal dialogs, Qt parity) --
  const left = el("div");
  left.className = "fav-left";
  const tree = el("div");
  tree.id = "bookmark-tree";
  let selectedLabelId: number | null = null; // null = all favourites

  async function loadLabels(): Promise<FavLabel[]> {
    const api = app()?.ListLabels as (() => Promise<FavLabel[]>) | undefined;
    return api ? await api() : [];
  }

  // Full label path from the root bucket ("Bookmark (root) - abc - xxx") — used
  // in process-log lines so label lifecycle entries are traceable (user request).
  function labelPath(labels: FavLabel[], id: number): string {
    const byId = new Map(labels.map((l) => [l.id, l]));
    const names: string[] = [];
    const seen = new Set<number>();
    let cur = byId.get(id);
    while (cur && !seen.has(cur.id)) {
      seen.add(cur.id);
      names.unshift(cur.name);
      cur = cur.parent_id != null ? byId.get(cur.parent_id) : undefined;
    }
    return ["Bookmark (root)", ...names].join(" - ");
  }

  async function reloadTree(): Promise<void> {
    const labels = await loadLabels();
    tree.textContent = "";
    const allRow = el("div");
    allRow.className = "tree-row";
    allRow.textContent = "Bookmark"; // Python root bucket = unlabelled favourites
    allRow.addEventListener("click", () => selectLabel(null, allRow));
    tree.appendChild(allRow);

    function render(label: FavLabel, depth: number): void {
      const row = el("div");
      row.className = "tree-row";
      row.style.paddingLeft = `${8 + depth * 16}px`;
      row.textContent = label.name;
      row.addEventListener("click", () => selectLabel(label.id, row));
      tree.appendChild(row);
      for (const child of labels.filter((l) => (l.parent_id ?? null) === label.id)) render(child, depth + 1);
    }
    // Qt parity: labels nest under the root "Bookmark" node (indented one level).
    for (const root of labels.filter((l) => (l.parent_id ?? null) === null)) render(root, 1);
  } // end reloadTree
    const editorBox = el("div");
    editorBox.id = "label-editor";
    editorBox.style.display = "none";
    const editorInput = el("input") as HTMLInputElement;
    editorInput.placeholder = "Label name…";
    const okBtn = el("button", "OK");
    const cancelBtn = el("button", "Cancel");
    let editorMode: "create" | "rename" = "create";
    function showEditor(mode: typeof editorMode, value: string): void {
      editorMode = mode;
      editorInput.value = value;
      editorBox.style.display = "";
      editorInput.focus();
    }
    okBtn.addEventListener("click", () => {
      const name = editorInput.value.trim();
      if (name === "") return;
      editorBox.style.display = "none";
      status.textContent = ""; // clear the "New label under …" hint (user request)
      if (editorMode === "create") {
        const parent = selectedLabelId;
        void (app()?.CreateLabel as ((n: string, p: number | null) => Promise<number>) | undefined)?.(name, parent).then(() => {
          void loadLabels().then((labels) => {
            const parentPath = parent === null ? "Bookmark (root)" : labelPath(labels, parent);
            lifecycleLog?.(`bookmark: Created label '${name}' (${parentPath} - ${name})`);
          });
          void reloadTree();
        });
      } else if (editorMode === "rename" && selectedLabelId !== null) {
        const targetId = selectedLabelId;
        void loadLabels().then((labels) => {
          const oldName = labels.find((l) => l.id === targetId)?.name ?? "?";
          const path = labelPath(labels, targetId);
          void (app()?.RenameLabel as ((id: number, n: string) => Promise<void>) | undefined)?.(targetId, name).then(() => {
            lifecycleLog?.(`bookmark: Renamed label '${oldName}' to '${name}' (${path})`);
            void reloadTree();
          });
        });
      }
    });
    cancelBtn.addEventListener("click", () => {
      editorBox.style.display = "none";
      status.textContent = ""; // clear the "New label under …" hint (user request)
    });
    const editorRow = el("div");
    editorRow.className = "row-flex";
    editorRow.appendChild(editorInput);
    editorRow.appendChild(okBtn);
    editorRow.appendChild(cancelBtn);
    editorBox.appendChild(editorRow); // the row must live inside the box or the
                                      // inline editor renders empty (field report)

    function selectLabel(id: number | null, row: HTMLElement): void {
      selectedLabelId = id;
      for (const child of Array.from(tree.children)) child.classList.remove("selected");
      row.classList.add("selected");
      void reloadItems();
    }

    // Inline editor row (hidden until New/Rename/Move needs it).

    const labelRow = el("div");
    labelRow.className = "row-flex";
    const newLabelBtn = el("button", "New label…") as HTMLButtonElement;
    const renameBtn = el("button", "Rename") as HTMLButtonElement;
    const deleteLabelBtn = el("button", "Delete") as HTMLButtonElement;
    // New label nests under the currently selected label (Python _label_edit_parent).
    newLabelBtn.addEventListener("click", () => {
      showEditor("create", "");
      // Hint format: "New label under: <target>" (user request).
      void (async () => {
        if (selectedLabelId === null) {
          status.textContent = "New label under: Bookmark (root)";
          return;
        }
        const labels = await loadLabels();
        const current = labels.find((l) => l.id === selectedLabelId);
        status.textContent = `New label under: ${current?.name ?? "the selected label"}`;
      })();
    });
    renameBtn.addEventListener("click", () => {
      if (selectedLabelId === null) {
        status.textContent = "Select a label to rename (root bucket cannot).";
        return;
      }
      void loadLabels().then((ls) => showEditor("rename", ls.find((l: FavLabel) => l.id === selectedLabelId)?.name ?? ""));
    });
    // Two-step inline confirm: window.confirm never returns in WKWebView.
    let deleteArmed = false;
    let deleteTimer = 0;
    deleteLabelBtn.addEventListener("click", () => {
      if (selectedLabelId === null) {
        status.textContent = "Select a label to delete (root bucket cannot).";
        return;
      }
      if (!deleteArmed) {
        deleteArmed = true;
        deleteLabelBtn.textContent = "Confirm delete?";
        const targetId = selectedLabelId;
        // Python parity: warn with the subtree size (sub-labels + bookmarks removed).
        void Promise.all([
          loadLabels(),
          (app()?.ListFavourites as (() => Promise<Array<{ label_id?: number | null }>>) | undefined)?.() ??
            Promise.resolve([] as Array<{ label_id?: number | null }>),
        ]).then(([labels, items]) => {
          if (!deleteArmed || selectedLabelId !== targetId) return;
          const subtree = new Set<number>([targetId]);
          let changed = true;
          while (changed) {
            changed = false;
            for (const l of labels) {
              if (l.parent_id != null && subtree.has(l.parent_id) && !subtree.has(l.id)) {
                subtree.add(l.id);
                changed = true;
              }
            }
          }
          const favCount = items.filter((it) => it.label_id != null && subtree.has(it.label_id)).length;
          const labelCount = subtree.size - 1;
          if (favCount > 0 || labelCount > 0) {
            status.textContent = `Delete this label and ${labelCount} sub-label(s), removing ${favCount} bookmark(s) under it? Click Delete again to confirm.`;
          }
        });
        deleteTimer = window.setTimeout(() => {
          deleteArmed = false;
          deleteLabelBtn.textContent = "Delete";
        }, 4000);
        return;
      }
      window.clearTimeout(deleteTimer);
      deleteArmed = false;
      deleteLabelBtn.textContent = "Delete";
      const targetId = selectedLabelId;
      void loadLabels().then((labels) => {
        const name = labels.find((l) => l.id === targetId)?.name ?? "?";
        const path = labelPath(labels, targetId);
        void (app()?.DeleteLabel as ((id: number) => Promise<void>) | undefined)?.(targetId).then(() => {
          lifecycleLog?.(`bookmark: Deleted label '${name}' (${path})`);
          selectedLabelId = null;
          status.textContent = "Label and its bookmarks removed.";
          void reloadTree();
          void reloadItems();
        });
      });
    });
    labelRow.appendChild(newLabelBtn);
    labelRow.appendChild(renameBtn);
    labelRow.appendChild(deleteLabelBtn);

    // Anki interchange: the file extension picks the format (Qt tooltip parity).
    const exportBtn = el("button", "Export") as HTMLButtonElement;
    exportBtn.title =
      "Save bookmarks as Anki-compatible plain text (tab-separated headword, note and deck path with :: separators — re-importable via Import), JSON / CSV, or an Anki package (.apkg). The file extension picks the format.";
    const importBtn = el("button", "Import") as HTMLButtonElement;
    importBtn.title =
      "Import Anki 'Notes in Plain Text' files (#separator/#html directives, tab-separated headword / note / deck columns) or Anki packages (.apkg). The deck column carries label paths (:: separated); files without deck info land at the top level.";
    const status = el("p");
    status.id = "bookmark-status";

    exportBtn.addEventListener("click", () => {
      void (async () => {
        // Wails v2 has no JS dialog API: the Go binding opens the native dialog.
        const choose = app()?.ChooseExportPath as (() => Promise<string>) | undefined;
        const path = choose ? await choose() : "";
        if (path === "") return; // user cancelled
        const api = app()?.ExportToFile as ((f: string, p: string) => Promise<void>) | undefined;
        if (!api) return;
        const lower = path.toLowerCase();
        const format = lower.endsWith(".json")
          ? "json"
          : lower.endsWith(".csv")
            ? "csv"
            : lower.endsWith(".apkg")
              ? "apkg"
              : "text";
        try {
          await api(format, path);
          status.textContent = `Exported to ${path}`;
          lifecycleLog?.(`bookmark: Exported bookmarks to '${path.split(/[\\/]/).pop() ?? path}'`);
        } catch (err) {
          status.textContent = String(err);
          lifecycleLog?.(`bookmark: Failed export (${String(err)})`);
        }
      })();
    });

    importBtn.addEventListener("click", () => {
      void (async () => {
        const choose = app()?.ChooseImportPath as (() => Promise<string>) | undefined;
        const path = choose ? await choose() : "";
        if (path === "") return; // user cancelled
        const api = app()?.ImportFromFile as ((p: string) => Promise<{ imported: number; skipped: number; no_deck_info?: boolean }>) | undefined;
        if (!api) return;
        try {
          const result = await api(path);
          const details: string[] = [];
          if (result.no_deck_info) details.push("no deck info in file");
          if (result.skipped) details.push(`${result.skipped} skipped as duplicates/invalid`);
          status.textContent = `Imported ${result.imported}, skipped ${result.skipped}` +
            (details.length ? ` (${details.join("; ")})` : "");
          lifecycleLog?.(
            `bookmark: Imported ${result.imported} bookmarks from '${path.split(/[\\/]/).pop() ?? path}'` +
              (details.length ? ` (${details.join("; ")})` : ""),
          );
          // Importing changes both labels and items (Python worker refreshes app state).
          bookmarkRefreshSink?.();
        } catch (err) {
          status.textContent = String(err);
          lifecycleLog?.(`bookmark: Failed import (${String(err)})`);
        }
      })();
    });

    const leftControls = el("div");
    leftControls.id = "fav-left-controls";
    leftControls.appendChild(labelRow);
    const interchangeRow = el("div");
    interchangeRow.className = "row-flex";
    interchangeRow.appendChild(exportBtn);
    interchangeRow.appendChild(importBtn);
    leftControls.appendChild(interchangeRow);
    leftControls.appendChild(editorBox);

    // -- Right pane: favourite items with expandable detail + Move/Remove ----------
    const right = el("div");
    right.className = "fav-right";
    const itemsHost = el("div");
    itemsHost.id = "fav-items";
    // ExtendedSelection parity with Qt: Cmd/Ctrl toggles, Shift selects a range;
    // Move to… / Remove operate on every selected bookmark.
    const selectedItems = new Map<number, FavItem>();
    let orderedItems: FavItem[] = [];
    let lastClickedIndex = -1;

    function refreshSelectionClasses(): void {
      for (const child of Array.from(itemsHost.querySelectorAll(".tree-row.item"))) {
        const id = Number((child as HTMLElement).dataset.favId);
        child.classList.toggle("selected", selectedItems.has(id));
      }
    }

    // Python _render_snapshot wording: provenance line, numbered senses with
    // meaning_zh lines, pronunciation. Prefers the cloned snapshot; items without
    // one lazily fetch lexical-pack detail (Python's load_favourite_detail).
    async function renderDetail(item: FavItem, detail: HTMLElement): Promise<void> {
      type Snap = {
        status?: string;
        origins?: Array<{ kind?: string }>;
        cached?: boolean;
        senses?: Array<{ part_of_speech?: string | null; definition_en?: string | null; meaning_zh?: string[] | null }>;
        ipa?: string | null;
        pinyin?: string | null;
      };
      const linesFrom = (snap: Snap, provenance: string): string => {
        const lines = [provenance];
        (snap.senses ?? []).forEach((sense, index) => {
          const parts = [sense.part_of_speech, sense.definition_en].filter(Boolean);
          lines.push(`${index + 1}. ${parts.length ? parts.join(" — ") : "(no definition recorded)"}`);
          if (sense.meaning_zh?.length) lines.push("中文：" + sense.meaning_zh.join(" / "));
        });
        const phonetic = snap.ipa || snap.pinyin;
        if (phonetic) lines.push(`Pronunciation: ${phonetic}`);
        return lines.join("\n");
      };

      if (item.result_json) {
        try {
          const snap = JSON.parse(item.result_json) as Snap;
          detail.textContent = linesFrom(snap, provenanceFromResult(snap));
        } catch {
          detail.textContent = "Stored detail could not be read.";
        }
        return;
      }
      // No snapshot: lexical-pack detail only (Python workers._load_favourite_detail;
      // never a model/web lookup).
      type LexEntry = {
        source_id?: string;
        part_of_speech?: string | null;
        definition_en?: string | null;
        meaning_zh?: string[] | null;
        ipa?: string | null;
        pinyin?: string | null;
      };
      const detailApi = app()?.FavouriteDetail as
        | ((headword: string, language: string) => Promise<LexEntry[] | null>)
        | undefined;
      detail.textContent = "Loading detail…";
      if (!detailApi) {
        detail.textContent = "No lexical entry in the bundled pack.";
        return;
      }
      try {
        const entries = (await detailApi(item.headword, item.language)) ?? [];
        if (entries.length === 0) {
          detail.textContent = "No lexical entry in the bundled pack.";
          return;
        }
        const lines: string[] = [];
        for (const entry of entries) {
          if (entry.ipa || entry.pinyin) lines.push(`Pronunciation: ${entry.ipa || entry.pinyin}`);
          const parts = [entry.part_of_speech, entry.definition_en].filter(Boolean);
          const text = parts.length ? parts.join(" — ") : "(no definition recorded)";
          lines.push(`${text}  [${entry.source_id ?? ""}]`);
          if (entry.meaning_zh?.length) lines.push("中文：" + entry.meaning_zh.join(" / "));
        }
        detail.textContent = lines.join("\n");
      } catch (err) {
        detail.textContent = `Detail unavailable: ${String(err)}`;
      }
    }

    async function reloadItems(): Promise<void> {
      const api = app()?.ListFavourites as (() => Promise<FavItem[]>) | undefined;
      if (!api) return;
      const items = await api();
      itemsHost.textContent = "";
      selectedItems.clear();
      lastClickedIndex = -1;
      // Python _refresh_fav_list: the root bucket filters to unlabelled items.
      orderedItems = items.filter((item) =>
        selectedLabelId === null ? item.label_id == null : item.label_id === selectedLabelId,
      );
      orderedItems.forEach((item, index) => {
        const row = el("div");
        row.className = "tree-row item";
        row.dataset.favId = String(item.id);
        const rowLabel = el("span", `${item.headword} (${item.language})`); // Python format
        rowLabel.className = "tree-row-label";
        row.appendChild(rowLabel);
        const copyWordBtn = el("button", "Copy") as HTMLButtonElement;
        copyWordBtn.className = "row-copy";
        copyWordBtn.title = `Copy '${item.headword}'`;
        copyWordBtn.addEventListener("click", (e) => {
          e.stopPropagation(); // copy, don't change selection or expand
          void flashCopied(copyWordBtn);
          navigator.clipboard?.writeText(item.headword).catch(() => {});
        });
        row.appendChild(copyWordBtn);
        const detail = el("pre");
        detail.className = "fav-detail";
        const detailWrap = el("div");
        detailWrap.className = "fav-detail-wrap";
        detailWrap.style.display = "none";
        const copyDetailBtn = el("button", "Copy") as HTMLButtonElement;
        copyDetailBtn.className = "row-copy detail-copy";
        copyDetailBtn.title = "Copy detail";
        copyDetailBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          void flashCopied(copyDetailBtn);
          navigator.clipboard?.writeText(detail.textContent ?? "").catch(() => {});
        });
        detailWrap.appendChild(copyDetailBtn);
        detailWrap.appendChild(detail);
        let loaded = false;
        row.addEventListener("click", (event) => {
          const mouse = event as MouseEvent;
          if (mouse.shiftKey && lastClickedIndex >= 0) {
            const [from, to] = lastClickedIndex < index ? [lastClickedIndex, index] : [index, lastClickedIndex];
            selectedItems.clear();
            for (let i = from; i <= to; i++) {
              const target = orderedItems[i];
              if (target) selectedItems.set(target.id, target);
            }
          } else if (mouse.metaKey || mouse.ctrlKey) {
            if (selectedItems.has(item.id)) selectedItems.delete(item.id);
            else selectedItems.set(item.id, item);
          } else {
            selectedItems.clear();
            selectedItems.set(item.id, item);
          }
          lastClickedIndex = index;
          refreshSelectionClasses();
          if (!mouse.shiftKey && !mouse.metaKey && !mouse.ctrlKey) {
            const open = detailWrap.style.display === "none";
            detailWrap.style.display = open ? "" : "none";
            if (open && !loaded) {
              loaded = true; // lazy + once per row (Python's _on_fav_item_expanded)
              void renderDetail(item, detail);
            }
          }
        });
        itemsHost.appendChild(row);
        itemsHost.appendChild(detailWrap);
      });
    }

    const moveRemoveRow = el("div");
    moveRemoveRow.className = "row-flex";
    const moveBtn = el("button", "Move to…") as HTMLButtonElement;
    const removeBtn = el("button", "Remove") as HTMLButtonElement;
    // Python parity: Move to… opens the label-tree popup (label picker menu), not
    // a typed prompt; applies to every selected bookmark.
    moveBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (selectedItems.size === 0) {
        status.textContent = "Select bookmark(s) first.";
        return;
      }
      const targets = Array.from(selectedItems.values());
      void (async () => {
        const labels = await loadLabels();
        const menu = el("div");
        menu.className = "popup-menu";
        const rect = moveBtn.getBoundingClientRect();
        menu.style.left = `${rect.left}px`;
        menu.style.top = `${rect.bottom + 2}px`;
        const pick = (labelID: number | null): void => {
          void (async () => {
            const moved: FavItem[] = [];
            for (const item of targets) {
              if ((item.label_id ?? null) === labelID) continue;
              await (app()?.MoveFavourite as ((id: number, lid: number | null) => Promise<void>) | undefined)?.(
                item.id, labelID);
              lifecycleLog?.(`bookmark: Moved '${item.headword}'`);
              moved.push(item);
            }
            const path = labelID === null ? "Bookmark (root)" : labelPath(labels, labelID);
            status.textContent = moved.length
              ? `Moved ${moved.length} bookmark(s) to ${path}.`
              : `Already in ${path}.`;
            void reloadItems();
          })();
        };
        const item = (text: string, depth: number, onClick: () => void): void => {
          const row = el("div", text);
          row.className = "popup-item";
          row.style.paddingLeft = `${8 + depth * 14}px`;
          row.addEventListener("click", (ev) => {
            ev.stopPropagation();
            menu.remove();
            onClick();
          });
          menu.appendChild(row);
        };
        item("Bookmark (no label)", 0, () => pick(null));
        const renderLevel = (parent: number | null, depth: number): void => {
          for (const l of labels.filter((lb) => (lb.parent_id ?? null) === parent)) {
            item(l.name, depth, () => pick(l.id));
            renderLevel(l.id, depth + 1);
          }
        };
        renderLevel(null, 1);
        document.body.appendChild(menu);
        const mrect = menu.getBoundingClientRect();
        let top = rect.bottom + 2;
        if (top + mrect.height > window.innerHeight - 8) top = Math.max(8, window.innerHeight - mrect.height - 8);
        menu.style.top = `${top}px`;
        document.addEventListener("click", () => menu.remove(), { once: true });
      })();
    });
    removeBtn.addEventListener("click", () => {
      if (selectedItems.size === 0) {
        status.textContent = "Select bookmark(s) first.";
        return;
      }
      const targets = Array.from(selectedItems.values());
      void (async () => {
        let removed = 0;
        for (const item of targets) {
          await (app()?.RemoveFavourite as ((h: string, l: string) => Promise<void>) | undefined)?.(
            item.headword, item.language);
          lifecycleLog?.(`bookmark: Removed '${item.headword}'`);
          removed++;
        }
        status.textContent = `Removed ${removed} bookmark(s).`;
        void reloadItems();
      })();
    });
    moveRemoveRow.appendChild(moveBtn);
    moveRemoveRow.appendChild(removeBtn);

    const rightControls = el("div");
    rightControls.id = "fav-right-controls";
    rightControls.appendChild(moveRemoveRow);

    // Python fav_split structure: left pane = tree + label row + interchange row +
    // inline editor; right pane = items + Move to…/Remove; status sits BELOW the split.
    const split = el("div");
    split.className = "fav-split";
    const leftCol = el("div");
    leftCol.className = "fav-left";
    leftCol.appendChild(tree);
    leftCol.appendChild(leftControls);
    const rightCol = el("div");
    rightCol.className = "fav-right";
    rightCol.appendChild(itemsHost);
    rightCol.appendChild(rightControls);

    const handle = el("div");
    handle.className = "fav-handle";
    let dragging = false;
    handle.addEventListener("pointerdown", (e) => {
      dragging = true;
      (e.target as HTMLElement).setPointerCapture(e.pointerId);
    });
    handle.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const rect = split.getBoundingClientRect();
      // Minimal left-pane width enforced: cannot drag narrower than 200px.
      const px = Math.min(Math.max(e.clientX - rect.left, 200), rect.width - 160);
      leftCol.style.flex = `0 0 ${px}px`;
    });
    handle.addEventListener("pointerup", () => {
      dragging = false;
    });

    split.appendChild(leftCol);
    split.appendChild(handle);
    split.appendChild(rightCol);
    page.appendChild(split);
    page.appendChild(status); // outside the split, like Python's fav_layout
    const bookmarkLog = buildProcessLog("bookmark");
    bookmarkLog.mount(page);
    logPanels.bookmark = bookmarkLog;
    bookmarkRefreshSink = () => {
      void reloadTree();
      void reloadItems();
    };
    void reloadTree();
    void reloadItems();
    return page;
}

// -- Compose pane --------------------------------------------------------------------

function buildComposePane(): HTMLElement {
  const page = el("div");
  page.id = "compose-page";
  const input = el("textarea") as HTMLTextAreaElement;
  input.id = "compose-input";
  input.rows = 4;
  input.placeholder = 'Paste or type the email/message — plus what you need, e.g. "write a reply"…';
  const toneSelect = el("select") as HTMLSelectElement;
  toneSelect.id = "compose-tone";
  // REWRITE_TONES parity: neutral/professional/friendly/concise.
  for (const [value, label] of [["neutral", "Neutral"], ["professional", "Professional"], ["friendly", "Friendly"], ["concise", "Concise"]]) {
    const opt = el("option", label) as HTMLOptionElement;
    opt.value = value;
    toneSelect.appendChild(opt);
  }
  const send = el("button", "Generate"); // Qt composer button label parity
  const cancelBtn = el("button", "Stop") as HTMLButtonElement;
  cancelButtons.compose = cancelBtn;
  cancelBtn.style.display = "none"; // shown only while a compose is in flight
  const status = el("p"); // Qt _compose_status: caveat / 'Rewriting…' / cleared on success
  status.id = "compose-status";
  const conversation = el("div");
  conversation.id = "compose-conversation";

  let thinkingTarget: HTMLElement | null = null;
  let liveThinkingEl: HTMLElement | null = null;
  // Request sequence guard: Cancel discards late results (Python request_id rule).
  let composeSeq = 0;
  // Seed conversation bubbles ONCE from persistent rewrite history (amendment
  // 2026-12-27). liveKeys guards the race where a fast live result lands before
  // the first history emission resolves — without it the just-recorded rewrite
  // would seed twice.
  const liveKeys = new Set<string>();
  let seeded = false;

  // Slack-style message rows (Python _add_compose_bubble parity): bold sender +
  // muted timestamp on the meta line, action buttons right; body below; a divider
  // between conversation turns; hint hidden after the first message.
  let messageCount = 0;

  function formatTimestamp(moment: Date): string {
    const pad = (n: number): string => String(n).padStart(2, "0");
    const clock = `${pad(moment.getHours())}:${pad(moment.getMinutes())}`;
    const now = new Date();
    const month = moment.toLocaleString("en-US", { month: "short" });
    if (moment.toDateString() === now.toDateString()) return clock;
    if (moment.getFullYear() === now.getFullYear()) return `${month} ${moment.getDate()}, ${clock}`;
    return `${month} ${moment.getDate()}, ${moment.getFullYear()} ${clock}`;
  }

  function addMessageRow(opts: {
    text: string;
    header: string;
    footer?: string | null;
    assistant?: boolean;
    refineText?: string;
    timestamp?: string;
  }): HTMLElement {
    if (messageCount > 0 && !opts.assistant) {
      const divider = el("div");
      divider.className = "message-divider";
      conversation.appendChild(divider);
    }
    const row = el("div");
    row.className = "compose-message";
    const meta = el("div");
    meta.className = "compose-message-meta";
    const title = el("strong", opts.header);
    meta.appendChild(title);
    if (opts.timestamp) {
      const time = el("span", opts.timestamp);
      time.className = "muted time-label";
      meta.appendChild(time);
    }
    const spacer = el("div");
    spacer.style.flex = "1";
    meta.appendChild(spacer);
    if (opts.refineText !== undefined) {
      const refine = el("button", "Refine") as HTMLButtonElement;
      refine.addEventListener("click", () => {
        input.value = opts.refineText ?? "";
        status.textContent = "Loaded — adjust tone/text and Rewrite";
      });
      meta.appendChild(refine);
    }
    const copy = el("button", "Copy") as HTMLButtonElement;
    copy.addEventListener("click", () => {
      void flashCopied(copy);
      navigator.clipboard?.writeText(opts.text).catch(() => {});
    });
    meta.appendChild(copy);
    row.appendChild(meta);
    const body = el("div", opts.text);
    body.className = "compose-message-body";
    row.appendChild(body);
    if (opts.footer) {
      const note = el("div", opts.footer);
      note.className = "muted note-label";
      row.appendChild(note);
    }
    conversation.appendChild(row);
    messageCount += 1;
    hint.style.display = "none";
    return row;
  }

  function addThinkingFrame(reasoning: string): void {
    const details = el("details") as HTMLDetailsElement;
    details.className = "thinking-process";
    const summary = el("summary", "Thinking process ▸");
    details.addEventListener("toggle", () => {
      summary.textContent = details.open ? "Thinking process ▾" : "Thinking process ▸";
    });
    details.appendChild(summary);
    const pre = el("pre");
    pre.textContent = reasoning;
    details.appendChild(pre);
    details.addEventListener("toggle", () => {
      summary.textContent = details.open ? "Thinking process ▾" : "Thinking process ▸";
    });
    conversation.appendChild(details);
    conversation.scrollTop = conversation.scrollHeight;
  }

  async function seedFromHistory(): Promise<void> {
    if (seeded) return;
    seeded = true;
    const api = app()?.ListRewrites as ((limit: number) => Promise<Array<{ original_text: string; tone: string; rewritten?: string | null; note?: string | null; created_at_utc?: string }>>) | undefined;
    if (!api) return;
    const rows = await api(50);
    for (const row of rows.reverse()) { // oldest first reads naturally in chat order
      const key = `${row.original_text}|${row.tone}`;
      if (liveKeys.has(key)) continue;
      const stamp = row.created_at_utc ? formatTimestamp(new Date(row.created_at_utc)) : undefined;
      addMessageRow({ text: row.original_text, header: `You · ${row.tone}`, timestamp: stamp, refineText: row.original_text });
      if (row.rewritten) {
        addMessageRow({ text: row.rewritten, header: "AI-generated — unverified", footer: row.note, assistant: true, timestamp: stamp });
      }
    }
  }

  send.addEventListener("click", () => {
    const text = input.value.trim();
    if (text === "") return;
    liveKeys.add(`${text}|${toneSelect.value}`);
    status.textContent = "Rewriting…";
    lifecycleLog?.("compose: Submitted");
    const requestSeq = ++composeSeq;

    // Live thinking section while the model streams (Python _start_live_thinking).
    const liveThinking = el("details") as HTMLDetailsElement;
    liveThinkingEl = liveThinking;
    liveThinking.open = true;
    liveThinking.className = "thinking-process";
    const liveSummary = el("summary", "Thinking…");
    const liveBody = el("pre");
    liveThinking.appendChild(liveSummary);
    liveThinking.appendChild(liveBody);
    conversation.appendChild(liveThinking);
    thinkingTarget = liveBody;

    const api = app()?.Compose as ((text: string, tone: string) => Promise<ComposeView>) | undefined;
    if (!api) {
      liveThinking.remove();
      liveThinkingEl = null;
      status.textContent = "Backend not connected — build with wails to enable compose.";
      return;
    }
    setBusy("compose", true);
    void api(text, toneSelect.value)
      .finally(() => {
        if (requestSeq === composeSeq) setBusy("compose", false);
      })
      .then(
      (view) => {
        if (requestSeq !== composeSeq) return; // cancelled/superseded
        liveThinking.remove();
        liveThinkingEl = null;
        thinkingTarget = null;
        const r = view.result;
        if (!r || r.status !== "found" || !r.rewritten) {
          // Qt parity: honest degradation text (e.g. "No local model is available
          // for rewriting.") — no dead entries in the conversation.
          status.textContent = r?.caveat ?? "No result";
          lifecycleLog?.(`compose: Unavailable (${r?.caveat ?? "no result"})`);
          return;
        }
        status.textContent = "";
        const detail = r.cached ? "cached replay" : "";
        lifecycleLog?.(`compose: Completed${detail ? ` (${detail})` : ""}`);
        if (r.note) lifecycleLog?.(`compose: Added note (${r.note})`);
        const stamp = formatTimestamp(new Date());
        // Slack-style rows in Python's order: user row, thinking between, answer.
        addMessageRow({
          text: r.original_text ?? text,
          header: `You · ${r.tone ?? toneSelect.value}`,
          timestamp: stamp,
        });
        const streamed = (liveBody.textContent ?? "").trim();
        const reasoning = streamed !== "" ? streamed : (r.reasoning ?? "");
        if (reasoning.trim() !== "") addThinkingFrame(reasoning);
        addMessageRow({
          text: r.rewritten,
          header: "AI-generated — unverified" + (r.cached ? " (cached)" : ""),
          footer: r.note,
          assistant: true,
          timestamp: stamp,
        });
      },
      (err: unknown) => {
        if (requestSeq !== composeSeq) return; // cancelled: keep "Cancelled" state
        liveThinking.remove();
        liveThinkingEl = null;
        thinkingTarget = null;
        status.textContent = String(err);
        lifecycleLog?.(`compose: Failed (${String(err)})`);
      },
    );
  });

  cancelBtn.addEventListener("click", () => {
    composeSeq += 1; // discard any late result from the cancelled request
    liveThinkingEl?.remove();
    liveThinkingEl = null;
    thinkingTarget = null;
    setBusy("compose", false);
    status.textContent = "Cancelled";
    lifecycleLog?.("compose: Cancelled");
    void (app()?.CancelCompose as (() => Promise<void>) | undefined)?.();
  });

  // Live thinking deltas arrive as named events while a compose is in flight.
  onRuntimeEvent("compose-reasoning", (payload) => {
    if (thinkingTarget && typeof payload === "string") {
      thinkingTarget.textContent = (thinkingTarget.textContent ?? "") + payload;
      // Auto-scroll: the streamed deliberation must follow the tail (field report).
      thinkingTarget.scrollTop = thinkingTarget.scrollHeight;
      conversation.scrollTop = conversation.scrollHeight;
    }
  });

  // Qt order (vertical splitter parity): conversation on top, composer below.
  const hint = el("p", 'Paste an email or message — with a request if you have one (e.g. "write a reply about the payment") — pick a tone, and Generate.');
  hint.className = "muted";
  conversation.appendChild(hint);

  const split = el("div");
  split.className = "compose-split";
  const splitHandle = el("div");
  splitHandle.className = "compose-handle";
  let composerHeight = 150;
  const composerBox = el("div");
  composerBox.className = "compose-composer";
  composerBox.style.height = `${composerHeight}px`;
  const row = el("div");
  row.className = "row-flex";
  const toneLabel = el("label", "Tone:");
  const spacer = el("div");
  spacer.style.flex = "1";
  // Two-step in-place confirmation (Qt amendment 2026-12-27f): window.confirm is
  // blocked in WKWebView, so arm on first click and execute on the second within 4 s.
  const clearBtn = el("button", "Clear history") as HTMLButtonElement;
  let clearArmed = false;
  let clearTimer = 0;
  clearBtn.addEventListener("click", () => {
    if (!clearArmed) {
      clearArmed = true;
      clearBtn.textContent = "Confirm clear?";
      clearTimer = window.setTimeout(() => {
        clearArmed = false;
        clearBtn.textContent = "Clear history";
      }, 4000);
      return;
    }
    window.clearTimeout(clearTimer);
    clearArmed = false;
    clearBtn.textContent = "Clear history";
    void (app()?.ClearRewriteHistory as (() => Promise<void>) | undefined)?.().then(() => {
      seeded = false;
      liveKeys.clear();
      messageCount = 0;
      conversation.textContent = "";
      hint.style.display = "";
      conversation.appendChild(hint);
      status.textContent = "";
      input.value = "";
    });
  });
  row.appendChild(toneLabel);
  row.appendChild(toneSelect);
  row.appendChild(send);
  row.appendChild(cancelBtn);
  row.appendChild(spacer);
  row.appendChild(clearBtn);
  composerBox.appendChild(input);
  composerBox.appendChild(row);
  split.appendChild(conversation);
  split.appendChild(splitHandle);
  split.appendChild(composerBox);
  // Vertical splitter drag (Python QSplitter parity; field feedback 2026-12-27).
  splitHandle.addEventListener("pointerdown", (e) => {
    const startY = e.clientY;
    const startHeight = composerHeight;
    splitHandle.setPointerCapture(e.pointerId);
    const onMove = (ev: PointerEvent): void => {
      const bounds = split.getBoundingClientRect();
      const maxHeight = Math.max(100, bounds.height - 140);
      composerHeight = Math.min(Math.max(startHeight - (ev.clientY - startY), 96), maxHeight);
      composerBox.style.height = `${composerHeight}px`;
    };
    const onUp = (): void => {
      splitHandle.removeEventListener("pointermove", onMove);
      splitHandle.removeEventListener("pointerup", onUp);
    };
    splitHandle.addEventListener("pointermove", onMove);
    splitHandle.addEventListener("pointerup", onUp);
  });
  page.appendChild(split);
  page.appendChild(status);
  const composeLog = buildProcessLog("compose");
  composeLog.mount(page);
  logPanels.compose = composeLog;

  void seedFromHistory();
  return page;
}

// -- Settings dialog surface -----------------------------------------------------------

let settingsReload: (() => void) | null = null;

function buildSettingsOverlay(): HTMLElement {
  const overlay = el("div");
  overlay.id = "settings-overlay";
  overlay.style.display = "none";
  const dialog = el("div");
  dialog.id = "settings-dialog";

  // Header with title and a cross close button (user request).
  const header = el("div");
  header.className = "settings-header";
  const titleWrap = el("div");
  const title = el("h2", "Settings");
  title.className = "settings-title";
  const subtitle = el("p", "Appearance, AI backend, model management and privacy");
  subtitle.className = "settings-subtitle";
  titleWrap.appendChild(title);
  titleWrap.appendChild(subtitle);
  const closeBtn = el("button", "✕") as HTMLButtonElement;
  closeBtn.id = "settings-close";
  closeBtn.className = "dialog-close";
  closeBtn.title = "Close settings";
  closeBtn.setAttribute("aria-label", "Close settings");
  header.appendChild(titleWrap);
  header.appendChild(closeBtn);

  const page = el("div");
  page.id = "settings-page";

  const section = (titleText: string): HTMLElement => {
    const group = el("div");
    group.className = "settings-group";
    group.appendChild(el("h3", titleText));
    return group;
  };
  const field = (labelText: string, control: HTMLElement, hint?: string): HTMLElement => {
    const wrap = el("div");
    wrap.className = "settings-field";
    const label = el("label", labelText) as HTMLLabelElement;
    if (control.id !== "") label.htmlFor = control.id;
    wrap.appendChild(label);
    wrap.appendChild(control);
    if (hint) wrap.appendChild(el("p", hint));
    return wrap;
  };

  // -- Appearance (§11): System/Light/Dark, applied on Save ------------------------
  const appearanceGroup = section("Appearance");
  const themeSelect = el("select") as HTMLSelectElement;
  themeSelect.id = "theme-select";
  for (const [value, label] of [["system", "System"], ["light", "Light"], ["dark", "Dark"]]) {
    const opt = el("option", label) as HTMLOptionElement;
    opt.value = value;
    themeSelect.appendChild(opt);
  }
  appearanceGroup.appendChild(field("Theme", themeSelect, "Applies to the whole app when saved."));

  // -- AI backend (ADR-0001): none | local | remote -------------------------------
  const backendGroup = section("AI backend");
  const backendSelect = el("select") as HTMLSelectElement;
  backendSelect.id = "backend-select";
  for (const [value, label] of [
    ["none", "Dictionary only"],
    ["local", "Local model (download required)"],
    ["remote", "Remote provider (own API key)"],
  ]) {
    const opt = el("option", label) as HTMLOptionElement;
    opt.value = value;
    backendSelect.appendChild(opt);
  }
  backendGroup.appendChild(field("AI features use", backendSelect));

  const remoteFields = el("div");
  remoteFields.className = "settings-subgroup";
  remoteFields.id = "remote-fields";

  const providerSelect = el("select") as HTMLSelectElement;
  providerSelect.id = "provider-select";
  for (const [value, label] of [["openai_compat", "OpenAI-compatible"], ["anthropic", "Anthropic"]]) {
    const opt = el("option", label) as HTMLOptionElement;
    opt.value = value;
    providerSelect.appendChild(opt);
  }
  remoteFields.appendChild(field("Provider", providerSelect));

  const baseUrlInput = el("input") as HTMLInputElement;
  baseUrlInput.id = "backend-base-url";
  baseUrlInput.placeholder = "Base URL (default: the provider endpoint)";
  remoteFields.appendChild(field("Base URL", baseUrlInput));

  const modelInput = el("input") as HTMLInputElement;
  modelInput.id = "backend-model";
  modelInput.placeholder = "Model name, e.g. gpt-4o-mini";
  remoteFields.appendChild(field("Model", modelInput));

  const keyField = el("div");
  keyField.className = "settings-field";
  const keyLabel = el("label", "API key") as HTMLLabelElement;
  keyLabel.htmlFor = "backend-api-key";
  const keyRow = el("div");
  keyRow.className = "row-flex";
  const keyInput = el("input") as HTMLInputElement;
  keyInput.type = "password";
  keyInput.id = "backend-api-key";
  keyInput.placeholder = "Paste a new API key";
  const forgetKeyBtn = el("button", "Forget stored key") as HTMLButtonElement;
  keyRow.appendChild(keyInput);
  keyRow.appendChild(forgetKeyBtn);
  keyField.appendChild(keyLabel);
  keyField.appendChild(keyRow);
  const keyStatus = el("p");
  keyStatus.id = "key-status";
  keyStatus.className = "settings-inline-status";
  keyField.appendChild(keyStatus);
  remoteFields.appendChild(keyField);
  backendGroup.appendChild(remoteFields);
  backendGroup.appendChild(
    el(
      "p",
      "Backend and provider changes apply on the next launch. The API key is stored in an owner-only file and never logged.",
    ),
  );

  // -- Local model (plan §13) -----------------------------------------------------
  const modelGroup = section("Local model");
  const modelStatus = el("p");
  modelStatus.id = "model-status";
  const progressBar = el("progress") as HTMLProgressElement;
  progressBar.id = "model-progress";
  progressBar.style.display = "none";
  const modelButtons = el("div");
  modelButtons.className = "row-flex";
  const verifyBtn = el("button", "Verify integrity") as HTMLButtonElement;
  const downloadBtn = el("button", "Download / repair") as HTMLButtonElement;
  const cancelModelBtn = el("button", "Cancel download") as HTMLButtonElement;
  cancelModelBtn.style.display = "none";
  modelButtons.appendChild(verifyBtn);
  modelButtons.appendChild(downloadBtn);
  modelButtons.appendChild(cancelModelBtn);
  modelGroup.appendChild(modelStatus);
  modelGroup.appendChild(progressBar);
  modelGroup.appendChild(modelButtons);
  modelGroup.appendChild(
    el(
      "p",
      "The dictionary works fully offline without a model. AI enrichment and translation use the pinned local model only when it is installed and verified.",
    ),
  );

  const MODEL_PROFILE = "qwen3-4b-ud-q3kxl";

  async function refreshModelStatus(): Promise<void> {
    const api = app()?.ModelStatus as ((p: string) => Promise<{ state: string; expected_size: number }>) | undefined;
    if (!api) return;
    const view = await api(MODEL_PROFILE);
    // Wording parity with Qt's _apply_model_status (sizes in GB).
    const sizeGb = (view.expected_size ?? 0) / 1e9;
    if (view.state === "verified") {
      modelStatus.textContent = `Local model installed and verified (${sizeGb.toFixed(2)} GB).`;
      downloadBtn.textContent = "Download again (repair)";
    } else if (view.state === "unverified") {
      modelStatus.textContent = `Local model installed (${sizeGb.toFixed(2)} GB) — integrity not verified yet.`;
      downloadBtn.textContent = "Download / repair";
    } else if (view.state === "corrupt") {
      modelStatus.textContent = "Local model artifact is corrupt or the wrong size — download again.";
      downloadBtn.textContent = "Download / repair";
    } else {
      modelStatus.textContent = `Model not installed — AI features need a one-time download (${sizeGb.toFixed(2)} GB).`;
      downloadBtn.textContent = "Download / repair";
    }
    verifyBtn.disabled = view.state === "missing";
    progressBar.style.display = "none";
    cancelModelBtn.style.display = "none";
  }

  verifyBtn.addEventListener("click", () => {
    modelStatus.textContent = "Verifying integrity (SHA-256) …";
    verifyBtn.disabled = true;
    lifecycleLog?.("settings: Started integrity verification (SHA-256)");
    void (app()?.VerifyModel as ((p: string) => Promise<boolean>) | undefined)?.(MODEL_PROFILE).then((ok) => {
      modelStatus.textContent = ok ? "Model integrity verified (SHA-256 OK)." : "Model integrity check failed.";
      return refreshModelStatus();
    });
  });
  downloadBtn.addEventListener("click", () => {
    modelStatus.textContent = "Downloading model — progress below; verified before activation.";
    downloadBtn.disabled = true;
    progressBar.style.display = "";
    cancelModelBtn.style.display = "";
    lifecycleLog?.("settings: Started model download (verified before activation)");
    void (app()?.DownloadModel as ((p: string) => Promise<string>) | undefined)?.(MODEL_PROFILE).then(
      () => {
        downloadBtn.disabled = false;
        return refreshModelStatus();
      },
      (err: unknown) => {
        downloadBtn.disabled = false;
        modelStatus.textContent = `Model download failed: ${String(err)}`;
      },
    );
  });
  cancelModelBtn.addEventListener("click", () => void (app()?.CancelModelDownload as (() => Promise<void>) | undefined)?.());

  onRuntimeEvent("model-progress", (payload) => {
    const p = payload as { done?: number; total?: number } | null;
    if (p && typeof p.total === "number" && p.total > 0) {
      progressBar.max = p.total;
      progressBar.value = Math.min(p.done ?? 0, p.total);
    }
  });

  // -- Sources & privacy (§8/§11): retrieval stays opt-in ---------------------------
  const privacyGroup = section("Sources & privacy");
  const retrievalWrap = el("div");
  retrievalWrap.className = "settings-check-row";
  const retrievalCheckbox = el("input") as HTMLInputElement;
  retrievalCheckbox.id = "retrieval-toggle";
  retrievalCheckbox.type = "checkbox";
  const retrievalLabel = el("label", "Allow online dictionary lookups") as HTMLLabelElement;
  retrievalLabel.htmlFor = "retrieval-toggle";
  retrievalWrap.appendChild(retrievalCheckbox);
  retrievalWrap.appendChild(retrievalLabel);
  privacyGroup.appendChild(retrievalWrap);
  privacyGroup.appendChild(
    el(
      "p",
      "When enabled, a term missing from the local dictionary is sent to en.wiktionary.org (MediaWiki API) to retrieve its definition. Only the searched word leaves the machine — never history or prompts. Definitions © Wiktionary contributors, CC BY-SA 4.0.",
    ),
  );

  page.appendChild(appearanceGroup);
  page.appendChild(backendGroup);
  page.appendChild(modelGroup);
  page.appendChild(privacyGroup);
  const settingsLog = buildProcessLog("settings");
  settingsLog.mount(page);
  logPanels.settings = settingsLog;

  // -- Footer: Save / Cancel with an explicit status indicator ---------------------
  const footer = el("div");
  footer.className = "settings-footer";
  const statusEl = el("span");
  statusEl.id = "settings-status";
  statusEl.className = "settings-status idle";
  statusEl.textContent = "No unsaved changes";
  const footerActions = el("div");
  footerActions.className = "settings-actions";
  const cancelBtn = el("button", "Cancel") as HTMLButtonElement;
  cancelBtn.id = "settings-cancel";
  const saveBtn = el("button", "Save") as HTMLButtonElement;
  saveBtn.id = "settings-save";
  saveBtn.className = "primary";
  footerActions.appendChild(cancelBtn);
  footerActions.appendChild(saveBtn);
  footer.appendChild(statusEl);
  footer.appendChild(footerActions);

  dialog.appendChild(header);
  dialog.appendChild(page);
  dialog.appendChild(footer);
  overlay.appendChild(dialog);

  // -- Staged form state ------------------------------------------------------------
  interface BackendInfo {
    backend: string;
    provider_type: string;
    base_url: string;
    model: string;
    has_openai_key?: boolean;
    has_anthropic_key?: boolean;
  }
  interface FormSnapshot {
    theme: string;
    backend: string;
    provider: string;
    base_url: string;
    model: string;
    retrieval: boolean;
  }
  let backendState: BackendInfo | null = null;
  let savedForm: FormSnapshot | null = null;

  const takeForm = (): FormSnapshot => ({
    theme: themeSelect.value,
    backend: backendSelect.value,
    provider: providerSelect.value,
    base_url: baseUrlInput.value.trim(),
    model: modelInput.value.trim(),
    retrieval: retrievalCheckbox.checked,
  });
  const sameForm = (a: FormSnapshot, b: FormSnapshot): boolean =>
    a.theme === b.theme &&
    a.backend === b.backend &&
    a.provider === b.provider &&
    a.base_url === b.base_url &&
    a.model === b.model &&
    a.retrieval === b.retrieval;
  const applyForm = (f: FormSnapshot): void => {
    themeSelect.value = f.theme;
    backendSelect.value = f.backend;
    providerSelect.value = f.provider;
    baseUrlInput.value = f.base_url;
    modelInput.value = f.model;
    retrievalCheckbox.checked = f.retrieval;
    updateBackendWidgets();
  };
  const isDirty = (): boolean =>
    savedForm !== null && (!sameForm(takeForm(), savedForm) || keyInput.value.trim() !== "");
  const showStatus = (text: string, kind: string): void => {
    statusEl.textContent = text;
    statusEl.className = `settings-status ${kind}`;
  };
  const refreshDirty = (message?: { text: string; kind: string }): boolean => {
    const dirty = isDirty();
    saveBtn.disabled = !dirty;
    cancelBtn.disabled = !dirty;
    if (message) showStatus(message.text, message.kind);
    else if (dirty) showStatus("Unsaved changes", "dirty");
    else showStatus("No unsaved changes", "idle");
    return dirty;
  };

  function updateKeyStatus(): void {
    if (!backendState) return;
    const has = providerSelect.value === "openai_compat" ? backendState.has_openai_key : backendState.has_anthropic_key;
    keyStatus.textContent = has ? "API key stored for this provider." : "No API key stored for this provider.";
  }

  function updateBackendWidgets(): void {
    // Remote config widgets are only meaningful when 'remote' is selected.
    const remoteSelected = backendSelect.value === "remote";
    for (const widget of [providerSelect, baseUrlInput, modelInput, keyInput, forgetKeyBtn]) {
      (widget as HTMLInputElement | HTMLButtonElement | HTMLSelectElement).disabled = !remoteSelected;
    }
    remoteFields.classList.toggle("disabled", !remoteSelected);
    updateKeyStatus();
  }

  async function load(): Promise<void> {
    showStatus("Loading…", "pending");
    const getSetting = app()?.GetSetting as ((k: string, d: string) => Promise<string>) | undefined;
    let theme = "system";
    let retrieval = false;
    if (getSetting) {
      try {
        const [tv, rv] = await Promise.all([
          getSetting("theme", "system"),
          getSetting("retrieval_enabled", "0"),
        ]);
        theme = tv;
        retrieval = rv === "1";
      } catch {
        // fall back to defaults when storage is unavailable
      }
    }
    themeSelect.value = theme;
    retrievalCheckbox.checked = retrieval;
    const getBackend = app()?.GetBackend as (() => Promise<BackendInfo>) | undefined;
    if (getBackend) {
      try {
        backendState = await getBackend();
      } catch {
        backendState = null;
      }
    }
    if (backendState) {
      backendSelect.value = backendState.backend || "local";
      providerSelect.value = backendState.provider_type || "openai_compat";
      baseUrlInput.value = backendState.base_url ?? "";
      modelInput.value = backendState.model ?? "";
    } else {
      backendSelect.value = backendSelect.value || "local";
    }
    keyInput.value = "";
    updateBackendWidgets();
    savedForm = takeForm();
    refreshDirty();
  }

  // -- Field change tracking -------------------------------------------------------
  backendSelect.addEventListener("change", () => {
    updateBackendWidgets();
    refreshDirty();
  });
  themeSelect.addEventListener("change", () => refreshDirty());
  retrievalCheckbox.addEventListener("change", () => refreshDirty());
  providerSelect.addEventListener("change", () => {
    updateKeyStatus();
    refreshDirty();
  });
  baseUrlInput.addEventListener("input", () => refreshDirty());
  modelInput.addEventListener("input", () => refreshDirty());
  keyInput.addEventListener("input", () => refreshDirty());

  // Forget key is an immediate destructive action, not staged.
  forgetKeyBtn.addEventListener("click", () => {
    void (async () => {
      try {
        await (app()?.ForgetRemoteKey as ((t: string) => Promise<void>) | undefined)?.(providerSelect.value);
        lifecycleLog?.("settings: Forgot API key");
        if (backendState) {
          if (providerSelect.value === "openai_compat") backendState.has_openai_key = false;
          else backendState.has_anthropic_key = false;
        }
        updateKeyStatus();
        refreshDirty({ text: "API key forgotten", kind: "warn" });
      } catch (err) {
        showStatus(`Forget key failed: ${String(err)}`, "error");
      }
    })();
  });

  // -- Save / Cancel / Close -------------------------------------------------------
  saveBtn.addEventListener("click", () => {
    void (async () => {
      if (!savedForm) return;
      const previous = savedForm;
      const next = takeForm();
      const pendingKey = keyInput.value.trim();
      const remoteConfigChanged =
        next.provider !== previous.provider ||
        next.base_url !== previous.base_url ||
        next.model !== previous.model ||
        next.backend !== previous.backend;
      saveBtn.disabled = true;
      cancelBtn.disabled = true;
      showStatus("Saving…", "pending");
      try {
        const setSetting = app()?.SetSetting as ((k: string, v: string) => Promise<void>) | undefined;
        const setBackend = app()?.SetBackend as ((b: string) => Promise<void>) | undefined;
        const saveRemote = app()?.SaveRemoteConfig as ((t: string, b: string, m: string) => Promise<void>) | undefined;
        const saveKey = app()?.SaveRemoteKey as ((t: string, k: string) => Promise<void>) | undefined;
        if (setSetting && next.theme !== previous.theme) await setSetting("theme", next.theme);
        if (next.retrieval !== previous.retrieval) {
          const setRetrieval = app()?.SetRetrievalEnabled as ((enabled: boolean) => Promise<void>) | undefined;
          if (setRetrieval) await setRetrieval(next.retrieval);
          else if (setSetting) await setSetting("retrieval_enabled", next.retrieval ? "1" : "0");
        }
        if (setBackend && next.backend !== previous.backend) await setBackend(next.backend);
        if (next.backend === "remote" && remoteConfigChanged && saveRemote) {
          await saveRemote(next.provider, next.base_url, next.model);
        }
        if (next.backend === "remote" && pendingKey !== "" && saveKey) {
          await saveKey(next.provider, pendingKey);
          keyInput.value = "";
          lifecycleLog?.("settings: Saved API key");
        }
        if (next.theme !== previous.theme) {
          themeMode = next.theme;
          applyTheme(themeMode);
        }
        if (next.retrieval !== previous.retrieval) {
          lifecycleLog?.(`settings: ${next.retrieval ? "Enabled" : "Disabled"} online lookups`);
        }
        if (next.backend !== previous.backend || (next.backend === "remote" && remoteConfigChanged)) {
          lifecycleLog?.("settings: Saved provider settings");
        }
        const getBackend = app()?.GetBackend as (() => Promise<BackendInfo>) | undefined;
        if (getBackend) {
          try {
            const fresh = await getBackend();
            backendState = { ...(backendState ?? { ...fresh }), ...fresh };
          } catch {
            // key-status refresh is best effort
          }
        }
        updateKeyStatus();
        savedForm = takeForm();
        lifecycleLog?.("settings: Saved changes");
        refreshDirty({ text: "✓ Settings saved", kind: "saved" });
      } catch (err) {
        showStatus(`Save failed: ${String(err)}`, "error");
        saveBtn.disabled = false;
        cancelBtn.disabled = false;
      }
    })();
  });

  const cancelSettings = (alwaysIndicate: boolean): void => {
    const discarding = savedForm !== null && isDirty();
    if (discarding && savedForm) {
      applyForm(savedForm);
      keyInput.value = "";
    }
    overlay.style.display = "none";
    if (discarding || alwaysIndicate) showToast("Settings changes discarded");
  };

  cancelBtn.addEventListener("click", () => cancelSettings(true));

  closeBtn.addEventListener("click", () => cancelSettings(false));

  // Escape cancels Settings like the Cancel button (revert + close + toast when dirty).
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && overlay.style.display !== "none") {
      e.preventDefault();
      e.stopPropagation();
      cancelSettings(false);
    }
  });

  settingsReload = () => {
    void load();
    void refreshModelStatus();
  };
  void load();
  void refreshModelStatus();
  return overlay;
}

function openSettings(overlay: HTMLElement): void {
  overlay.style.display = "";
  settingsReload?.();
}

// -- About dialog surface -------------------------------------------------------------

function buildAboutOverlay(): HTMLElement {
  const overlay = el("div");
  overlay.id = "about-overlay";
  overlay.style.display = "none";
  const dialog = el("div");
  dialog.id = "about-dialog";

  const closeBtn = el("button", "✕") as HTMLButtonElement;
  closeBtn.id = "about-close";
  closeBtn.className = "dialog-close";
  closeBtn.title = "Close";
  closeBtn.setAttribute("aria-label", "Close about");
  dialog.appendChild(closeBtn);

  const icon = el("img") as HTMLImageElement;
  icon.className = "about-icon";
  icon.src = appIcon;
  icon.alt = "Vocabloom";
  dialog.appendChild(icon);

  const name = el("h2", "Vocabloom");
  name.className = "about-name";
  dialog.appendChild(name);

  const version = el("p", "Version 0.2.0");
  version.id = "about-version";
  version.className = "about-version";
  dialog.appendChild(version);

  const copyright = el("p", "Copyright © 2026 Vocabloom contributors");
  copyright.className = "about-copyright";
  dialog.appendChild(copyright);

  overlay.appendChild(dialog);

  const close = (): void => {
    overlay.style.display = "none";
  };
  closeBtn.addEventListener("click", close);
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) close(); // backdrop click closes, like macOS About
  });
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && overlay.style.display !== "none") {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  });

  // Resolve the version from the bound service; honest fallback stays in place.
  void ((app()?.Version as (() => Promise<string>) | undefined)?.() ?? Promise.resolve(""))
    .then((v) => {
      if (v) version.textContent = `Version ${v}`;
    })
    .catch(() => {});

  return overlay;
}

function openAbout(overlay: HTMLElement): void {
  overlay.style.display = "";
}

// -- process log ------------------------------------------------------------------------

interface ProcessLog {
  mount(host: HTMLElement): void;
  append(line: string): void;
}

// buildProcessLog creates one collapsible capped panel; routing by line prefix keeps
// each tab's operations in its own panel (parity with the Qt per-tab panels).
function buildProcessLog(idSuffix: string): ProcessLog {
  let logLines: string[] = [];
  const logPanel = el("pre");
  logPanel.id = `process-log-${idSuffix}`;
  logPanel.style.display = "none";
  // Selectable + copyable: explicit user-select so the webview never blocks it.
  logPanel.style.userSelect = "text";
  logPanel.style.webkitUserSelect = "text";
  const toggle = el("button", "Process log ▸") as HTMLButtonElement;
  toggle.className = "pane-toggle"; // full-width like Qt's layout-stretched button
  toggle.addEventListener("click", () => {
    const hidden = logPanel.style.display === "none";
    logPanel.style.display = hidden ? "" : "none";
    toggle.textContent = hidden ? "Process log ▾" : "Process log ▸";
  });
  return {
    mount(host: HTMLElement): void {
      host.appendChild(toggle);
      host.appendChild(logPanel);
    },
    append(line: string): void {
      // Human-readable timestamp prefix on every line (Python ProcessLogPanel
      // parity: "%H:%M:%S · message").
      const now = new Date();
      const pad = (n: number): string => String(n).padStart(2, "0");
      // Human-readable date+time prefix (user request: date required on every line).
      const stamp = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} `
        + `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())} · `;
      const before = logLines.length;
      logLines = appendLog(logLines, stamp + line);
      // Incremental append keeps an in-progress selection alive; only a trim
      // (rebuild) replaces the whole text node.
      if (logLines.length > before && before !== 0) {
        logPanel.appendChild(document.createTextNode((before > 0 ? "\n" : "") + logLines[logLines.length - 1]));
      } else {
        logPanel.textContent = logLines.join("\n");
      }
      // Trimmed: rebuild once the cap is hit.
      if (before >= 200) {
        logPanel.textContent = logLines.join("\n");
      }
      logPanel.scrollTop = logPanel.scrollHeight;
    },
  };
}


// -- main ---------------------------------------------------------------------------------

function main(): void {
  const root = document.getElementById("app");
  if (!root) return;
  root.textContent = "";

  const panes: Record<TabName, HTMLElement> = {
    Lookup: buildLookupPane(),
    Bookmark: buildBookmarkPane(),
    Compose: buildComposePane(),
  };
  // Scrolling pane host: only panes scroll; tab bar and footer stay pinned.
  const paneHost = el("div");
  paneHost.id = "panes-host";

  // Tab switching: tab-bar clicks and the Cmd/Ctrl+1/2/3 shortcuts share this.
  const selectTab = (tab: TabName): void => {
    showTab(panes, tab);
    // Bookmark pane refreshes on entry (Python favourites_updated parity: changes
    // made from the Lookup star or an import are visible immediately).
    if (tab === "Bookmark") bookmarkRefreshSink?.();
  };
  const bar = buildTabBar(selectTab);
  // Gear rides the tab-bar row (right-aligned): settings is a menu action in Qt;
  // this keeps the affordance discoverable without orphaning it below the logs.
  const gearSlot = el("div");
  gearSlot.style.marginLeft = "auto";
  const gearBtn = el("button", "⚙") as HTMLButtonElement;
  gearBtn.id = "open-settings";
  gearBtn.title = "Settings (⌘,)";
  gearBtn.addEventListener("click", () => openSettings(settingsOverlay));
  gearSlot.appendChild(gearBtn);
  bar.appendChild(gearSlot);
  root.appendChild(bar);
  for (const name of TABS) paneHost.appendChild(panes[name]);
  root.appendChild(paneHost);

  // Settings dialog surface: ⌘,/Ctrl+, parity with the Qt menu action.
  const settingsOverlay = buildSettingsOverlay();
  root.appendChild(settingsOverlay);
  // Native menu ⌘, arrives as a runtime event; the JS shortcut stays as fallback.
  onRuntimeEvent("open-settings", () => openSettings(settingsOverlay));

  // About dialog surface: opened from the native "About Vocabloom" menu item.
  const aboutOverlay = buildAboutOverlay();
  root.appendChild(aboutOverlay);
  onRuntimeEvent("open-about", () => openAbout(aboutOverlay));

  window.addEventListener("keydown", (e) => {
    const ke = e as KeyboardEvent;
    if ((ke.metaKey || ke.ctrlKey) && ke.key === ",") {
      ke.preventDefault();
      openSettings(settingsOverlay);
      return;
    }
    // Cmd+1/2/3 (macOS) / Ctrl+1/2/3 (Windows/Linux) switch tabs, mirroring the
    // tab-bar click order: Lookup | Bookmark | Compose.
    if (ke.metaKey || ke.ctrlKey) {
      const index = Number(ke.key);
      if (Number.isInteger(index) && index >= 1 && index <= TABS.length) {
        ke.preventDefault();
        selectTab(TABS[index - 1]);
      }
    }
  });

  // Process logs live inside their tabs (Python parity); lines route by prefix.
  lifecycleLog = routeLogLine; // view handlers append Qt-grammar lines
  onRuntimeEvent("process-log", (payload) => {
    if (typeof payload === "string") routeLogLine(payload);
  });

  showTab(panes, "Lookup");
  void loadTheme();
}

main();

export { main };
