package providers

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

type draftOut struct {
	Senses []string `json:"senses"`
}

func TestGenerateSendsAuthHeaderAndParsesContent(t *testing.T) {
	var gotAuth, gotModel string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotAuth = r.Header.Get("Authorization")
		var payload map[string]any
		json.NewDecoder(r.Body).Decode(&payload) //nolint:errcheck // test server
		gotModel, _ = payload["model"].(string)
		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{"choices":[{"message":{"content":"{\"senses\":[\"a\"]}"}}]}`)) //nolint:errcheck // test server
	}))
	defer srv.Close()

	p := NewOpenAICompatible(srv.URL, "sk-secret", "test-model", 0.1, 5*time.Second, srv.Client())
	var out draftOut
	if err := p.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out); err != nil {
		t.Fatalf("generate: %v", err)
	}
	if gotAuth != "Bearer sk-secret" {
		t.Errorf("auth header wrong: %q", gotAuth)
	}
	if gotModel != "test-model" {
		t.Errorf("model not forwarded: %q", gotModel)
	}
	if len(out.Senses) != 1 || out.Senses[0] != "a" {
		t.Errorf("content not parsed: %+v", out)
	}
}

func TestGenerateMapsAuthFailure(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusUnauthorized)
	}))
	defer srv.Close()
	p := NewOpenAICompatible(srv.URL, "bad", "m", 0.1, 5*time.Second, srv.Client())
	var out draftOut
	err := p.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out)
	if !errors.Is(err, domain.ErrProvider) {
		t.Fatalf("401 must map to ProviderError: %v", err)
	}
}

func TestGenerateEmptyContentIsInvalidModelOutput(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"choices":[{"message":{"content":""}}]}`)) //nolint:errcheck // test server
	}))
	defer srv.Close()
	p := NewOpenAICompatible(srv.URL, "k", "m", 0.1, 5*time.Second, srv.Client())
	var out draftOut
	err := p.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out)
	if !errors.Is(err, domain.ErrInvalidModelOutput) {
		t.Fatalf("empty content must map to InvalidModelOutput: %v", err)
	}
}

func TestGenerateReasoningDegradesToNil(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"choices":[{"message":{"content":"{\"senses\":[]}"}}]}`)) //nolint:errcheck // test server
	}))
	defer srv.Close()
	p := NewOpenAICompatible(srv.URL, "k", "m", 0.1, 5*time.Second, srv.Client())
	var out draftOut
	reasoning, err := p.GenerateWithReasoning(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out)
	if err != nil {
		t.Fatalf("generate_with_reasoning: %v", err)
	}
	if reasoning != nil {
		t.Errorf("remote reasoning must degrade to nil, never guessed: %v", reasoning)
	}
}
