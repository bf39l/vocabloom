// Package lexicon — source parsers for lexical ingestion (plan §7/§12).
//
// Rules encoded here mirror the Python importers verbatim:
//   - Malformed records are rejected and counted, never silently imported.
//   - Parsers are pure functions over readers so tests run on tiny fixtures.
//   - No provenance here: source_id stamping happens in the build step.
//
// Format evidence (verified against the pinned artifacts, 2026-12-25):
//   - CC-CEDICT lines are fully regular: "TRAD SIMP [pinyin] /def1/def2/".
//   - ECDICT encodes sense breaks as LITERAL backslash-n text inside quoted
//     CSV fields, not real newlines.
package lexicon

import (
	"bufio"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"io"
	"regexp"
	"strings"
)

// EXCHANGE_INFLECTION_CODES maps a form to THIS headword as lemma.
var EXCHANGE_INFLECTION_CODES = map[string]bool{
	"p": true, // past
	"d": true, // past participle
	"i": true, // present participle
	"3": true, // third person singular
	"r": true, // comparative
	"t": true, // superlative
	"s": true, // noun plural
}

const exchangeLemmaCode = "0"

// ccCedictLine matches "TRAD SIMP [pinyin] /defs/".
var ccCedictLine = regexp.MustCompile(`^(\S+) (\S+) \[([^\]]+)\] /(.+)/$`)

// CedictRecord is one parsed CC-CEDICT entry.
type CedictRecord struct {
	LineNo              int
	HeadwordTraditional string
	HeadwordSimplified  string
	Pinyin              string
	Definitions         []string
}

// EcdictRecord is one parsed ECDICT row.
type EcdictRecord struct {
	RowNo        int
	Word         string
	Phonetic     *string
	DefinitionEn *string
	MeaningZh    []string
	PartOfSpeech *string
	ExchangeRaw  string
	Extras       map[string]string
}

// ParseReport counts parsed/rejected records and keeps first rejection samples.
type ParseReport struct {
	Parsed           int
	Rejected         int
	RejectionSamples [][2]string // (line/row number, truncated raw)
}

func (r *ParseReport) reject(lineNo int, raw string) {
	r.Rejected++
	if len(r.RejectionSamples) < 20 {
		truncated := raw
		if len([]rune(truncated)) > 160 {
			truncated = string([]rune(truncated)[:160])
		}
		r.RejectionSamples = append(r.RejectionSamples, [2]string{fmt.Sprint(lineNo), truncated})
	}
}

// SplitDefinitions splits the CC-CEDICT definition blob on '/' into senses.
func SplitDefinitions(blob string) []string {
	var out []string
	for _, part := range strings.Split(blob, "/") {
		if trimmed := strings.TrimSpace(part); trimmed != "" {
			out = append(out, trimmed)
		}
	}
	return out
}

// UnescapeSenses normalises ECDICT's sense-separator encoding: literal
// backslash-n becomes a real newline (one internal representation for storage).
func UnescapeSenses(text string) string {
	return strings.ReplaceAll(text, `\n`, "\n")
}

// ParseCCEDICT parses a CC-CEDICT text stream; malformed lines are rejected+counted.
func ParseCCEDICT(r io.Reader) ([]CedictRecord, ParseReport) {
	var records []CedictRecord
	report := ParseReport{}
	scanner := bufio.NewScanner(r)
	scanner.Buffer(make([]byte, 64*1024), 4*1024*1024)
	lineNo := 0
	for scanner.Scan() {
		lineNo++
		line := scanner.Text()
		if strings.TrimSpace(line) == "" || strings.HasPrefix(line, "#") {
			continue
		}
		m := ccCedictLine.FindStringSubmatch(line)
		if m == nil {
			report.reject(lineNo, line)
			continue
		}
		definitions := SplitDefinitions(m[4])
		if len(definitions) == 0 {
			report.reject(lineNo, line)
			continue
		}
		records = append(records, CedictRecord{
			LineNo:              lineNo,
			HeadwordTraditional: m[1],
			HeadwordSimplified:  m[2],
			Pinyin:              strings.TrimSpace(m[3]),
			Definitions:         definitions,
		})
		report.Parsed++
	}
	return records, report
}

// ParseExchange parses ECDICT exchange into (code, form) pairs; unknown codes or
// empty forms are dropped rather than guessed at.
func ParseExchange(raw string) [][2]string {
	known := func(code string) bool {
		return EXCHANGE_INFLECTION_CODES[code] || code == exchangeLemmaCode || code == "1"
	}
	var pairs [][2]string
	for _, chunk := range strings.Split(raw, "/") {
		code, form, found := strings.Cut(chunk, ":")
		if !found || !known(code) || strings.TrimSpace(form) == "" {
			continue
		}
		pairs = append(pairs, [2]string{code, strings.TrimSpace(form)})
	}
	return pairs
}

// ExtractLemma returns the lemma recorded via exchange code '0', if present.
func ExtractLemma(exchangeRaw string) *string {
	for _, pair := range ParseExchange(exchangeRaw) {
		if pair[0] == exchangeLemmaCode {
			return &pair[1]
		}
	}
	return nil
}

// ecdictTypedColumns are the fields with dedicated struct storage; the rest go to extras.
var ecdictTypedColumns = map[string]bool{
	"word": true, "phonetic": true, "definition": true, "translation": true, "pos": true, "exchange": true,
}

var ecdictRequiredFields = []string{"word", "phonetic", "definition", "translation", "pos", "exchange"}

// ImportECDICT reads the ECDICT CSV; rejects rows without a word or with neither
// a translation nor an English definition. Report is returned alongside records.
func ImportECDICT(r io.Reader) ([]EcdictRecord, ParseReport, error) {
	report := ParseReport{}
	reader := csv.NewReader(r)
	reader.FieldsPerRecord = -1 // tolerate variable column counts, like Python csv
	header, err := reader.Read()
	if err != nil {
		return nil, report, fmt.Errorf("read CSV header: %w", err)
	}
	colIndex := map[string]int{}
	for i, name := range header {
		colIndex[name] = i
	}
	for _, field := range ecdictRequiredFields {
		if _, ok := colIndex[field]; !ok {
			return nil, report, fmt.Errorf("unexpected CSV header missing %q", field)
		}
	}
	col := func(row []string, name string) string {
		if idx, ok := colIndex[name]; ok && idx < len(row) {
			return row[idx]
		}
		return ""
	}

	var records []EcdictRecord
	rowNo := 1 // header is line 1; data starts at line 2
	for {
		row, rerr := reader.Read()
		if rerr == io.EOF {
			break
		}
		if rerr != nil {
			return nil, report, fmt.Errorf("read CSV row: %w", rerr)
		}
		rowNo++
		word := strings.TrimSpace(col(row, "word"))
		translation := strings.TrimSpace(col(row, "translation"))
		definitionEn := strings.TrimSpace(col(row, "definition"))
		if word == "" || (translation == "" && definitionEn == "") {
			raw := word
			if raw == "" {
				raw = "<empty word>"
			}
			report.reject(rowNo, raw)
			continue
		}

		var senses []string
		for _, part := range strings.Split(UnescapeSenses(translation), "\n") {
			if trimmed := strings.TrimSpace(part); trimmed != "" {
				senses = append(senses, trimmed)
			}
		}
		extras := map[string]string{}
		for i, name := range header {
			if ecdictTypedColumns[name] {
				continue
			}
			if i < len(row) && strings.TrimSpace(row[i]) != "" {
				extras[name] = strings.TrimSpace(row[i])
			}
		}

		var phonetic, partOfSpeech, definition *string
		if v := strings.TrimSpace(col(row, "phonetic")); v != "" {
			phonetic = &v
		}
		if v := strings.TrimSpace(col(row, "pos")); v != "" {
			partOfSpeech = &v
		}
		if definitionEn != "" {
			v := UnescapeSenses(definitionEn)
			definition = &v
		}

		records = append(records, EcdictRecord{
			RowNo:        rowNo,
			Word:         word,
			Phonetic:     phonetic,
			DefinitionEn: definition,
			MeaningZh:    senses,
			PartOfSpeech: partOfSpeech,
			ExchangeRaw:  strings.TrimSpace(col(row, "exchange")),
			Extras:       extras,
		})
		report.Parsed++
	}
	return records, report, nil
}

// marshalMetaJSON mirrors Python's json.dumps(dict, ensure_ascii=False) for the
// metadata blobs. Key order is sorted for deterministic output; content (the
// source-specific extras) is preserved exactly.
func marshalMetaJSON(m map[string]any) *string {
	if len(m) == 0 {
		return nil
	}
	b, err := json.Marshal(m)
	if err != nil {
		return nil
	}
	s := string(b)
	return &s
}
