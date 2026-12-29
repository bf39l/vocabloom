package uiapp

import (
	"context"
	"testing"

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
