// Package sidecar owns exactly one app-spawned llama-server process (plan §10):
// UNIX domain socket only — no TCP port is ever bound; the API key travels in an
// owner-only 0600 file referenced by path, never on the command line. Security
// hardening over the Python original (plan §4 of PLAN-V2-GO.md): the socket lives
// in a per-user private directory created mode 0700 and is chmod 0600 once bound,
// so other users cannot connect even knowing the path.
package sidecar

import (
	"bufio"
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

// State mirrors the Python ServerState machine (plan §10).
type State int

const (
	StateUninstalled State = iota
	StateDownloading
	StateReady
	StateStarting
	StateRunning
	StateStopping
	StateError
)

func (s State) String() string {
	switch s {
	case StateUninstalled:
		return "uninstalled"
	case StateDownloading:
		return "downloading"
	case StateReady:
		return "ready"
	case StateStarting:
		return "starting"
	case StateRunning:
		return "running"
	case StateStopping:
		return "stopping"
	default:
		return "error"
	}
}

// Profile is the pinned runtime + model pair handed to the manager.
type Profile struct {
	ProfileID          string
	BinaryPath         string
	ModelPath          string
	CtxSize            int
	NGLLayers          int
	ChatTemplateKwargs map[string]bool
}

// SpawnFn/ProbeFn/ClockFn are the injectable seams; tests substitute fakes and
// CI never launches a real binary or binds a socket (plan §10 discipline).
type SpawnFn func(args []string, logPath string) (processHandle, error)
type ProbeFn func(socketPath string) bool
type ClockFn func() time.Time

type processHandle interface {
	Returncode() *int
	Terminate() error
}

// Manager owns the sidecar lifecycle.
type Manager struct {
	profile       Profile
	socketPath    string
	state         State
	lastError     string
	apiKey        string
	keyFile       string
	proc          processHandle
	spawn         SpawnFn
	probe         ProbeFn
	clock         ClockFn
	startTimeout  time.Duration
	probeInterval time.Duration

	idleTimeout time.Duration
	lastUsed    time.Time
}

// NewManager builds a manager with production seams; socketPath override exists
// for tests and dev layouts.
func NewManager(profile Profile, socketPath string) *Manager {
	return &Manager{
		profile:       profile,
		socketPath:    socketPath,
		state:         StateUninstalled,
		spawn:         defaultSpawn,
		probe:         defaultProbe,
		clock:         time.Now,
		startTimeout:  60 * time.Second,
		probeInterval: 250 * time.Millisecond,
		idleTimeout:   10 * time.Minute,
	}
}

// State/LastError expose the lifecycle for UI status labels.
func (m *Manager) State() State      { return m.state }
func (m *Manager) LastError() string { return m.lastError }

// APIKey returns the per-launch key the sidecar was started with ("" until started
// and after cleanup); the client sends it as a Bearer token like Python's provider.
func (m *Manager) APIKey() string { return m.apiKey }

// DefaultSocketPath is the UID-scoped socket path inside a per-user private dir
// (mode 0700); POSIX-only — Windows has no getuid and fails loudly instead.
func DefaultSocketPath(profileID string) (string, error) {
	uid := os.Getuid()
	if uid == -1 {
		return "", errors.New("POSIX user IDs are unavailable on this platform")
	}
	dir := filepath.Join(os.TempDir(), fmt.Sprintf("vocabloom-%d", uid)) //nolint:gosec // per-user private dir, chmod 0700 below
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return "", fmt.Errorf("create private socket dir: %w", err)
	}
	if err := os.Chmod(dir, 0o700); err != nil {
		return "", fmt.Errorf("chmod private socket dir: %w", err)
	}
	suffix, err := randomHex(4)
	if err != nil {
		return "", err
	}
	return filepath.Join(dir, fmt.Sprintf("%s-%s.sock", profileID, suffix)), nil
}

// BuildArgs is the fixed argv — no shell interpolation (plan §10). The key travels
// in a 0600 file referenced by path, never on the command line.
func BuildArgs(p Profile, socketPath, apiKeyFile string) []string {
	return []string{
		p.BinaryPath,
		"-m", p.ModelPath,
		"--host", socketPath,
		"-c", fmt.Sprintf("%d", p.CtxSize),
		"-ngl", fmt.Sprintf("%d", p.NGLLayers),
		"--jinja", // GGUF chat template; required for chat_template_kwargs
		"--api-key-file", apiKeyFile,
	}
}

func defaultSpawn(args []string, logPath string) (processHandle, error) {
	logFile, err := os.OpenFile(logPath, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return nil, err
	}
	cmd := exec.Command(args[0], args[1:]...) //nolint:gosec // fixed argv from pinned manifest
	cmd.Stdout = logFile
	cmd.Stderr = logFile
	if err := cmd.Start(); err != nil {
		logFile.Close()
		return nil, err
	}
	go func() { _ = cmd.Wait(); logFile.Close() }()
	return &osHandle{cmd: cmd}, nil
}

type osHandle struct{ cmd *exec.Cmd }

func (h *osHandle) Returncode() *int {
	if h.cmd.ProcessState == nil {
		return nil
	}
	code := h.cmd.ProcessState.ExitCode()
	return &code
}
func (h *osHandle) Terminate() error { return h.cmd.Process.Kill() }

// defaultProbe health-checks the sidecar over its UNIX domain socket.
func defaultProbe(socketPath string) bool {
	client := udsClient(5*time.Second, socketPath)
	resp, err := client.Get("http://llama-server.uds/health")
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	return resp.StatusCode == 200
}

func udsClient(timeout time.Duration, socketPath string) *http.Client {
	transport := &http.Transport{}
	transport.DialContext = func(ctx context.Context, _, _ string) (net.Conn, error) {
		var d net.Dialer
		return d.DialContext(ctx, "unix", socketPath)
	}
	return &http.Client{Transport: transport, Timeout: timeout}
}

// randomHex returns n bytes of crypto/rand entropy as lowercase hex.
func randomHex(n int) (string, error) {
	buf := make([]byte, n)
	if _, err := rand.Read(buf); err != nil {
		return "", err
	}
	return hex.EncodeToString(buf), nil
}

func writeKeyFile(key string) (string, error) {
	f, err := os.CreateTemp("", "ai-dict-key-*.txt") // CreateTemp is 0600 by construction
	if err != nil {
		return "", err
	}
	defer f.Close()
	if _, err := f.WriteString(key); err != nil {
		os.Remove(f.Name())
		return "", err
	}
	return f.Name(), nil
}

// Start spawns the sidecar and waits for health; it raises InferenceUnavailable-
// equivalent errors on spawn failure, early exit or probe timeout. Orphan recovery:
// a stale socket from a crashed run is unlinked before each bind.
func (m *Manager) Start(ctx context.Context) error {
	m.state = StateStarting
	key, kerr := randomHex(32) // 64 hex chars of crypto/rand entropy
	if kerr != nil {
		m.state = StateError
		m.lastError = fmt.Sprintf("failed to generate API key: %v", kerr)
		return m.failLocked()
	}
	m.apiKey = key
	_ = os.Remove(m.socketPath) // orphan recovery

	keyFile, err := writeKeyFile(key)
	if err != nil {
		m.state = StateError
		m.lastError = fmt.Sprintf("failed to write key file: %v", err)
		return m.failLocked()
	}
	m.keyFile = keyFile
	logPath := strings.TrimSuffix(m.socketPath, ".sock") + ".log"

	proc, err := m.spawn(BuildArgs(m.profile, m.socketPath, keyFile), logPath)
	if err != nil {
		m.state = StateError
		m.lastError = fmt.Sprintf("failed to spawn llama-server: %v", err)
		m.cleanupLocked()
		return errors.New(m.lastError)
	}
	m.proc = proc

	deadline := m.clock().Add(m.startTimeout)
	for m.clock().Before(deadline) {
		if code := proc.Returncode(); code != nil {
			m.state = StateError
			m.lastError = fmt.Sprintf("llama-server exited during startup (code %d); see %s", *code, logPath)
			m.cleanupLocked()
			return errors.New(m.lastError)
		}
		if m.probe(m.socketPath) {
			m.state = StateRunning
			m.lastUsed = m.clock()
			// Hardening: restrict the bound socket to the owner (plan §4).
			_ = os.Chmod(m.socketPath, 0o600)
			return nil
		}
		select {
		case <-ctx.Done():
			m.state = StateError
			m.lastError = "startup cancelled"
			if proc.Returncode() == nil {
				_ = proc.Terminate()
			}
			m.cleanupLocked()
			return ctx.Err()
		case <-time.After(m.probeInterval):
		}
	}

	m.state = StateError
	m.lastError = fmt.Sprintf("llama-server not healthy within %s; see %s", m.startTimeout, logPath)
	if proc.Returncode() == nil {
		_ = proc.Terminate()
	}
	m.cleanupLocked()
	return errors.New(m.lastError)
}

func (m *Manager) failLocked() error { return errors.New(m.lastError) }

// Stop terminates the sidecar and removes socket + key file.
func (m *Manager) Stop() error {
	if m.proc != nil && m.proc.Returncode() == nil {
		_ = m.proc.Terminate()
	}
	m.state = StateStopping
	err := m.cleanupLocked()
	m.state = StateReady
	return err
}

func (m *Manager) cleanupLocked() error {
	var firstErr error
	if err := os.Remove(m.socketPath); err != nil && !os.IsNotExist(err) {
		firstErr = err
	}
	if m.keyFile != "" {
		if err := os.Remove(m.keyFile); err != nil && !os.IsNotExist(err) {
			firstErr = errors.Join(firstErr, err)
		}
		m.keyFile = ""
	}
	m.apiKey = ""
	return firstErr
}

// Client speaks the llama-server chat-completions protocol over the UDS.
type Client struct {
	socketPath         string
	timeout            time.Duration
	chatTemplateKwargs map[string]bool
	apiKey             string
}

func NewClient(socketPath string, timeout time.Duration, kwargs map[string]bool) *Client {
	return &Client{socketPath: socketPath, timeout: timeout, chatTemplateKwargs: kwargs}
}

// SetAPIKey installs the per-launch sidecar credential (Authorization: Bearer).
func (c *Client) SetAPIKey(key string) { c.apiKey = key }

// setAuth applies the bearer token when a key is present (parity: Python passes
// Authorization only when api_key is configured).
func (c *Client) setAuth(req *http.Request) {
	if c.apiKey != "" {
		req.Header.Set("Authorization", "Bearer "+c.apiKey)
	}
}

type sseChunk struct {
	Choices []struct {
		Delta struct {
			Content          *string `json:"content"`
			ReasoningContent *string `json:"reasoning_content"`
		} `json:"delta"`
		Message struct {
			Content          *string `json:"content"`
			ReasoningContent *string `json:"reasoning_content"`
		} `json:"message"`
	} `json:"choices"`
}

func (c *Client) payload(req domain.GenerationRequest, stream bool, out any) map[string]any {
	payload := map[string]any{
		"messages": []map[string]string{
			{"role": "system", "content": req.SystemPrompt},
			{"role": "user", "content": req.UserPrompt},
		},
		"max_tokens":      req.MaxOutputTokens,
		"temperature":     0.1, // Python provider default (plan §4 low temperature)
		"response_format": responseFormatFor(out),
	}
	if len(c.chatTemplateKwargs) > 0 {
		merged := map[string]any{}
		for k, v := range c.chatTemplateKwargs {
			merged[k] = v
		}
		payload["chat_template_kwargs"] = merged
	}
	if req.EnableThinking != nil {
		// Per-request override (plan §11 amendment 2026-12-27): compose thinks;
		// lookups/translation keep the server-level default.
		merged, _ := payload["chat_template_kwargs"].(map[string]any)
		if merged == nil {
			merged = map[string]any{}
		}
		merged["enable_thinking"] = *req.EnableThinking
		payload["chat_template_kwargs"] = merged
	}
	if stream {
		payload["stream"] = true
	}
	return payload
}

// responseFormatFor builds the strict json_schema envelope exactly like Python's
// _response_format (model_json_schema + strict). Real schemas replaced the empty
// placeholder, so llama-server enforces the draft shape (field report: garbage-free).
func responseFormatFor(out any) map[string]any {
	name, raw := "Draft", ""
	switch out.(type) {
	case *domain.ModelRewriteDraft:
		name, raw = "ModelRewriteDraft", rewriteDraftSchema
	case *domain.TranslationDraft:
		name, raw = "TranslationDraft", translationDraftSchema
	case *domain.ModelLookupDraft:
		name, raw = "ModelLookupDraft", lookupDraftSchema
	case *domain.ModelExamplesDraft:
		name, raw = "ModelExamplesDraft", examplesDraftSchema
	}
	schema := map[string]any{}
	if raw != "" {
		_ = json.Unmarshal([]byte(raw), &schema)
	}
	return map[string]any{
		"type": "json_schema",
		"json_schema": map[string]any{
			"name":   name,
			"schema": schema,
			"strict": true,
		},
	}
}

// Schemas generated from the Python pydantic models (model_json_schema output),
// keeping structured output identical across stacks.
const rewriteDraftSchema = `{"additionalProperties":false,"properties":{"note":{"anyOf":[{"maxLength":500,"type":"string"},{"type":"null"}],"default":null,"title":"Note"},"rewritten":{"maxLength":4096,"minLength":1,"title":"Rewritten","type":"string"}},"required":["rewritten"],"title":"ModelRewriteDraft","type":"object"}`

const translationDraftSchema = `{"additionalProperties":false,"properties":{"note":{"anyOf":[{"maxLength":500,"type":"string"},{"type":"null"}],"default":null,"title":"Note"},"source_corrected":{"anyOf":[{"maxLength":4096,"type":"string"},{"type":"null"}],"default":null,"title":"Source Corrected"},"translation":{"maxLength":4096,"minLength":1,"title":"Translation","type":"string"}},"required":["translation"],"title":"TranslationDraft","type":"object"}`

const lookupDraftSchema = `{"$defs":{"ModelExampleDraft":{"additionalProperties":false,"properties":{"chinese":{"maxLength":300,"minLength":1,"title":"Chinese","type":"string"},"english":{"maxLength":300,"minLength":1,"title":"English","type":"string"}},"required":["english","chinese"],"title":"ModelExampleDraft","type":"object"},"ModelSenseDraft":{"additionalProperties":false,"properties":{"definition_en":{"anyOf":[{"maxLength":500,"type":"string"},{"type":"null"}],"default":null,"title":"Definition En"},"meaning_zh":{"default":[],"items":{"type":"string"},"maxItems":8,"title":"Meaning Zh","type":"array"},"part_of_speech":{"anyOf":[{"maxLength":40,"type":"string"},{"type":"null"}],"default":null,"title":"Part Of Speech"},"usage_note":{"anyOf":[{"maxLength":300,"type":"string"},{"type":"null"}],"default":null,"title":"Usage Note"}},"title":"ModelSenseDraft","type":"object"}},"additionalProperties":false,"properties":{"examples":{"default":[],"items":{"$ref":"#/$defs/ModelExampleDraft"},"maxItems":5,"title":"Examples","type":"array"},"headword":{"anyOf":[{"maxLength":128,"type":"string"},{"type":"null"}],"default":null,"title":"Headword"},"senses":{"default":[],"items":{"$ref":"#/$defs/ModelSenseDraft"},"maxItems":8,"title":"Senses","type":"array"},"suggestions":{"default":[],"items":{"type":"string"},"maxItems":8,"title":"Suggestions","type":"array"}},"title":"ModelLookupDraft","type":"object"}`

const examplesDraftSchema = `{"$defs":{"ModelExampleDraft":{"additionalProperties":false,"properties":{"chinese":{"maxLength":300,"minLength":1,"title":"Chinese","type":"string"},"english":{"maxLength":300,"minLength":1,"title":"English","type":"string"}},"required":["english","chinese"],"title":"ModelExampleDraft","type":"object"}},"additionalProperties":false,"properties":{"examples":{"default":[],"items":{"$ref":"#/$defs/ModelExampleDraft"},"maxItems":5,"title":"Examples","type":"array"}},"title":"ModelExamplesDraft","type":"object"}`

// Generate fills out with the validated response body; failures raise typed errors.
func (c *Client) Generate(ctx context.Context, req domain.GenerationRequest, out any) error {
	_, err := c.generateFull(ctx, req, out)
	return err
}

// GenerateWithReasoning behaves like Generate and also returns reasoning text.
func (c *Client) GenerateWithReasoning(ctx context.Context, req domain.GenerationRequest, out any) (*string, error) {
	if req.OnReasoningDelta != nil {
		return c.generateStreamed(ctx, req, out)
	}
	return c.generateFull(ctx, req, out)
}

func (c *Client) generateFull(ctx context.Context, req domain.GenerationRequest, out any) (*string, error) {
	body, err := json.Marshal(c.payload(req, false, out))
	if err != nil {
		return nil, err
	}
	client := udsClient(c.timeout, c.socketPath)
	httpReq, err := http.NewRequestWithContext(ctx, http.MethodPost, "http://llama-server.uds/v1/chat/completions", bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	httpReq.Header.Set("Content-Type", "application/json")
	c.setAuth(httpReq)
	resp, err := client.Do(httpReq)
	if err != nil {
		return nil, &domain.ProviderError{Msg: fmt.Sprintf("llama-server unreachable: %v", err)}
	}
	defer resp.Body.Close()
	raw, rerr := io.ReadAll(resp.Body)
	if rerr != nil {
		return nil, &domain.ProviderError{Msg: fmt.Sprintf("read response: %v", rerr)}
	}
	if resp.StatusCode != 200 {
		snippet := string(raw)
		if len(snippet) > 200 {
			snippet = snippet[:200]
		}
		return nil, &domain.ProviderError{Msg: fmt.Sprintf("llama-server returned HTTP %d: %s", resp.StatusCode, snippet)}
	}
	var chunk sseChunk
	if uerr := json.Unmarshal(raw, &chunk); uerr != nil {
		return nil, &domain.InvalidModelOutputError{Reason: "malformed completion envelope"}
	}
	if len(chunk.Choices) == 0 || chunk.Choices[0].Message.Content == nil {
		return nil, &domain.InvalidModelOutputError{Reason: "server returned an empty completion content"}
	}
	content := *chunk.Choices[0].Message.Content
	if uerr := json.Unmarshal([]byte(content), out); uerr != nil {
		return nil, &domain.InvalidModelOutputError{Reason: fmt.Sprintf("draft validation failed: %v", uerr)}
	}
	var reasoning *string
	if chunk.Choices[0].Message.ReasoningContent != nil && *chunk.Choices[0].Message.ReasoningContent != "" {
		r := *chunk.Choices[0].Message.ReasoningContent
		reasoning = &r
	}
	return reasoning, nil
}

func (c *Client) generateStreamed(ctx context.Context, req domain.GenerationRequest, out any) (*string, error) {
	body, err := json.Marshal(c.payload(req, true, out))
	if err != nil {
		return nil, err
	}
	client := udsClient(c.timeout, c.socketPath)
	httpReq, err := http.NewRequestWithContext(ctx, http.MethodPost, "http://llama-server.uds/v1/chat/completions", bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	httpReq.Header.Set("Content-Type", "application/json")
	c.setAuth(httpReq)
	resp, err := client.Do(httpReq)
	if err != nil {
		return nil, &domain.ProviderError{Msg: fmt.Sprintf("llama-server unreachable: %v", err)}
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		raw, _ := io.ReadAll(io.LimitReader(resp.Body, 200))
		return nil, &domain.ProviderError{Msg: fmt.Sprintf("llama-server returned HTTP %d: %s", resp.StatusCode, raw)}
	}

	var reasoningParts, contentParts []string
	scanner := bufio.NewScanner(resp.Body)
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if !strings.HasPrefix(line, "data:") {
			continue
		}
		data := strings.TrimSpace(strings.TrimPrefix(line, "data:"))
		if data == "[DONE]" {
			break
		}
		var chunk sseChunk
		if uerr := json.Unmarshal([]byte(data), &chunk); uerr != nil {
			return nil, &domain.InvalidModelOutputError{Reason: "malformed SSE chunk from llama-server"}
		}
		if len(chunk.Choices) == 0 {
			continue
		}
		delta := chunk.Choices[0].Delta
		if delta.ReasoningContent != nil && *delta.ReasoningContent != "" {
			reasoningParts = append(reasoningParts, *delta.ReasoningContent)
			req.OnReasoningDelta(*delta.ReasoningContent)
		}
		if delta.Content != nil && *delta.Content != "" {
			contentParts = append(contentParts, *delta.Content)
		}
	}
	if err := scanner.Err(); err != nil {
		return nil, &domain.ProviderError{Msg: fmt.Sprintf("malformed SSE stream: %v", err)}
	}

	content := strings.Join(contentParts, "")
	if content == "" {
		return nil, &domain.InvalidModelOutputError{Reason: "server returned an empty completion content"}
	}
	if uerr := json.Unmarshal([]byte(content), out); uerr != nil {
		return nil, &domain.InvalidModelOutputError{Reason: fmt.Sprintf("draft validation failed: %v", uerr)}
	}
	reasoning := strings.Join(reasoningParts, "")
	var rp *string
	if reasoning != "" {
		rp = &reasoning
	}
	return rp, nil
}

// Close is part of the LLMProvider port surface.
func (c *Client) Close() error { return nil }
