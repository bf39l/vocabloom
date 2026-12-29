package sidecar

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

type fakeHandle struct{ code *int }

func (h *fakeHandle) Returncode() *int { return h.code }
func (h *fakeHandle) Terminate() error { return nil }

func testProfile(t *testing.T) Profile {
	t.Helper()
	return Profile{ProfileID: "test", BinaryPath: "/bin/true", ModelPath: "/model.gguf", CtxSize: 4096, NGLLayers: 99}
}

func TestBuildArgsFixedOrder(t *testing.T) {
	p := testProfile(t)
	args := BuildArgs(p, "/tmp/x.sock", "/tmp/key.txt")
	want := []string{"/bin/true", "-m", "/model.gguf", "--host", "/tmp/x.sock", "-c", "4096", "-ngl", "99", "--jinja", "--api-key-file", "/tmp/key.txt"}
	if len(args) != len(want) {
		t.Fatalf("argv length %d want %d: %v", len(args), len(want), args)
	}
	for i := range want {
		if args[i] != want[i] {
			t.Errorf("argv[%d] = %q want %q", i, args[i], want[i])
		}
	}
}

func TestStartProbesUntilHealthyAndCleansUp(t *testing.T) {
	dir := t.TempDir()
	sock := filepath.Join(dir, "test.sock")
	m := NewManager(testProfile(t), sock)
	spawned := false
	m.spawn = func(args []string, logPath string) (processHandle, error) {
		spawned = true
		if !strings.Contains(strings.Join(args, " "), "--api-key-file") {
			t.Error("argv must carry the key file path")
		}
		return &fakeHandle{}, nil
	}
	probes := 0
	m.probe = func(string) bool { probes++; return probes >= 3 }

	if err := m.Start(context.Background()); err != nil {
		t.Fatalf("start: %v", err)
	}
	if !spawned || m.State() != StateRunning {
		t.Errorf("state=%v spawned=%v", m.State(), spawned)
	}
	if m.keyFile == "" {
		t.Fatal("key file must exist while running")
	}
	info, err := os.Stat(m.keyFile)
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Errorf("key file must be owner-only 0600: %v %v", info, err)
	}
	if err := m.Stop(); err != nil {
		t.Fatalf("stop: %v", err)
	}
	if _, err := os.Stat(m.keyFile); !os.IsNotExist(err) {
		t.Error("cleanup must remove the key file")
	}
}

func TestStartFailsOnEarlyExitAndCleansKeyFile(t *testing.T) {
	dir := t.TempDir()
	m := NewManager(testProfile(t), filepath.Join(dir, "test.sock"))
	code := 1
	m.spawn = func([]string, string) (processHandle, error) { return &fakeHandle{code: &code}, nil }
	m.probe = func(string) bool { return false }

	err := m.Start(context.Background())
	if err == nil {
		t.Fatal("early exit must fail startup")
	}
	if m.State() != StateError {
		t.Errorf("state=%v want error", m.State())
	}
	if m.keyFile != "" {
		t.Error("cleanup must clear the key file reference on failure")
	}
}

// unixServer listens on a SHORT relative socket path: macOS caps sun_path at
// ~104 chars and t.TempDir() paths exceed it ("invalid argument" on listen).
var unixServerCounter int

func unixServer(t *testing.T, handler http.HandlerFunc) string {
	t.Helper()
	unixServerCounter++
	sock := fmt.Sprintf("test-srv-%d.sock", unixServerCounter)
	ln, err := net.Listen("unix", sock)
	if err != nil {
		t.Fatalf("listen: %v", err)
	}
	srv := &http.Server{Handler: handler}
	go srv.Serve(ln) //nolint:errcheck // test server
	t.Cleanup(func() { srv.Close(); ln.Close(); os.Remove(sock) })
	return sock
}

type draftOut struct {
	Senses []string `json:"senses"`
}

func TestClientGenerateOverUnixSocket(t *testing.T) {
	sock := unixServer(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/v1/chat/completions" {
			t.Errorf("unexpected path %s", r.URL.Path)
		}
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, `{"choices":[{"message":{"content":"{\"senses\":[\"a\"]}","reasoning_content":"think"}}]}`)
	})
	c := NewClient(sock, 5*time.Second, map[string]bool{"enable_thinking": false})
	var out draftOut
	reasoning, err := c.GenerateWithReasoning(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out)
	if err != nil {
		t.Fatalf("generate: %v", err)
	}
	if len(out.Senses) != 1 || out.Senses[0] != "a" {
		t.Errorf("draft not parsed: %+v", out)
	}
	if reasoning == nil || *reasoning != "think" {
		t.Errorf("reasoning channel lost: %v", reasoning)
	}
}

func TestClientStreamedSSEFeedsHook(t *testing.T) {
	sock := unixServer(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		flusher := w.(http.Flusher) //nolint:errcheck
		for _, line := range []string{
			`data: {"choices":[{"delta":{"reasoning_content":"step-1"}}]}`,
			`data: {"choices":[{"delta":{"reasoning_content":"-2"}}]}`,
			`data: {"choices":[{"delta":{"content":"{\"senses\":["}}]}`,
			`data: {"choices":[{"delta":{"content":"\"streamed\"]}"}}]}`,
			"data: [DONE]",
		} {
			fmt.Fprintln(w, line)
			flusher.Flush()
		}
	})
	c := NewClient(sock, 5*time.Second, nil)
	var deltas []string
	var out draftOut
	req := domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10, OnReasoningDelta: func(s string) { deltas = append(deltas, s) }}
	reasoning, err := c.GenerateWithReasoning(context.Background(), req, &out)
	if err != nil {
		t.Fatalf("streamed generate: %v", err)
	}
	if len(deltas) != 2 || deltas[0] != "step-1" || deltas[1] != "-2" {
		t.Errorf("hook deltas wrong: %v", deltas)
	}
	if reasoning == nil || *reasoning != "step-1-2" {
		t.Errorf("joined reasoning wrong: %v", reasoning)
	}
	if len(out.Senses) != 1 || out.Senses[0] != "streamed" {
		t.Errorf("joined content not parsed: %+v", out)
	}
}

func TestClientProviderErrorOnHTTP500(t *testing.T) {
	sock := unixServer(t, func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
		fmt.Fprint(w, "boom")
	})
	c := NewClient(sock, 5*time.Second, nil)
	var out draftOut
	err := c.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out)
	if !errors.Is(err, domain.ErrProvider) {
		t.Fatalf("HTTP 500 must map to ErrProvider: %v", err)
	}
}

func TestClientInvalidModelOutputOnEmptyContent(t *testing.T) {
	sock := unixServer(t, func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprint(w, `{"choices":[{"message":{"content":""}}]}`)
	})
	c := NewClient(sock, 5*time.Second, nil)
	var out draftOut
	err := c.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out)
	if !errors.Is(err, domain.ErrInvalidModelOutput) {
		t.Fatalf("empty content must map to ErrInvalidModelOutput: %v", err)
	}
}

func TestClientSendsBearerAPIKey(t *testing.T) {
	// llama-server enforces --api-key-file: without the Authorization header every
	// request is 401 (field report: compose returned "llama server 401").
	var seen string
	sock := unixServer(t, func(w http.ResponseWriter, r *http.Request) {
		seen = r.Header.Get("Authorization")
		if seen != "Bearer secret-key" {
			w.WriteHeader(http.StatusUnauthorized)
			fmt.Fprint(w, `{"error":{"message":"Invalid API Key"}}`)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, `{"choices":[{"message":{"content":"{\"senses\":[\"a\"]}"}}]}`)
	})
	c := NewClient(sock, 5*time.Second, nil)
	c.SetAPIKey("secret-key")
	var out draftOut
	if err := c.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out); err != nil {
		t.Fatalf("generate: %v (Authorization seen: %q)", err, seen)
	}
	if seen != "Bearer secret-key" {
		t.Errorf("Authorization = %q, want Bearer secret-key", seen)
	}

	// Streamed path carries the same header.
	c2 := NewClient(sock, 5*time.Second, nil)
	c2.SetAPIKey("wrong")
	var out2 draftOut
	if err := c2.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, &out2); err == nil {
		t.Error("expected 401 ProviderError with wrong key")
	}
}

func TestManagerAPIKeyExposedForClient(t *testing.T) {
	m := NewManager(testProfile(t), "sock-x")
	m.WithSeams(
		func([]string, string) (processHandle, error) { return &fakeHandle{}, nil },
		func(string) bool { return true },
	)
	if err := m.Start(context.Background()); err != nil {
		t.Fatalf("start: %v", err)
	}
	if m.APIKey() == "" || len(m.APIKey()) != 64 {
		t.Errorf("APIKey = %q, want 64 hex chars", m.APIKey())
	}
	_ = m.Stop()
	if m.APIKey() != "" {
		t.Errorf("key must be cleared after stop, got %q", m.APIKey())
	}
}

func TestPayloadSendsRealSchemaAndLowTemperature(t *testing.T) {
	c := NewClient("sock", time.Second, nil)
	p := c.payload(domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u", MaxOutputTokens: 10}, false, &domain.ModelRewriteDraft{})
	if p["temperature"].(float64) != 0.1 {
		t.Errorf("temperature = %v, want 0.1 (Python default)", p["temperature"])
	}
	rf, _ := p["response_format"].(map[string]any)
	js, _ := rf["json_schema"].(map[string]any)
	if js["name"] != "ModelRewriteDraft" || js["strict"] != true {
		t.Errorf("response_format envelope wrong: %+v", rf)
	}
	schema, _ := js["schema"].(map[string]any)
	if len(schema) == 0 || schema["type"] != "object" {
		t.Errorf("schema must be the real draft schema, got %+v", schema)
	}
	props, _ := schema["properties"].(map[string]any)
	if _, ok := props["rewritten"]; !ok {
		t.Errorf("schema missing rewritten property: %+v", props)
	}
}
