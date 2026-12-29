package uiapp

// Throwaway diagnostic harness (not shipped): reproduces the production composition
// root wiring and calls Lookup directly to see whether the hang lives in the Go path.

import (
	"context"
	"path/filepath"
	"testing"
	"time"

	"github.com/bf39l/vocabloom/go/internal/adapters/lexicon"
	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
	"github.com/bf39l/vocabloom/go/internal/adapters/sqlite"
	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/app/prompts"
	"github.com/bf39l/vocabloom/go/internal/domain"
)

func TestHarnessLookupProductionWiring(t *testing.T) {
	paths := app.DefaultAppPaths()
	repoPath := app.ResolveLexiconPath("", &paths, "")
	t.Logf("lexicon path: %q", repoPath)
	repo := lexicon.NewRepository(repoPath)

	store, err := sqlite.NewAppStateRepository(filepath.Join(t.TempDir(), "app.sqlite"))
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

	done := make(chan struct{})
	go func() {
		defer close(done)
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		result, err := coord.Lookup(ctx, "run", domain.EN, domain.ZH_HANS)
		if err != nil {
			t.Logf("Lookup error: %v", err)
			return
		}
		t.Logf("Lookup ok: status=%s headword=%q senses=%d", result.Status, result.Headword, len(result.Senses))
	}()

	select {
	case <-done:
	case <-time.After(8 * time.Second):
		t.Fatal("HANG: Lookup did not return within 8s")
	}
}
