// Package fakes provides in-memory implementations of every port so unit tests
// stay hermetic (plan §5). Fakes mirror the Python testing/fakes discipline:
// scripted responses, recorded calls, and honest empty results — never invented
// data presented as real.
package fakes

import (
	"context"
	"encoding/json"
	"sync"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
	"github.com/bf39l/vocabloom/go/internal/ports"
)

// Compile-time proof that every fake satisfies its port.
var (
	_ ports.LLMProvider            = (*FakeLLMProvider)(nil)
	_ ports.LexiconRepository      = (*FakeLexiconRepository)(nil)
	_ ports.LookupCache            = (*InMemoryCaches)(nil)
	_ ports.TranslationCache       = (*InMemoryCaches)(nil)
	_ ports.RewriteCache           = (*InMemoryCaches)(nil)
	_ ports.HistoryStore           = (*RecordingHistoryStore)(nil)
	_ ports.RewriteHistoryRecorder = (*RecordingHistoryStore)(nil)
	_ ports.EvidenceCacheStore     = (*InMemoryEvidenceCache)(nil)
)

// FakeLLMProvider replays scripted responses in order; an empty script yields
// the honest "no result" path callers must handle.
type FakeLLMProvider struct {
	mu sync.Mutex

	Responses []any     // queued validated payloads, consumed FIFO
	Reasoning []*string // parallel reasoning channel per response (nil allowed)
	Err       error     // set to fail every call
	// ErrQueue scripts per-call failures in order (a nil entry means "this call
	// succeeds"); needed for retry-chain tests such as the compose fallback path.
	ErrQueue []error
	Calls    int // total Generate/GenerateWithReasoning invocations
	LastReq  domain.GenerationRequest
}

func (f *FakeLLMProvider) next(out any, withReasoning bool) (*string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.Calls++
	if len(f.ErrQueue) > 0 {
		e := f.ErrQueue[0]
		f.ErrQueue = f.ErrQueue[1:]
		if e != nil {
			return nil, e
		}
	}
	if f.Err != nil {
		return nil, f.Err
	}
	if len(f.Responses) == 0 {
		return nil, nil // honest empty: caller degrades, never invents
	}
	payload := f.Responses[0]
	reasoning := (*string)(nil)
	if withReasoning && len(f.Reasoning) > 0 {
		reasoning = f.Reasoning[0]
		f.Reasoning = f.Reasoning[1:]
	}
	f.Responses = f.Responses[1:]
	b, err := marshal(payload)
	if err != nil {
		return reasoning, err
	}
	return reasoning, unmarshalInto(b, out)
}

func (f *FakeLLMProvider) Generate(ctx context.Context, req domain.GenerationRequest, out any) error {
	f.mu.Lock()
	f.LastReq = req
	f.mu.Unlock()
	_, err := f.next(out, false)
	return err
}

func (f *FakeLLMProvider) GenerateWithReasoning(ctx context.Context, req domain.GenerationRequest, out any) (*string, error) {
	f.mu.Lock()
	f.LastReq = req
	f.mu.Unlock()
	return f.next(out, true)
}

func (f *FakeLLMProvider) Close() error { return nil }

// FakeLexiconRepository resolves entries from a map keyed by headword+language;
// LookupLemmaFor answers from a separate form→lemma map. Mirrors the real
// repository's contract surface without any SQLite involvement.
type FakeLexiconRepository struct {
	mu      sync.Mutex
	Entries map[string][]domain.LexicalEntry // key: string(lang)+"/"+headword
	Lemmas  map[string]string                // key: string(lang)+"/"+form
	// Calls records lookup_exact terms in order, mirroring the Python fake's
	// call log so lemma-fallback ordering stays testable.
	Calls []string
}

func lexKey(l domain.Language, s string) string { return string(l) + "/" + s }

func (f *FakeLexiconRepository) LookupExact(_ context.Context, term string, language domain.Language) ([]domain.LexicalEntry, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.Calls = append(f.Calls, term)
	return append([]domain.LexicalEntry(nil), f.Entries[lexKey(language, term)]...), nil
}

func (f *FakeLexiconRepository) LookupLemmaFor(_ context.Context, form string, language domain.Language) (*string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	lemma, ok := f.Lemmas[lexKey(language, form)]
	if !ok {
		return nil, nil
	}
	return &lemma, nil
}

// InMemoryCaches implement the three §12 caches with plain maps; kind is stored
// alongside lookup rows so grounded-vs-offline replay rules stay testable.
type InMemoryCaches struct {
	mu           sync.Mutex
	Lookups      map[string]string
	LookupKinds  map[string]domain.CacheKind
	Translations map[string]string
	Rewrites     map[string]string
}

func NewInMemoryCaches() *InMemoryCaches {
	return &InMemoryCaches{
		Lookups:      map[string]string{},
		LookupKinds:  map[string]domain.CacheKind{},
		Translations: map[string]string{},
		Rewrites:     map[string]string{},
	}
}

func (c *InMemoryCaches) GetCachedLookup(_ context.Context, key string) (string, bool, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	v, ok := c.Lookups[key]
	return v, ok, nil
}

func (c *InMemoryCaches) CacheLookup(_ context.Context, key, resultJSON string, kind domain.CacheKind) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.Lookups[key] = resultJSON
	c.LookupKinds[key] = kind
	return nil
}

func (c *InMemoryCaches) GetCachedTranslation(_ context.Context, key string) (string, bool, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	v, ok := c.Translations[key]
	return v, ok, nil
}

func (c *InMemoryCaches) CacheTranslation(_ context.Context, key, resultJSON string) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.Translations[key] = resultJSON
	return nil
}

func (c *InMemoryCaches) GetCachedRewrite(_ context.Context, key string) (string, bool, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	v, ok := c.Rewrites[key]
	return v, ok, nil
}

func (c *InMemoryCaches) CacheRewrite(_ context.Context, key, resultJSON string) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.Rewrites[key] = resultJSON
	return nil
}

// RecordingHistoryStore appends records and honours an Enabled flag mirroring
// the §12 toggle that lives inside real store implementations.
type RecordingHistoryStore struct {
	mu       sync.Mutex
	Enabled  bool
	Records  []domain.HistoryRecord
	Rewrites []domain.RewriteRecordParams
}

func (s *RecordingHistoryStore) RecordHistory(_ context.Context, record domain.HistoryRecord) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.Enabled {
		return nil // §12: disabled storage records nothing
	}
	s.Records = append(s.Records, record)
	return nil
}

func (s *RecordingHistoryStore) RecordRewrite(_ context.Context, params domain.RewriteRecordParams) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.Enabled {
		return nil
	}
	s.Rewrites = append(s.Rewrites, params)
	return nil
}

// InMemoryEvidenceCache stores rows with an expiry instant so TTL semantics are
// testable without a clock dependency beyond time.Now.
type InMemoryEvidenceCache struct {
	mu   sync.Mutex
	Rows map[string]evidenceRow
	Now  func() int64 // unix seconds; nil = time.Now
}

type evidenceRow struct {
	row      domain.CachedEvidence
	expireAt int64
}

func (c *InMemoryEvidenceCache) GetCachedEvidence(_ context.Context, key string) (*domain.CachedEvidence, bool, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	r, ok := c.Rows[key]
	if !ok || r.expireAt <= c.now() {
		return nil, false, nil // expired reads as absent (§12)
	}
	row := r.row
	return &row, true, nil
}

func (c *InMemoryEvidenceCache) PutCachedEvidence(_ context.Context, key, sourceID, term string, language domain.Language, status string, evidenceJSON *string, ttlSeconds float64) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.Rows[key] = evidenceRow{
		row:      domain.CachedEvidence{SourceID: sourceID, Term: term, Language: language, Status: status, EvidenceJSON: evidenceJSON},
		expireAt: c.now() + int64(ttlSeconds),
	}
	return nil
}

func (c *InMemoryEvidenceCache) now() int64 {
	if c.Now != nil {
		return c.Now()
	}
	return time.Now().Unix()
}

// marshal/unmarshalInto round-trip a scripted payload through JSON so fakes
// exercise the same serialisation boundary real adapters use.
func marshal(payload any) ([]byte, error) { return json.Marshal(payload) }

func unmarshalInto(b []byte, out any) error { return json.Unmarshal(b, out) }
