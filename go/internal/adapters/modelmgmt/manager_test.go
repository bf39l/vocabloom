package modelmgmt

import (
	"context"
	"os"
	"path/filepath"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
)

func TestStatusStatesViaInjectedPaths(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "model.gguf")
	profile := runtime.ModelProfile{ProfileID: "p1", ExpectedSize: 3}
	pathFor := func(id string) (runtime.ModelProfile, string, bool) {
		if id != "p1" {
			return runtime.ModelProfile{}, "", false
		}
		return profile, path, true
	}
	m := NewManager(pathFor, nil)

	status, err := m.Status("unknown")
	if err != nil || status.State != runtime.StateMissing {
		t.Errorf("unknown profile must be missing: %v %+v", err, status)
	}
	if err := os.WriteFile(path, []byte("ab"), 0o644); err != nil {
		t.Fatal(err)
	}
	status, _ = m.Status("p1")
	if status.State != runtime.StateCorrupt {
		t.Errorf("wrong size must be corrupt: %v", status.State)
	}
	if err := os.WriteFile(path, []byte("abc"), 0o644); err != nil {
		t.Fatal(err)
	}
	status, _ = m.Status("p1")
	if status.State != runtime.StateUnverified {
		t.Errorf("right size without marker must be unverified: %v", status.State)
	}

	ok, err := m.Verify(context.Background(), "unknown")
	if err != nil || ok {
		t.Errorf("verify of missing artifact must be honest false: %v %v", ok, err)
	}
}
