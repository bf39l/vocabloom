package lexicon

import (
	"strings"
	"testing"
)

func TestParseCCEDICT(t *testing.T) {
	in := `# comment
好 好 [hao3] /good/well/
黑河市 黑河市 [Hei1 he2 Shi4] /Heihe (city in Heilongjiang)/
broken line no brackets
 行 行 [xing2] //` // last: empty defs → rejected
	records, report := ParseCCEDICT(strings.NewReader(in))
	if report.Parsed != 2 || report.Rejected != 2 {
		t.Fatalf("parsed=%d rejected=%d want 2/2", report.Parsed, report.Rejected)
	}
	if len(records) != 2 {
		t.Fatalf("records=%d", len(records))
	}
	if records[0].Pinyin != "hao3" || len(records[0].Definitions) != 2 || records[0].Definitions[1] != "well" {
		t.Fatalf("record0=%+v", records[0])
	}
	// bracketed pinyin inside a definition must not confuse the line regex.
	if records[1].Definitions[0] != "Heihe (city in Heilongjiang)" {
		t.Fatalf("record1=%+v", records[1])
	}
}

func TestSplitDefinitionsAndUnescapeSenses(t *testing.T) {
	if got := SplitDefinitions("a/b/c/"); len(got) != 3 || got[0] != "a" || got[2] != "c" {
		t.Fatalf("split=%v", got)
	}
	if got := UnescapeSenses(`a\nb`); got != "a\nb" {
		t.Fatalf("unescape=%q", got)
	}
}

func TestImportECDICT(t *testing.T) {
	in := "word,phonetic,definition,translation,pos,exchange,tag\n" +
		"hello,hə'ləu,\"an expression of greeting\",\"interj. 喂, 嘿\",interj,,zk\n" +
		"run,rʌn,to move quickly,\"n. 跑\\nvi. 奔跑\",v,p:ran/d:run,zk\n" +
		",x,,,x,x,x\n" + // no word → rejected
		"empty,x,,,x,x,x\n"    // no translation/definition → rejected
	records, report, err := ImportECDICT(strings.NewReader(in))
	if err != nil {
		t.Fatalf("import: %v", err)
	}
	if report.Parsed != 2 || report.Rejected != 2 {
		t.Fatalf("parsed=%d rejected=%d want 2/2", report.Parsed, report.Rejected)
	}
	if len(records) != 2 {
		t.Fatalf("records=%d", len(records))
	}
	hello := records[0]
	if hello.Word != "hello" || len(hello.MeaningZh) != 1 || hello.MeaningZh[0] != "interj. 喂, 嘿" {
		t.Fatalf("hello=%+v", hello)
	}
	if hello.Extras["tag"] != "zk" || len(hello.Extras) != 1 {
		t.Fatalf("hello extras=%v", hello.Extras)
	}
	run := records[1]
	// literal \n in the CSV becomes a real newline; two senses.
	if len(run.MeaningZh) != 2 || run.MeaningZh[1] != "vi. 奔跑" {
		t.Fatalf("run senses=%v", run.MeaningZh)
	}
	if got := ParseExchange(run.ExchangeRaw); len(got) != 2 || got[0] != [2]string{"p", "ran"} || got[1] != [2]string{"d", "run"} {
		t.Fatalf("exchange=%v", got)
	}
	// The '0' code is the lemma-of-this-word marker (e.g. "ran" → "run").
	if lemma := ExtractLemma("0:run"); lemma == nil || *lemma != "run" {
		t.Fatalf("lemma=%v", lemma)
	}
	if lemma := ExtractLemma(run.ExchangeRaw); lemma != nil {
		t.Fatalf("run has no '0' lemma code, got %v", *lemma)
	}
}

func TestImportECDICTHeaderValidation(t *testing.T) {
	_, _, err := ImportECDICT(strings.NewReader("word,phonetic\nx,y\n"))
	if err == nil {
		t.Fatal("missing required header columns must error")
	}
}
