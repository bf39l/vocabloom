// Remote backend resolution for user-supplied providers (ADR-0001): pure
// construction logic shared by the composition root and tests. Given persisted
// settings and a stored API key it builds the matching LLMProvider — or degrades
// honestly to dictionary-only with an actionable warning when configuration is
// incomplete. Never raises for missing config; never fabricates a provider.
package providers

import (
	"strings"
	"time"

	"github.com/bf39l/vocabloom/go/internal/ports"
)

// Provider type ids persisted in app settings.
const (
	OpenAICompat = "openai_compat"
	Anthropic    = "anthropic"
)

// DefaultBaseURLs per provider type.
var DefaultBaseURLs = map[string]string{
	OpenAICompat: "https://api.openai.com/v1",
	Anthropic:    "https://api.anthropic.com",
}

// RemoteProviderConfig is the persisted remote-provider selection (settings keys are strings).
type RemoteProviderConfig struct {
	ProviderType string // defaults to OpenAICompat when empty
	BaseURL      string
	Model        string
}

// APIKeyName is the credential-store name for a provider type's API key — single
// source of truth shared by the composition root and the worker bridge.
func APIKeyName(providerType string) string { return providerType + ".api_key" }

// BuildRemoteProvider returns the configured provider or (nil, warning) degrading
// honestly. The API key is used in-memory only (header auth); it never appears in
// the returned warning text or any log line.
func BuildRemoteProvider(config RemoteProviderConfig, apiKey *string) (ports.LLMProvider, string) {
	providerType := config.ProviderType
	if providerType == "" {
		providerType = OpenAICompat
	}
	if _, ok := DefaultBaseURLs[providerType]; !ok {
		return nil, "unknown remote provider type " + providerType
	}
	model := strings.TrimSpace(config.Model)
	if model == "" {
		return nil, "remote AI selected but no model name is configured — set one under Settings → AI backend"
	}
	if apiKey == nil || *apiKey == "" {
		return nil, "remote AI selected but no API key is stored — add one under Settings → AI backend"
	}
	baseURL := strings.TrimSpace(config.BaseURL)
	if baseURL == "" {
		baseURL = DefaultBaseURLs[providerType]
	}
	switch providerType {
	case Anthropic:
		return NewAnthropic(*apiKey, model, baseURL, 0.1, 60*time.Second, nil), ""
	default:
		return NewOpenAICompatible(baseURL, *apiKey, model, 0.1, 60*time.Second, nil), ""
	}
}
