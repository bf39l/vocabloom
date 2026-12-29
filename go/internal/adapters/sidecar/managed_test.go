package sidecar

import (
	"context"
	"errors"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

type fakeProc struct{ code *int }

func (f *fakeProc) Returncode() *int { return f.code }
func (f *fakeProc) Terminate() error { return nil }

func TestManagedProviderStartsSidecarLazily(t *testing.T) {
	mgr := NewManager(Profile{ProfileID: "p", BinaryPath: "/bin/true", ModelPath: "/m.gguf"}, "/tmp/test-managed.sock")
	started := 0
	mgr.WithSeams(
		func([]string, string) (processHandle, error) { started++; return &fakeProc{}, nil },
		func(string) bool { return true },
	)
	p := NewManagedProvider(mgr, "/tmp/test-managed.sock", 5)

	var out draftLike
	err := p.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u"}, &out)
	// No real server listens on the fake socket, so the client step must fail —
	// but only AFTER the lazy start proved it ran first.
	if !errors.Is(err, domain.ErrProvider) {
		t.Fatalf("client step should surface ProviderError: %v", err)
	}
	if started != 1 {
		t.Errorf("sidecar must start exactly once lazily, got %d starts", started)
	}
	if mgr.State() != StateRunning {
		t.Errorf("manager should be running after first generate: %v", mgr.State())
	}
}

type draftLike struct{ X string }

func TestManagedProviderDegradesWhenSpawnFails(t *testing.T) {
	mgr := NewManager(Profile{ProfileID: "p"}, "/tmp/test-managed2.sock")
	mgr.WithSeams(
		func([]string, string) (processHandle, error) { return nil, errors.New("binary missing") },
		func(string) bool { return false },
	)
	p := NewManagedProvider(mgr, "/tmp/test-managed2.sock", 5)
	var out draftLike
	err := p.Generate(context.Background(), domain.GenerationRequest{SystemPrompt: "s", UserPrompt: "u"}, &out)
	if !errors.Is(err, domain.ErrProvider) {
		t.Fatalf("spawn failure must map to ProviderError for honest degradation: %v", err)
	}
}
