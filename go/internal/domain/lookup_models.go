package domain

// Sense is one meaning of a headword with its provenance. JSON field order and
// tags mirror the Python pydantic model so cache rows stay interchangeable.
type Sense struct {
	PartOfSpeech *string  `json:"part_of_speech"`
	DefinitionEn *string  `json:"definition_en"`
	MeaningZh    []string `json:"meaning_zh"`
	UsageNote    *string  `json:"usage_note"`
	EvidenceIDs  []string `json:"evidence_ids"`
}

// Example is a bilingual example sentence; Generated marks AI-authored examples.
type Example struct {
	English   string `json:"english"`
	Chinese   string `json:"chinese"`
	Generated bool   `json:"generated"`
}

// LookupResult is the final typed result of a lookup; the only object the UI
// renders. Field order matches Python's declaration order for byte parity.
type LookupResult struct {
	Query          string       `json:"query"`
	Headword       string       `json:"headword"`
	SourceLanguage Language     `json:"source_language"`
	TargetLanguage Language     `json:"target_language"`
	Status         LookupStatus `json:"status"`
	Senses         []Sense      `json:"senses"`
	IPA            *string      `json:"ipa"`
	Pinyin         *string      `json:"pinyin"`
	Examples       []Example    `json:"examples"`
	Origins        []Origin     `json:"origins"`
	Caveat         *string      `json:"caveat"`
	// AI-suggested alternative spellings for an unknown/misspelled term.
	Suggestions []string `json:"suggestions,omitempty"`
	Cached      bool     `json:"cached"`
}

// ModelSenseDraft is the subset of a sense the model may produce; no provenance
// fields — the application attaches origins after validation (plan §6).
type ModelSenseDraft struct {
	PartOfSpeech *string  `json:"part_of_speech"`
	DefinitionEn *string  `json:"definition_en"`
	MeaningZh    []string `json:"meaning_zh"`
	UsageNote    *string  `json:"usage_note"`
}

// ModelExampleDraft is an original illustrative example proposed by the model.
type ModelExampleDraft struct {
	English string `json:"english"`
	Chinese string `json:"chinese"`
}

// ModelLookupDraft is the validated structured output expected from a word-lookup
// generation; empty Senses is the model's honest "I don't know".
type ModelLookupDraft struct {
	Headword    *string             `json:"headword"`
	Senses      []ModelSenseDraft   `json:"senses"`
	Examples    []ModelExampleDraft `json:"examples"`
	Suggestions []string            `json:"suggestions"`
}

// ModelExamplesDraft is the validated output of the background examples task.
type ModelExamplesDraft struct {
	Examples []ModelExampleDraft `json:"examples"`
}
