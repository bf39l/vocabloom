package domain

import (
	"errors"
	"fmt"
)

// GenerationRequest is a bounded generation request built by the application
// prompt engine. Bounds mirror the Python pydantic constraints exactly;
// Validate enforces them at construction so adapters never see invalid input.
type GenerationRequest struct {
	SystemPrompt    string
	UserPrompt      string
	MaxOutputTokens int
	// EnableThinking is a per-request override for hybrid local models (plan §11
	// amendment 2026-12-27): nil = provider/server default; compose sets true.
	EnableThinking *bool
	// OnReasoningDelta receives each reasoning delta as it arrives over SSE so
	// the UI can show a live thinking section (amendment 2026-12-27d). Not part
	// of any serialized payload.
	OnReasoningDelta func(string)
}

const (
	promptMinLen = 1
	promptMaxLen = 8192
	tokensMin    = 1
	tokensMax    = 4096
)

func (r GenerationRequest) Validate() error {
	var errs []error
	if len(r.SystemPrompt) < promptMinLen || len(r.SystemPrompt) > promptMaxLen {
		errs = append(errs, fmt.Errorf("system_prompt length %d outside [%d,%d]", len(r.SystemPrompt), promptMinLen, promptMaxLen))
	}
	if len(r.UserPrompt) < promptMinLen || len(r.UserPrompt) > promptMaxLen {
		errs = append(errs, fmt.Errorf("user_prompt length %d outside [%d,%d]", len(r.UserPrompt), promptMinLen, promptMaxLen))
	}
	if r.MaxOutputTokens <= tokensMin-1 || r.MaxOutputTokens > tokensMax {
		errs = append(errs, fmt.Errorf("max_output_tokens %d outside (%d,%d]", r.MaxOutputTokens, tokensMin-1, tokensMax))
	}
	return errors.Join(errs...)
}

// LexicalEntry is one sense-bearing record from the bundled lexical database.
// SourceID identifies the licensed dataset and is assigned at import time, never
// by a model; absent IPA/pinyin stays nil rather than guessed (plan §7).
type LexicalEntry struct {
	EntryID      string   `json:"entry_id"`
	Headword     string   `json:"headword"`
	Language     Language `json:"language"`
	SourceID     string   `json:"source_id"`
	PartOfSpeech *string  `json:"part_of_speech"`
	DefinitionEn *string  `json:"definition_en"`
	MeaningZh    []string `json:"meaning_zh"`
	IPA          *string  `json:"ipa"`
	Pinyin       *string  `json:"pinyin"`
}

// Origin is the provenance of a sense or example, assigned by the application
// after resolving trusted evidence IDs (plan §6).
type Origin struct {
	Kind      EvidenceKind `json:"kind"`
	SourceID  string       `json:"source_id"`
	EntryID   *string      `json:"entry_id"`
	URL       *string      `json:"url"`
	LicenseID *string      `json:"license_id"`
}

// FetchDictionaryEvidenceRequest is a bounded evidence request; only the term
// itself leaves the machine.
type FetchDictionaryEvidenceRequest struct {
	Term     string
	Language Language
}

func (r FetchDictionaryEvidenceRequest) Validate() error {
	if len(r.Term) < 1 || len(r.Term) > 128 {
		return fmt.Errorf("term length %d outside [1,128]", len(r.Term))
	}
	return nil
}

// EvidenceRecord is normalised, untrusted-but-attributed evidence from a
// registered source. SourceURL and LicenseID come from the fetcher's fixed
// registry entry — never from model output or scraped markup.
type EvidenceRecord struct {
	EvidenceID        string
	SourceID          string
	EntryTitle        string
	SourceURL         string
	RetrievedAtUTC    string
	LicenseID         string
	DefinitionExcerpt string
}

// HistoryRecord is one COMPLETED lookup/translation entry destined for history
// storage; §12 forbids storing cancelled, invalid, failed or incomplete responses.
type HistoryRecord struct {
	Query          string
	Title          string
	SourceLanguage Language
	TargetLanguage Language
	Kind           string // "lookup" | "translation"
	Status         LookupStatus
	ResultJSON     string
}

func (r HistoryRecord) Validate() error {
	var errs []error
	if len(r.Query) < 1 || len(r.Query) > 4096 {
		errs = append(errs, fmt.Errorf("query length %d outside [1,4096]", len(r.Query)))
	}
	if len(r.Title) < 1 || len(r.Title) > 256 {
		errs = append(errs, fmt.Errorf("title length %d outside [1,256]", len(r.Title)))
	}
	if r.Kind != "lookup" && r.Kind != "translation" {
		errs = append(errs, fmt.Errorf("kind %q not in {lookup, translation}", r.Kind))
	}
	return errors.Join(errs...)
}

// CachedEvidence is one web-evidence cache row with TTL semantics (§8/§12);
// expired rows read as absent and negative entries use short TTLs.
type CachedEvidence struct {
	SourceID     string
	Term         string
	Language     Language
	Status       string // "found" | "missing"
	EvidenceJSON *string
}

// RewriteRecordParams carries the fields of one completed compose recording;
// implementations honour the §12 history toggle internally.
type RewriteRecordParams struct {
	OriginalText string
	Tone         string
	Rewritten    string
	Note         *string
	Cached       bool
}
