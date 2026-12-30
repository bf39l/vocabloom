// Package ports declares the interfaces the application services depend on.
// Adapters implement them; unit tests substitute fakes from internal/testing/fakes
// so no test ever touches SQLite, the network or a sidecar binary (plan §3/§5).
package ports

import (
	"context"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

// LLMProvider is the typed structured-output interface over an inference
// runtime. Implementations validate raw model JSON against the caller's target
// type and return an error on failure; they never hand back unvalidated payloads.
type LLMProvider interface {
	// Generate fills out with the validated response body.
	Generate(ctx context.Context, req domain.GenerationRequest, out any) error
	// GenerateWithReasoning behaves like Generate and also returns the model's
	// reasoning text (nil when the backend exposes no separate channel or
	// thinking is off for this request).
	GenerateWithReasoning(ctx context.Context, req domain.GenerationRequest, out any) (reasoning *string, err error)
	Close() error
}

// LexiconRepository gives read-only access to the bundled lexical database.
// Implementations resolve exact case-preserving matches first, then folded keys
// and registered variants; LookupLemmaFor backs English lemma/inflection mapping.
type LexiconRepository interface {
	LookupExact(ctx context.Context, term string, language domain.Language) ([]domain.LexicalEntry, error)
	LookupLemmaFor(ctx context.Context, form string, language domain.Language) (*string, error)
}

// EvidenceFetcher is a bounded fetcher for one registered dictionary source.
// It generates URLs from its fixed registry and the URL-encoded term only; it
// never fetches a model-supplied URL (plan §8).
type EvidenceFetcher interface {
	SourceID() string
	Fetch(ctx context.Context, req domain.FetchDictionaryEvidenceRequest) ([]domain.EvidenceRecord, error)
}

// HistoryStore appends COMPLETED lookups/translations (§12). Implementations
// never store cancelled, invalid, failed or incomplete responses; the storage
// toggle lives inside them.
type HistoryStore interface {
	RecordHistory(ctx context.Context, record domain.HistoryRecord) error
}

// LookupCache is the offline lookup-result cache keyed by the full §12 set.
type LookupCache interface {
	GetCachedLookup(ctx context.Context, key string) (string, bool, error)
	CacheLookup(ctx context.Context, key, resultJSON string, kind domain.CacheKind) error
}

// TranslationCache is the offline translation-result cache (§12).
type TranslationCache interface {
	GetCachedTranslation(ctx context.Context, key string) (string, bool, error)
	CacheTranslation(ctx context.Context, key, resultJSON string) error
}

// RewriteCache is the offline compose-result cache (task key "compose:<tone>:think").
type RewriteCache interface {
	GetCachedRewrite(ctx context.Context, key string) (string, bool, error)
	CacheRewrite(ctx context.Context, key, resultJSON string) error
}

// RewriteHistoryRecorder records COMPLETED rewrites for the persistent history
// list; implementations honour the §12 toggle internally.
type RewriteHistoryRecorder interface {
	RecordRewrite(ctx context.Context, params domain.RewriteRecordParams) error
}

// EvidenceCacheStore caches web evidence with TTL semantics (§8/§12): expired
// rows read as absent, negative entries use short TTLs, and only completed
// successful fetches are stored.
type EvidenceCacheStore interface {
	GetCachedEvidence(ctx context.Context, key string) (*domain.CachedEvidence, bool, error)
	PutCachedEvidence(ctx context.Context, key, sourceID, term string, language domain.Language, status string, evidenceJSON *string, ttlSeconds float64) error
}
