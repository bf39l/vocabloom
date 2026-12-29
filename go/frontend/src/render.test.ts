import { describe, expect, it } from "vitest";
import { appendLog, copyText, formatSenses } from "./render";

describe("formatSenses", () => {
  it("joins English gloss and Chinese meanings per sense", () => {
    const lines = formatSenses([
      { definition_en: "to move quickly on foot", meaning_zh: ["跑", "奔跑"] },
      { definition_en: "", meaning_zh: [] },
    ]);
    expect(lines).toEqual(["1. to move quickly on foot — 跑；奔跑"]);
  });

  it("preserves embedded newlines in multi-line definitions", () => {
    const lines = formatSenses([
      {
        definition_en: "n. the smallest whole number\nn. a single person or thing\ns. used of a single unit",
        meaning_zh: ["n. 一(个)", "pron. 一, 任何人"],
      },
    ]);
    expect(lines).toEqual([
      "1. n. the smallest whole number\nn. a single person or thing\ns. used of a single unit — n. 一(个)；pron. 一, 任何人",
    ]);
  });

  it("keeps honest empties as no lines", () => {
    expect(formatSenses([])).toEqual([]);
    expect(formatSenses([{ definition_en: null, meaning_zh: null }])).toEqual([]);
  });
});

describe("copyText", () => {
  it("includes headword, status and provenance label", () => {
    const text = copyText("run", "found", ["1. to move"], "Verified local dictionary data");
    expect(text).toContain("run  [found]");
    expect(text).toContain("Provenance: Verified local dictionary data");
  });
});

describe("appendLog", () => {
  it("caps at 200 lines trimming oldest first", () => {
    // 200 existing + 1 new exceeds the cap → oldest trimmed first.
    const lines = appendLog(Array.from({ length: 200 }, (_, i) => `line-${i}`), "new");
    expect(lines).toHaveLength(200);
    expect(lines[0]).toBe("line-1");
    expect(lines[199]).toBe("new");
  });
});
