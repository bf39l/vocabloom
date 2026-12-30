package domain

// TranslationDraft is what the model may produce for a translation task (§6
// bounded DTO). Field order and JSON tags mirror the Python pydantic model so
// serialized results stay byte-interchangeable across implementations.
type TranslationDraft struct {
	Translation string `json:"translation"`
	// Note is a brief usage/literal note; never a second translation.
	Note *string `json:"note"`
	// SourceCorrected is the source text the model actually translated when it
	// fixed an obvious typo (user decision 2026-12-27); nil when nothing was
	// corrected. The app surfaces this as a disclosure note — never silently.
	SourceCorrected *string `json:"source_corrected"`
}

// TranslationResult is the final typed result of a translation; the only object
// the UI renders. JSON field order matches Python's declaration order so cache
// rows written by either implementation parse identically.
type TranslationResult struct {
	SourceText     string       `json:"source_text"`
	SourceLanguage Language     `json:"source_language"`
	TargetLanguage Language     `json:"target_language"`
	Status         LookupStatus `json:"status"`
	Translation    *string      `json:"translation"`
	Note           *string      `json:"note"`
	Caveat         *string      `json:"caveat"`
	EvidenceKind   EvidenceKind `json:"evidence_kind"`
	Cached         bool         `json:"cached"`
}
