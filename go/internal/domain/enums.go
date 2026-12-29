package domain

// LookupStatus is the outcome of a lookup, derived from evidence — never
// self-reported by the model (plan §7). Values match Python byte-for-byte.
type LookupStatus string

const (
	StatusFound    LookupStatus = "found"
	StatusPartial  LookupStatus = "partial"
	StatusNotFound LookupStatus = "not_found"
)

// EvidenceKind is the provenance class attached to every sense or example shown
// to the user; assigned by the application, never supplied by a model (plan §6).
type EvidenceKind string

const (
	KindLexicon     EvidenceKind = "lexicon"
	KindWeb         EvidenceKind = "web"
	KindAIGenerated EvidenceKind = "ai_generated"
)

// CacheKind distinguishes offline, grounded and AI-only cached results (§12);
// a fetched result must never replay as local lexicon data.
type CacheKind string

const (
	CacheOffline  CacheKind = "offline"
	CacheGrounded CacheKind = "grounded"
	CacheAIOOnly  CacheKind = "ai_only"
	CacheExamples CacheKind = "examples"
)
