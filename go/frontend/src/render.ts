// Pure presentation helpers (unit-tested without a DOM); main.ts owns wiring only.

export interface Sense {
  part_of_speech?: string | null;
  definition_en?: string | null;
  meaning_zh?: string[] | null;
}

export interface LookupExample {
  english?: string | null;
  chinese?: string | null;
  generated?: boolean;
}

export interface LookupResultView {
  query: string;
  headword: string;
  source_language?: string;
  status: string;
  senses: Sense[];
  ipa?: string | null;
  pinyin?: string | null;
  examples?: LookupExample[] | null;
  caveat?: string | null;
  suggestions?: string[] | null;
  cached: boolean;
}

/** Sectioned card layout (user-confirmed): Definitions + 中文 sections, one item
 *  per indented line. Multiple non-empty senses are numbered per block. */
export function formatSenses(senses: Sense[]): string[] {
  const blocks: Array<{ defs: string[]; zh: string[] }> = [];
  for (const sense of senses) {
    const defs = (sense.definition_en ?? "")
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line !== "");
    const pos = (sense.part_of_speech ?? "").trim();
    if (pos !== "") {
      if (defs.length > 0) {
        if (!defs[0].startsWith(pos)) defs[0] = `${pos} ${defs[0]}`;
      } else {
        defs.push(pos);
      }
    }
    const zh = (sense.meaning_zh ?? []).map((s) => s.trim()).filter((s) => s !== "");
    if (defs.length === 0 && zh.length === 0) continue;
    blocks.push({ defs, zh });
  }
  const numbered = blocks.length > 1;
  return blocks.map(({ defs, zh }, i) => {
    const sections: string[] = [];
    if (defs.length > 0) sections.push(["Definitions", ...defs.map((d) => `  ${d}`)].join("\n"));
    if (zh.length > 0) sections.push(["中文", ...zh.map((z) => `  ${z}`)].join("\n"));
    const body = sections.join("\n\n");
    return numbered ? `Sense ${i + 1}\n${body}` : body;
  });
}

/** AI usage-example section (Python _on_examples parity): explicit unverified
 *  provenance label and one "• english — chinese" line per sentence. */
export function formatExamples(examples: LookupExample[]): string | null {
  const items = examples
    .map((e) => ({
      en: (e.english ?? "").trim(),
      zh: (e.chinese ?? "").trim(),
      generated: e.generated === true,
    }))
    .filter((e) => e.en !== "" || e.zh !== "");
  if (items.length === 0) return null;
  const header = items.some((i) => i.generated)
    ? "Examples (AI-generated — unverified)"
    : "Examples";
  const lines = [header];
  for (const item of items) {
    lines.push(`  • ${[item.en, item.zh].filter((p) => p !== "").join(" — ")}`);
  }
  return lines.join("\n");
}

/** Copy payload for a result: headword, senses and provenance label together. */
export function copyText(headword: string, status: string, senseLines: string[], label: string): string {
  const parts = [`${headword}  [${status}]`, `Provenance: ${label}`, ...senseLines];
  return parts.join("\n");
}

/** Process-log line cap mirrors the Python panel (200 lines, oldest trimmed). */
export function appendLog(lines: string[], line: string, cap = 200): string[] {
  const next = [...lines, line];
  return next.length > cap ? next.slice(next.length - cap) : next;
}