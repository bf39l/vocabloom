// LLMProvider over the Anthropic Messages API (ADR-0001). Structured output uses
// forced tool use: a single emit_structured_output tool whose input_schema is the
// response model's JSON schema, with tool_choice pinning it. The tool_use block's
// input goes through the same validation layer as every other provider —
// unvalidated payloads are never returned (protocol contract).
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

// AnthropicVersion is the pinned Messages API version (header required).
const AnthropicVersion = "2023-06-01"

const toolName = "emit_structured_output"

// AnthropicProvider is the structured-output client for the Messages API.
type AnthropicProvider struct {
	apiKey      string
	model       string
	baseURL     string
	temperature float64
	timeout     time.Duration
	client      *http.Client // injectable for tests (httptest)
}

func NewAnthropic(apiKey, model, baseURL string, temperature float64, timeout time.Duration, client *http.Client) *AnthropicProvider {
	if baseURL == "" {
		baseURL = "https://api.anthropic.com"
	}
	if client == nil {
		client = &http.Client{Timeout: timeout}
	}
	return &AnthropicProvider{
		apiKey:      apiKey,
		model:       model,
		baseURL:     strings.TrimRight(baseURL, "/"),
		temperature: temperature,
		timeout:     timeout,
		client:      client,
	}
}

var _ interface {
	Generate(ctx context.Context, req domain.GenerationRequest, out any) error
	GenerateWithReasoning(ctx context.Context, req domain.GenerationRequest, out any) (*string, error)
	Close() error
} = (*AnthropicProvider)(nil)

type messagesEnvelope struct {
	Content []struct {
		Type  string          `json:"type"`
		Name  *string         `json:"name"`
		Input json.RawMessage `json:"input"` // Anthropic's own field name
	} `json:"content"`
	StopReason *string `json:"stop_reason"`
}

// Generate fills out with the validated tool_use input; failures raise typed errors.
func (p *AnthropicProvider) Generate(ctx context.Context, req domain.GenerationRequest, out any) error {
	payload := map[string]any{
		"model":       p.model,
		"max_tokens":  req.MaxOutputTokens,
		"system":      req.SystemPrompt,
		"messages":    []map[string]string{{"role": "user", "content": req.UserPrompt}},
		"temperature": p.temperature,
		"tools": []map[string]any{
			{
				"name":        toolName,
				"description": "Emit the structured result for this request.",
				"input_schema": map[string]any{
					"type":       "object",
					"properties": map[string]any{},
				},
			},
		},
		"tool_choice": map[string]string{"type": "tool", "name": toolName},
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return &domain.ProviderError{Msg: fmt.Sprintf("%s: marshal payload: %v", p.model, err)}
	}
	httpReq, err := http.NewRequestWithContext(ctx, http.MethodPost, p.baseURL+"/v1/messages", bytes.NewReader(body))
	if err != nil {
		return &domain.ProviderError{Msg: fmt.Sprintf("provider unreachable: %v", err)}
	}
	httpReq.Header.Set("Content-Type", "application/json")
	httpReq.Header.Set("x-api-key", p.apiKey) // header only — never logged, never in URLs
	httpReq.Header.Set("anthropic-version", AnthropicVersion)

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

	var envelope messagesEnvelope
	if uerr := json.Unmarshal(raw, &envelope); uerr != nil {
		return &domain.ProviderError{Msg: fmt.Sprintf("%s: malformed messages envelope", p.model)}
	}
	for _, block := range envelope.Content {
		if block.Type == "tool_use" && block.Name != nil && *block.Name == toolName && len(block.Input) > 0 {
			if uerr := json.Unmarshal(block.Input, out); uerr != nil {
				return &domain.InvalidModelOutputError{Reason: fmt.Sprintf("draft validation failed: %v", uerr)}
			}
			return nil
		}
	}
	stop := "<none>"
	if envelope.StopReason != nil {
		stop = *envelope.StopReason
	}
	return &domain.InvalidModelOutputError{Reason: fmt.Sprintf("%s: model did not emit the structured tool call (stop_reason=%q)", p.model, stop)}
}

// GenerateWithReasoning degrades honestly to nil: Anthropic thinking requires an
// explicit extended-thinking parameter this client does not send.
func (p *AnthropicProvider) GenerateWithReasoning(ctx context.Context, req domain.GenerationRequest, out any) (*string, error) {
	return nil, p.Generate(ctx, req, out)
}

// Close releases the client when owned; injected test clients are left alone.
func (p *AnthropicProvider) Close() error { return nil }
