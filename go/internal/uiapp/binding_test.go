package uiapp

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/domain"
	"github.com/bf39l/vocabloom/go/internal/testing/fakes"
)

func TestProvenanceLabelPrecedenceAndCachedSuffix(t *testing.T) {
	cases := []struct {
		name   string
		result domain.LookupResult
		want   string
	}{
		{"not found wins over everything", domain.LookupResult{Status: domain.StatusNotFound, Origins: []domain.Origin{{Kind: domain.KindLexicon}}}, "No result"},
		{"lexicon only", domain.LookupResult{Status: domain.StatusFound, Origins: []domain.Origin{{Kind: domain.KindLexicon}}}, "Verified local dictionary data"},
		{"web beats ai", domain.LookupResult{Status: domain.StatusFound, Origins: []domain.Origin{{Kind: domain.KindAIGenerated}, {Kind: domain.KindWeb}}}, "Web-sourced — AI explanation"},
		{"ai only", domain.LookupResult{Status: domain.StatusFound, Origins: []domain.Origin{{Kind: domain.KindAIGenerated}}}, "AI-generated — unverified"},
		{"cached suffix", domain.LookupResult{Status: domain.StatusFound, Cached: true, Origins: []domain.Origin{{Kind: domain.KindLexicon}}}, "Verified local dictionary data (cached)"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := ProvenanceLabel(&tc.result); got != tc.want {
				t.Errorf("ProvenanceLabel() = %q, want %q", got, tc.want)
			}
		})
	}
}

func TestTranslationProvenanceLabel(t *testing.T) {
	cases := []struct {
		result domain.TranslationResult
		want   string
	}{
		{domain.TranslationResult{EvidenceKind: domain.KindAIGenerated}, "AI-generated — unverified"},
		{domain.TranslationResult{EvidenceKind: domain.KindAIGenerated, Cached: true}, "AI-generated — unverified (cached)"},
		{domain.TranslationResult{EvidenceKind: domain.KindWeb}, "Web-sourced — AI explanation"},
		{domain.TranslationResult{Status: domain.StatusNotFound}, "No result"},
	}
	for _, tc := range cases {
		if got := TranslationProvenanceLabel(&tc.result); got != tc.want {
			t.Errorf("TranslationProvenanceLabel() = %q, want %q", got, tc.want)
		}
	}
}

func TestAppLookupAndTranslateThroughFakes(t *testing.T) {
	lex := &fakes.FakeLexiconRepository{
		Entries: map[string][]domain.LexicalEntry{
			"en/run": {{EntryID: "demo-en-3", Headword: "run", Language: domain.EN, SourceID: "demo-fixture"}},
		},
	}
	caches := fakes.NewInMemoryCaches()
	ctx := &app.CacheContext{ModelFingerprint: "test", PromptVersion: "v4", SchemaVersion: 1, DatasetVersion: "dev"}
	a := &App{
		LookupCoord: app.NewLookupCoordinator(lex, nil, nil, &fakes.RecordingHistoryStore{Enabled: true}, caches, ctx, nil, nil, nil),
	}
	view, err := a.Lookup(context.Background(), "run")
	if err != nil {
		t.Fatalf("lookup: %v", err)
	}
	if view.ProvenanceLabel != "Verified local dictionary data" {
		t.Errorf("label wrong: %q", view.ProvenanceLabel)
	}

	a.TranslateCo = app.NewTranslationCoordinator(nil, nil, caches, &fakes.RecordingHistoryStore{Enabled: true}, ctx)
	_, err = a.Translate(context.Background(), "   ", domain.EN, domain.ZH_HANS)
	if err == nil {
		t.Error("empty input must error honestly")
	}
}

func TestProcessLogEmitsLifecycleLines(t *testing.T) {
	lex := &fakes.FakeLexiconRepository{
		Entries: map[string][]domain.LexicalEntry{
			"en/run": {{EntryID: "demo-en-3", Headword: "run", Language: domain.EN, SourceID: "demo-fixture"}},
		},
	}
	ctx := &app.CacheContext{ModelFingerprint: "test", PromptVersion: "v4", SchemaVersion: 1, DatasetVersion: "dev"}
	a := &App{LookupCoord: app.NewLookupCoordinator(lex, nil, nil, &fakes.RecordingHistoryStore{Enabled: true}, fakes.NewInMemoryCaches(), ctx, nil, nil, nil)}

	var lines []string
	a.SetEmitter(func(line string) { lines = append(lines, line) })
	view, err := a.Lookup(context.Background(), "run")
	if err != nil {
		t.Fatalf("lookup: %v", err)
	}
	wantFinish := "dictionary: " + string(view.Result.Status)
	if len(lines) != 2 || !strings.Contains(lines[0], "looking up run") || lines[1] != wantFinish {
		t.Errorf("process log lines wrong: %v (want finish %q)", lines, wantFinish)
	}
}

func TestCancelWithNothingActiveIsSafe(t *testing.T) {
	a := &App{}
	a.CancelLookup() // must not panic or block
	a.CancelTranslate()
}

func TestCancelledLookupSurfacesContextError(t *testing.T) {
	// A lexicon that blocks until its context is cancelled proves the binding's
	// cancel path reaches the coordinator call.
	blocking := &blockingLexicon{release: make(chan struct{})}
	ctx := &app.CacheContext{ModelFingerprint: "test", PromptVersion: "v4", SchemaVersion: 1, DatasetVersion: "dev"}
	a := &App{LookupCoord: app.NewLookupCoordinator(blocking, nil, nil, nil, fakes.NewInMemoryCaches(), ctx, nil, nil, nil)}

	done := make(chan error, 1)
	go func() {
		_, err := a.Lookup(context.Background(), "run")
		done <- err
	}()
	time.Sleep(20 * time.Millisecond)
	a.CancelLookup()
	if err := <-done; err == nil {
		t.Error("cancelled lookup must surface an error, never a fabricated result")
	}
	close(blocking.release)
}

type blockingLexicon struct{ release chan struct{} }

func (b *blockingLexicon) LookupExact(ctx context.Context, _ string, _ domain.Language) ([]domain.LexicalEntry, error) {
	select {
	case <-ctx.Done():
		return nil, ctx.Err()
	case <-b.release:
		return nil, nil
	}
}

func (b *blockingLexicon) LookupLemmaFor(context.Context, string, domain.Language) (*string, error) {
	return nil, nil
}

// streamingProvider emits reasoning deltas through the request hook, mirroring the
// sidecar's SSE path so the binding's event wiring is exercised end to end.
type streamingProvider struct{ deltas []string }

func (p *streamingProvider) Generate(_ context.Context, _ domain.GenerationRequest, out any) error {
	return nil
}

func (p *streamingProvider) GenerateWithReasoning(_ context.Context, req domain.GenerationRequest, out any) (*string, error) {
	if req.OnReasoningDelta != nil {
		for _, d := range p.deltas {
			req.OnReasoningDelta(d)
		}
	}
	draft, ok := out.(*domain.ModelRewriteDraft)
	if !ok {
		return nil, errors.New("unexpected draft type")
	}
	draft.Rewritten = "rewritten text"
	joined := strings.Join(p.deltas, "")
	return &joined, nil
}

func (p *streamingProvider) Close() error { return nil }

func TestComposeStreamsReasoningEventsAndLabels(t *testing.T) {
	prov := &streamingProvider{deltas: []string{"think-1", "-2"}}
	caches := fakes.NewInMemoryCaches()
	ctx := &app.CacheContext{ModelFingerprint: "test", PromptVersion: "v4", SchemaVersion: 1, DatasetVersion: "dev"}
	a := &App{ComposeCoord: app.NewComposeCoordinator(prov, composePrompts{}, caches, &fakes.RecordingHistoryStore{Enabled: true}, ctx)}

	var events []string
	a.SetEventEmitter(func(name string, payload any) {
		if name == "compose-reasoning" {
			events = append(events, payload.(string))
		}
	})
	view, err := a.Compose(context.Background(), "hello world", "friendly")
	if err != nil {
		t.Fatalf("compose: %v", err)
	}
	if len(events) != 2 || events[0] != "think-1" || events[1] != "-2" {
		t.Errorf("reasoning events wrong: %v", events)
	}
	if view.ProvenanceLabel != "AI-generated — unverified" {
		t.Errorf("label wrong: %q", view.ProvenanceLabel)
	}
	if view.Result.Rewritten == nil || *view.Result.Rewritten != "rewritten text" {
		t.Errorf("result lost: %+v", view.Result)
	}
}

type composePrompts struct{}

func (composePrompts) RenderRewrite(text, tone string, _ *bool, onDelta func(string)) (domain.GenerationRequest, error) {
	return domain.GenerationRequest{SystemPrompt: "s", UserPrompt: text + "|" + tone, MaxOutputTokens: 10, OnReasoningDelta: onDelta}, nil
}
