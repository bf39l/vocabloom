package providers

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

func TestAnthropicGenerateParsesToolUseInput(t *testing.T) {
	var gotKey, gotVersion string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotKey = r.Header.Get("x-api-key")
		gotVersion = r.Header.Get("anthropic-version")
		w.Write([]byte(`{"content":[{"type":"tool_use","name":"emit_structured_output","input":{"senses":["a"]}}],"stop_reason":"tool_use"}`)) //nolint:errcheck // test server
	}))
	defer srv.Close()

	p := NewAnthropic("sk-ant", "claude-test", srv.URL, 0.1, 5*time.Second, srv.Client())
	var out draftOut
	if err := p.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out); err != nil {
		t.Fatalf("generate: %v", err)
	}
	if gotKey != "sk-ant" || gotVersion != AnthropicVersion {
		t.Errorf("headers wrong: key=%q version=%q", gotKey, gotVersion)
	}
	if len(out.Senses) != 1 || out.Senses[0] != "a" {
		t.Errorf("tool input not parsed: %+v", out)
	}
}

func TestAnthropicMissingToolCallIsInvalidModelOutput(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"content":[{"type":"text","text":"sorry"}],"stop_reason":"end_turn"}`)) //nolint:errcheck // test server
	}))
	defer srv.Close()
	p := NewAnthropic("k", "m", srv.URL, 0.1, 5*time.Second, srv.Client())
	var out draftOut
	err := p.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out)
	if !errors.Is(err, domain.ErrInvalidModelOutput) {
		t.Fatalf("missing tool call must map to InvalidModelOutput: %v", err)
	}
}

func TestBuildRemoteProviderDegradesHonestly(t *testing.T) {
	key := "sk-test"
	cases := []struct {
		name    string
		config  RemoteProviderConfig
		apiKey  *string
		wantNil bool
		warnHas string
	}{
		{"unknown type", RemoteProviderConfig{ProviderType: "gemini"}, &key, true, "unknown remote provider type"},
		{"missing model", RemoteProviderConfig{ProviderType: OpenAICompat}, &key, true, "no model name"},
		{"missing key", RemoteProviderConfig{ProviderType: OpenAICompat, Model: "m"}, nil, true, "no API key is stored"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			prov, warning := BuildRemoteProvider(tc.config, tc.apiKey)
			if prov != nil || !tc.wantNil {
				t.Errorf("must degrade to nil provider: %v", prov)
			}
			if warning == "" || !strings.Contains(warning, tc.warnHas) {
				t.Errorf("warning must be actionable: %q", warning)
			}
			if strings.Contains(warning, "sk-test") {
				t.Error("warning must never leak the API key")
			}
		})
	}

	prov, warning := BuildRemoteProvider(RemoteProviderConfig{ProviderType: Anthropic, Model: "claude-x"}, &key)
	if prov == nil || warning != "" {
		t.Errorf("complete config must build a provider: %v %q", prov, warning)
	}
	if _, ok := prov.(*AnthropicProvider); !ok {
		t.Errorf("anthropic type expected, got %T", prov)
	}
	prov, _ = BuildRemoteProvider(RemoteProviderConfig{Model: "gpt-x"}, &key) // empty type defaults to openai_compat
	if _, ok := prov.(*OpenAICompatibleProvider); !ok {
		t.Errorf("default type expected openai_compat, got %T", prov)
	}
}
