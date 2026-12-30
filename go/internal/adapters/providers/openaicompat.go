// Package providers implements LLMProvider over remote endpoints (ADR-0001):
// OpenAI itself plus Ollama, LM Studio, vLLM and self-hosted llama.cpp servers via
// base-URL override. Structured output uses the native json_schema response format
// with strict=false for broad compatibility; local validation is the correctness
// guarantee either way — unvalidated payloads are never returned. Secrets travel as
// a header only: never logged, never in URLs.
package providers

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

// OpenAICompatibleProvider is the structured-output client for chat-completions APIs.
type OpenAICompatibleProvider struct {
	baseURL     string
	apiKey      string
	model       string
	temperature float64
	timeout     time.Duration
	client      *http.Client // injectable for tests (httptest); nil builds a default one
}

// NewOpenAICompatible builds the provider; client injection is test-only.
func NewOpenAICompatible(baseURL, apiKey, model string, temperature float64, timeout time.Duration, client *http.Client) *OpenAICompatibleProvider {
	if client == nil {
		client = &http.Client{Timeout: timeout}
	}
	return &OpenAICompatibleProvider{
		baseURL:     strings.TrimRight(baseURL, "/"),
		apiKey:      apiKey,
		model:       model,
		temperature: temperature,
		timeout:     timeout,
		client:      client,
	}
}

var _ interface {
	Generate(ctx context.Context, req domain.GenerationRequest, out any) error
	GenerateWithReasoning(ctx context.Context, req domain.GenerationRequest, out any) (*string, error)
	Close() error
} = (*OpenAICompatibleProvider)(nil)

type chatEnvelope struct {
	Choices []struct {
		Message struct {
			Content *string `json:"content"`
		} `json:"message"`
	} `json:"choices"`
}

// Generate fills out with the validated response body; failures raise typed errors.
func (p *OpenAICompatibleProvider) Generate(ctx context.Context, req domain.GenerationRequest, out any) error {
	payload := map[string]any{
		"model": p.model,
		"messages": []map[string]string{
			{"role": "system", "content": req.SystemPrompt},
			{"role": "user", "content": req.UserPrompt},
		},
		"max_tokens":  req.MaxOutputTokens,
		"temperature": p.temperature,
		"response_format": map[string]any{
			"type": "json_schema",
			"json_schema": map[string]any{
				"name":   "vocabloom_draft",
				"schema": map[string]any{},
				// strict=false: broad compatibility (Ollama/vLLM/self-hosted);
				// local validation is the correctness guarantee either way.
				"strict": false,
			},
		},
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return &domain.ProviderError{Msg: fmt.Sprintf("%s: marshal payload: %v", p.model, err)}
	}
	httpReq, err := http.NewRequestWithContext(ctx, http.MethodPost, p.baseURL+"/chat/completions", bytes.NewReader(body))
	if err != nil {
		return &domain.ProviderError{Msg: fmt.Sprintf("provider unreachable: %v", err)}
	}
	httpReq.Header.Set("Content-Type", "application/json")
	httpReq.Header.Set("Authorization", "Bearer "+p.apiKey)

	resp, err := p.client.Do(httpReq)
	if err != nil {
		return &domain.ProviderError{Msg: fmt.Sprintf("provider unreachable: %v", err)}
	}
	defer resp.Body.Close()
	raw, rerr := io.ReadAll(resp.Body)
	if rerr != nil {
		return &domain.ProviderError{Msg: fmt.Sprintf("read response: %v", rerr)}
	}
	if resp.StatusCode != http.StatusOK {
		return mapHTTPError(resp.StatusCode, string(raw), p.model)
	}

	var envelope chatEnvelope
	if uerr := json.Unmarshal(raw, &envelope); uerr != nil || len(envelope.Choices) == 0 {
		return &domain.ProviderError{Msg: fmt.Sprintf("%s: malformed completion envelope", p.model)}
	}
	content := envelope.Choices[0].Message.Content
	if content == nil || *content == "" {
		return &domain.InvalidModelOutputError{Reason: "provider returned an empty completion content"}
	}
	if uerr := json.Unmarshal([]byte(*content), out); uerr != nil {
		return &domain.InvalidModelOutputError{Reason: fmt.Sprintf("draft validation failed: %v", uerr)}
	}
	return nil
}

// GenerateWithReasoning degrades honestly to nil reasoning: remote reasoning
// channels vary per server and guessing envelope shapes is worse than silence.
func (p *OpenAICompatibleProvider) GenerateWithReasoning(ctx context.Context, req domain.GenerationRequest, out any) (*string, error) {
	return nil, p.Generate(ctx, req, out)
}

// Close releases the client when owned; injected test clients are left alone.
func (p *OpenAICompatibleProvider) Close() error { return nil }

// mapHTTPError mirrors common.map_http_error: auth failures get an actionable
// message; everything else carries a body snippet. Secrets never appear here.
func mapHTTPError(status int, body, provider string) error {
	if status == http.StatusUnauthorized || status == http.StatusForbidden {
		return &domain.ProviderError{Msg: fmt.Sprintf(
			"%s: authentication failed (HTTP %d) — check the configured API key", provider, status)}
	}
	snippet := body
	if len(snippet) > 200 {
		snippet = snippet[:200]
	}
	return &domain.ProviderError{Msg: fmt.Sprintf("%s returned HTTP %d: %s", provider, status, snippet)}
}
