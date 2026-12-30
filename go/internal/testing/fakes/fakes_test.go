package fakes

import (
	"context"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

type sensePayload struct {
	Senses []string `json:"senses"`
}

func TestFakeLLMProviderReplaysScriptedResponses(t *testing.T) {
	f := &FakeLLMProvider{Responses: []any{sensePayload{Senses: []string{"a greeting"}}}}
	var got sensePayload
	if err := f.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &got); err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if len(got.Senses) != 1 || got.Senses[0] != "a greeting" {
		t.Errorf("payload not replayed through JSON boundary: %+v", got)
	}
	if f.Calls != 1 || f.LastReq.UserPrompt != "u" {
		t.Errorf("call bookkeeping wrong: calls=%d lastReq=%+v", f.Calls, f.LastReq)
	}
	// Second call with an empty script is the honest-empty path.
	var empty sensePayload
	if err := f.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &empty); err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if len(empty.Senses) != 0 {
		t.Errorf("empty script must not invent senses: %+v", empty)
	}
}

func TestFakeLLMProviderReasoningChannelConsumedInOrder(t *testing.T) {
	first := "thinking about it"
	f := &FakeLLMProvider{Responses: []any{sensePayload{}, sensePayload{}}, Reasoning: []*string{&first, nil}}
	var out sensePayload
	r1, err := f.GenerateWithReasoning(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out)
	if err != nil || r1 == nil || *r1 != first {
		t.Fatalf("first reasoning wrong: %v %v", r1, err)
	}
	r2, err := f.GenerateWithReasoning(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out)
	if err != nil || r2 != nil {
		t.Fatalf("second reasoning should be nil: %v %v", r2, err)
	}
}

func TestFakeLexiconRepositoryResolution(t *testing.T) {
	f := &FakeLexiconRepository{
		Entries: map[string][]domain.LexicalEntry{
			"en/hello": {{EntryID: "e1", Headword: "hello", Language: domain.EN, SourceID: "demo-fixture"}},
		},
		Lemmas: map[string]string{"en/running": "run"},
	}
	got, err := f.LookupExact(context.Background(), "hello", domain.EN)
	if err != nil || len(got) != 1 || got[0].EntryID != "e1" {
		t.Fatalf("exact lookup wrong: %v %+v", err, got)
	}
	miss, err := f.LookupExact(context.Background(), "nope", domain.EN)
	if err != nil || len(miss) != 0 {
		t.Fatalf("missing term must be empty, not invented: %v %+v", err, miss)
	}
	lemma, err := f.LookupLemmaFor(context.Background(), "running", domain.EN)
	if err != nil || lemma == nil || *lemma != "run" {
		t.Fatalf("lemma lookup wrong: %v %v", err, lemma)
	}
	none, err := f.LookupLemmaFor(context.Background(), "hello", domain.EN)
	if err != nil || none != nil {
		t.Fatalf("unmapped form must be nil: %v %v", err, none)
	}
}

func TestInMemoryCachesRoundTripAndKind(t *testing.T) {
	c := NewInMemoryCaches()
	ctx := context.Background()
	if _, ok, _ := c.GetCachedLookup(ctx, "k"); ok {
		t.Fatal("fresh cache must miss")
	}
	if err := c.CacheLookup(ctx, "k", `{"a":1}`, domain.CacheGrounded); err != nil {
		t.Fatalf("cache put: %v", err)
	}
	v, ok, _ := c.GetCachedLookup(ctx, "k")
	if !ok || v != `{"a":1}` || c.LookupKinds["k"] != domain.CacheGrounded {
		t.Errorf("round-trip or kind lost: %q %+v", v, c.LookupKinds)
	}
}

func TestRecordingHistoryStoreHonoursToggle(t *testing.T) {
	s := &RecordingHistoryStore{Enabled: false}
	rec := domain.HistoryRecord{Query: "q", Title: "t", Kind: "lookup", Status: domain.StatusFound, ResultJSON: "{}"}
	if err := s.RecordHistory(context.Background(), rec); err != nil {
		t.Fatalf("record: %v", err)
	}
	if len(s.Records) != 0 {
		t.Fatal("disabled storage must record nothing (§12)")
	}
	s.Enabled = true
	if err := s.RecordHistory(context.Background(), rec); err != nil {
		t.Fatalf("record: %v", err)
	}
	if len(s.Records) != 1 {
		t.Fatal("enabled storage must record")
	}
}

func TestInMemoryEvidenceCacheTTLExpiry(t *testing.T) {
	now := int64(1000)
	c := &InMemoryEvidenceCache{Rows: map[string]evidenceRow{}, Now: func() int64 { return now }}
	ctx := context.Background()
	js := `{"x":1}`
	if err := c.PutCachedEvidence(ctx, "k", "wiktionary-en", "world", domain.EN, "found", &js, 60); err != nil {
		t.Fatalf("put: %v", err)
	}
	row, ok, _ := c.GetCachedEvidence(ctx, "k")
	if !ok || row == nil || row.Status != "found" {
		t.Fatal("fresh row must read back")
	}
	now = 1061 // past the 60s TTL
	if _, ok, _ := c.GetCachedEvidence(ctx, "k"); ok {
		t.Fatal("expired row must read as absent (§12)")
	}
}
