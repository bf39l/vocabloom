package domain

// ModelRewriteDraft is what the model may produce for a compose task (§6 bounded
// DTO); no provenance fields — the application attaches origins after validation.
type ModelRewriteDraft struct {
	Rewritten string `json:"rewritten"`
	// Note is a brief note on what changed; never a second version.
	Note *string `json:"note"`
}

// RewriteResult is the final typed result of a compose/rewrite; JSON field order
// matches Python's declaration order so cache rows stay interchangeable.
type RewriteResult struct {
	OriginalText string       `json:"original_text"`
	Tone         string       `json:"tone"`
	Status       LookupStatus `json:"status"`
	Rewritten    *string      `json:"rewritten"`
	Note         *string      `json:"note"`
	// Reasoning is model deliberation when the backend exposes a separate channel;
	// display-only, not persisted to history in V1, bounded defensively.
	Reasoning    *string      `json:"reasoning"`
	Caveat       *string      `json:"caveat"`
	EvidenceKind EvidenceKind `json:"evidence_kind"`
	Cached       bool         `json:"cached"`
}
