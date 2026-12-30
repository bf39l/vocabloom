import { describe, expect, it } from "vitest";
import { appendLog, copyText, formatExamples, formatSenses } from "./render";

describe("formatSenses", () => {
  it("renders the real ECDICT entry for hello as a sectioned card", () => {
    const blocks = formatSenses([
      { definition_en: "n. an expression of greeting", meaning_zh: ["interj. 喂, 嘿"] },
    ]);
    expect(blocks).toEqual([
      ["Definitions", "  n. an expression of greeting", "", "中文", "  interj. 喂, 嘿"].join("\n"),
    ]);
  });

  it("renders the real ECDICT entry for one as a sectioned card", () => {
    const blocks = formatSenses([
      {
        definition_en:
          "n. the smallest whole number or a numeral representing this number\n" +
          "n. a single person or thing\n" +
          "s. used of a single unit or thing; not two or more\n" +
          "s. having the indivisible character of a unit",
        meaning_zh: ["n. 一(个)", "pron. 一, 任何人", "num. 一, 一个", "a. 一致的, 完整的"],
      },
    ]);
    expect(blocks).toEqual([
      [
        "Definitions",
        "  n. the smallest whole number or a numeral representing this number",
        "  n. a single person or thing",
        "  s. used of a single unit or thing; not two or more",
        "  s. having the indivisible character of a unit",
        "",
        "中文",
        "  n. 一(个)",
        "  pron. 一, 任何人",
        "  num. 一, 一个",
        "  a. 一致的, 完整的",
      ].join("\n"),
    ]);
  });

  it("numbers blocks only when multiple senses are present", () => {
    const blocks = formatSenses([
      { part_of_speech: "n.", definition_en: "to move quickly on foot", meaning_zh: ["跑"] },
      { definition_en: "a run in a stocking", meaning_zh: ["抽丝"] },
    ]);
    expect(blocks).toEqual([
      "Sense 1\nDefinitions\n  n. to move quickly on foot\n\n中文\n  跑",
      "Sense 2\nDefinitions\n  a run in a stocking\n\n中文\n  抽丝",
    ]);
  });

  it("handles Chinese-only and English-only senses honestly", () => {
    expect(formatSenses([{ meaning_zh: ["一", "唯一"] }])).toEqual(["中文\n  一\n  唯一"]);
    expect(formatSenses([{ definition_en: "an expression of greeting" }])).toEqual([
      "Definitions\n  an expression of greeting",
    ]);
  });

  it("keeps honest empties as no lines", () => {
    expect(formatSenses([])).toEqual([]);
    expect(formatSenses([{ definition_en: null, meaning_zh: null }])).toEqual([]);
  });
});

describe("formatExamples", () => {
  it("renders an AI-generated example sentence with explicit provenance", () => {
    expect(
      formatExamples([
        { english: "She greeted me with a cheerful hello.", chinese: "她用愉快的问候和我打招呼。", generated: true },
      ]),
    ).toBe("Examples (AI-generated — unverified)\n  • She greeted me with a cheerful hello. — 她用愉快的问候和我打招呼。");
  });

  it("labels non-generated examples plainly and skips honest empties", () => {
    expect(formatExamples([{ english: "One of the books", chinese: "其中一本书" }])).toBe(
      "Examples\n  • One of the books — 其中一本书",
    );
    expect(formatExamples([])).toBeNull();
    expect(formatExamples([{ english: "", chinese: "" }])).toBeNull();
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
