// Vocabloom v0.2.0 — Go/Wails composition root (plan §3). Dependencies point
// inward: this file wires adapters into the uiapp binding layer; no business logic
// lives here, in the bindings, or in the frontend beyond presentation.
package main

import (
	"context"
	"embed"
	"log"
	"path/filepath"

	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	wailsruntime "github.com/wailsapp/wails/v2/pkg/runtime"

	"github.com/bf39l/vocabloom/go/internal/adapters/lexicon"
	"github.com/bf39l/vocabloom/go/internal/adapters/modelmgmt"
	"github.com/bf39l/vocabloom/go/internal/adapters/providers"
	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
	"github.com/bf39l/vocabloom/go/internal/adapters/secrets"
	"github.com/bf39l/vocabloom/go/internal/adapters/sqlite"
	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/app/prompts"
	"github.com/bf39l/vocabloom/go/internal/ports"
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
	// Remote backend resolution (ADR-0001): settings + owner-only keystore decide
	// the provider at launch; incomplete config degrades to dictionary-only with an
	// actionable warning instead of fabricating a provider. Backend changes apply on
	// next launch (live swap is polish backlog).
	keys := secrets.NewFileKeyStore(filepath.Join(paths.UserData, "credentials.json"))
	bindingsKeys := keys
	backendView, backendErr := resolveBackend(store)
	var remoteProvider ports.LLMProvider
	if backendErr == nil {
		key, _ := keys.Get(providers.APIKeyName(backendView.ProviderType))
		remoteProvider, _ = providers.BuildRemoteProvider(
			providers.RemoteProviderConfig{ProviderType: backendView.ProviderType, BaseURL: backendView.BaseURL, Model: backendView.Model},
			key,
		)
	}

	// Model management over the pinned manifest; path resolution injected here so
	// the adapter never imports application-layer policy.
	models := modelmgmt.NewManager(
		func(profileID string) (runtime.ModelProfile, string, bool) {
			profile := runtime.GetProfile(profileID)
			if profile == nil {
				return runtime.ModelProfile{}, "", false
			}
			return *profile, app.ResolveModelFile(profile.Filename, profileID, &paths, ""), true
		},
		nil,
	)

	// Pronunciation coordinator with no fetcher yet: honest empty until the
	// Wiktionary audio adapter lands; consent policy gates it identically.
	audioCoord := app.NewPronunciationCoordinator(nil, store, nil, paths.AudioDir())

	bindings := &uiapp.App{
		Store:        store,
		Favs:         store,
		Keys:         bindingsKeys,
		Models:       models,
		ModelDir:     paths.ModelsDir(),
		Audio:        audioCoord,
		LookupCoord:  app.NewLookupCoordinator(repo, remoteProvider, prompts.Engine{}, store, store, cacheCtx, nil, nil, nil),
		TranslateCo:  app.NewTranslationCoordinator(remoteProvider, prompts.Engine{}, store, store, cacheCtx),
		ComposeCoord: app.NewComposeCoordinator(remoteProvider, prompts.Engine{}, store, store, cacheCtx),
	}

	var startupCtx context.Context
	err = wails.Run(&options.App{
		Title:       app.DisplayName + " " + app.Version,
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

// resolveBackend reads the persisted backend selection from app settings.
func resolveBackend(store *sqlite.AppStateRepository) (uiapp.BackendConfigView, error) {
	view := uiapp.BackendConfigView{ProviderType: "openai_compat"}
	var err error
	if view.ProviderType, err = store.GetSetting("backend_type", "openai_compat"); err != nil {
		return view, err
	}
	if view.BaseURL, err = store.GetSetting("backend_base_url", ""); err != nil {
		return view, err
	}
	view.Model, err = store.GetSetting("backend_model", "")
	return view, err
}

func defaultDatasetVersion(repo *lexicon.Repository) string {
	v, _ := lexicon.ReadDatasetVersion(app.ResolveLexiconPath("", nil, ""))
	if v == nil {
		return "unstamped-dev" // honest placeholder; never invent provenance (§7)
	}
	return *v
}
