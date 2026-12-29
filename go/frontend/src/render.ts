// Pure presentation helpers (unit-tested without a DOM); main.ts owns wiring only.

export interface Sense {
  definition_en?: string | null;
  meaning_zh?: string[] | null;
}

export interface LookupResultView {
  query: string;
  headword: string;
  source_language?: string;
  status: string;
  senses: Sense[];
  ipa?: string | null;
  pinyin?: string | null;
  examples?: { text: string }[];
  caveat?: string | null;
  cached: boolean;
}

/** One line per sense: English gloss + Chinese meanings, honest empties kept. */
export function formatSenses(senses: Sense[]): string[] {
  const lines: string[] = [];
  senses.forEach((sense, i) => {
    const en = sense.definition_en ?? "";
    const zh = (sense.meaning_zh ?? []).join("；");
    const line = [en, zh].filter((part) => part !== "").join(" — ");
    if (line !== "") lines.push(`${i + 1}. ${line}`);
  });
  return lines;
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