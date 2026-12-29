// Vocabloom v0.2.0 — Go/Wails composition root (plan §3). Dependencies point
// inward: this file wires adapters into the uiapp binding layer; no business logic
// lives here, in the bindings, or in the frontend beyond presentation.
package main

import (
	"context"
	"embed"
	"log"

	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	wailsruntime "github.com/wailsapp/wails/v2/pkg/runtime"

	"github.com/bf39l/vocabloom/go/internal/adapters/lexicon"
	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
	"github.com/bf39l/vocabloom/go/internal/adapters/sqlite"
	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/app/prompts"
	"github.com/bf39l/vocabloom/go/internal/uiapp"
)

//go:embed all:frontend/dist
var assets embed.FS

func main() {
	paths := app.DefaultAppPaths()
	repo := lexicon.NewRepository(app.ResolveLexiconPath("", &paths, ""))

	store, err := sqlite.NewAppStateRepository(paths.AppSQLite())
	if err != nil {
		log.Fatalf("open app state: %v", err)
	}
	defer store.Close()

	cacheCtx := &app.CacheContext{
		ModelFingerprint: runtime.BundleProfile().ProfileID,
		PromptVersion:    "v4",
		SchemaVersion:    1,
		DatasetVersion:   defaultDatasetVersion(repo),
	}

	// The SQLite store satisfies the §12 ports directly (history + three caches +
	// rewrite recorder); provider stays nil until model configuration lands — the
	// coordinators degrade honestly to NOT_FOUND with a caveat in that state.
	// Pronunciation coordinator with no fetcher yet: honest empty until the
	// Wiktionary audio adapter lands; consent policy gates it identically.
	audioCoord := app.NewPronunciationCoordinator(nil, store, nil, paths.AudioDir())

	bindings := &uiapp.App{
		Store:        store,
		Favs:         store,
		Audio:        audioCoord,
		LookupCoord:  app.NewLookupCoordinator(repo, nil, prompts.Engine{}, store, store, cacheCtx, nil, nil, nil),
		TranslateCo:  app.NewTranslationCoordinator(nil, prompts.Engine{}, store, store, cacheCtx),
		ComposeCoord: app.NewComposeCoordinator(nil, prompts.Engine{}, store, store, cacheCtx),
	}

	var startupCtx context.Context
	err = wails.Run(&options.App{
		Title:       "Vocabloom",
		Width:       980,
		Height:      720,
		AssetServer: &assetserver.Options{Assets: assets},
		Bind:        []interface{}{bindings},
		OnStartup: func(ctx context.Context) {
			startupCtx = ctx
			bindings.SetEmitter(func(line string) {
				wailsruntime.EventsEmit(ctx, "process-log", line)
			})
			bindings.SetEventEmitter(func(name string, payload any) {
				wailsruntime.EventsEmit(ctx, name, payload)
			})
		},
		OnShutdown: func(_ context.Context) { _ = startupCtx },
	})
	if err != nil {
		log.Fatal(err)
	}
}

func defaultDatasetVersion(repo *lexicon.Repository) string {
	v, _ := lexicon.ReadDatasetVersion(app.ResolveLexiconPath("", nil, ""))
	if v == nil {
		return "unstamped-dev" // honest placeholder; never invent provenance (§7)
	}
	return *v
}
