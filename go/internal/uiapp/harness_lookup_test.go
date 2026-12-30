package uiapp

// Throwaway diagnostic harness (not shipped): reproduces the production composition
// root wiring and calls Lookup directly to see whether the hang lives in the Go path.

import (
	"os"
	"testing"
	"time"

	"github.com/bf39l/vocabloom/go/internal/adapters/lexicon"
	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
	"github.com/bf39l/vocabloom/go/internal/adapters/sqlite"
	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/app/prompts"
)

func TestHarnessLookupProductionWiring(t *testing.T) {
	paths := app.DefaultAppPaths()
	// go test runs from a temp exe dir; mirror production by pointing at the checkout.
	repoRoot := os.Getenv("VOCABLOOM_REPO_ROOT")
	if repoRoot == "" {
		repoRoot = "/Users/bo/github/bf39l/vocabloom"
	}
	repoPath := app.ResolveLexiconPath("", &paths, repoRoot)
	if repoPath == "" {
		t.Skip("no lexical pack at the checkout root; harness needs one")
	}
	t.Logf("lexicon path: %q", repoPath)
	repo := lexicon.NewRepository(repoPath)

	// Production state: the real user-data database (migrations + existing rows),
	// not a fresh temp DB — schema drift lives there.
	storePath := os.Getenv("VOCABLOOM_STORE")
	if storePath == "" {
		storePath = app.DefaultAppPaths().AppSQLite()
	}
	t.Logf("store: %q", storePath)
	store, err := sqlite.NewAppStateRepository(storePath)
	if err != nil {
		t.Fatalf("store: %v", err)
	}
	defer store.Close()

	cacheCtx := &app.CacheContext{
		ModelFingerprint: runtime.BundleProfile().ProfileID,
		PromptVersion:    "v4",
		SchemaVersion:    1,
		DatasetVersion:   "harness",
	}

	coord := app.NewLookupCoordinator(repo, nil, prompts.Engine{}, store, store, cacheCtx, nil, store, &app.RetrievalPolicy{})

	// Exercise the binding method itself (trackActive/logLine/marshaling-adjacent
	// code), not just the coordinator.
	bindings := &App{Store: store, Favs: store, LookupCoord: coord}
	bindings.SetEmitter(func(line string) { t.Logf("log: %s", line) })

	done := make(chan struct{})
	go func() {
		defer close(done)
		view, err := bindings.Lookup("run", "", "")
		if err != nil {
			t.Logf("Lookup error: %v", err)
			return
		}
		if view == nil || view.Result == nil {
			t.Logf("Lookup returned nil view/result")
			return
		}
		t.Logf("Lookup ok: status=%s headword=%q senses=%d label=%q",
			view.Result.Status, view.Result.Headword, len(view.Result.Senses), view.ProvenanceLabel)
	}()

	select {
	case <-done:
	case <-time.After(8 * time.Second):
		t.Fatal("HANG: Lookup did not return within 8s")
	}

}
