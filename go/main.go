// Vocabloom v0.2.0 — Go/Wails v3 composition root (plan §3). Dependencies point
// inward: this file wires adapters into the uiapp binding layer; no business logic
// lives here, in the bindings, or in the frontend beyond presentation.
package main

import (
	"embed"
	"log"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"github.com/wailsapp/wails/v3/pkg/application"

	"github.com/bf39l/vocabloom/go/internal/adapters/lexicon"
	"github.com/bf39l/vocabloom/go/internal/adapters/modelmgmt"
	"github.com/bf39l/vocabloom/go/internal/adapters/providers"
	"github.com/bf39l/vocabloom/go/internal/adapters/retrieval"
	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
	"github.com/bf39l/vocabloom/go/internal/adapters/secrets"
	"github.com/bf39l/vocabloom/go/internal/adapters/sidecar"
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
	lexiconPath := app.ResolveLexiconPath("", &paths, "")
	// Startup diagnostic: the resolved pack path is the first thing to check when
	// lookups misbehave in a packaged/dev bundle (cwd differs under `open`).
	log.Printf("startup: lexicon=%q devRepoRoot=%q", lexiconPath, app.DevRepoRoot())
	repo := lexicon.NewRepository(lexiconPath)

	store, err := sqlite.NewAppStateRepository(paths.AppSQLite())
	if err != nil {
		log.Fatalf("open app state: %v", err)
	}
	defer store.Close()

	cacheCtx := &app.CacheContext{
		ModelFingerprint: runtime.BundleProfile().ProfileID,
		PromptVersion:    "v5",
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
	// Backend resolution order: persisted settings decide; the local profile owns a
	// lazily-started sidecar when both pinned artifacts resolve, remote providers go
	// through the factory, and anything incomplete degrades to honest nil.
	keys := secrets.NewFileKeyStore(filepath.Join(paths.UserData, "credentials.json"))
	bindingsKeys := keys
	backendView, backendErr := resolveBackend(store)

	var remoteProvider ports.LLMProvider
	if backendErr == nil && backendView.Backend == uiapp.BackendRemote {
		key, _ := keys.Get(providers.APIKeyName(backendView.ProviderType))
		remoteProvider, _ = providers.BuildRemoteProvider(
			providers.RemoteProviderConfig{ProviderType: backendView.ProviderType, BaseURL: backendView.BaseURL, Model: backendView.Model},
			key,
		)
	}

	var localProvider ports.LLMProvider
	if backendErr == nil && backendView.Backend == uiapp.BackendLocal {
		profile := runtime.BundleProfile()
		binary := app.ResolveRuntimeBinary("")
		modelPath := app.ResolveModelFile(profile.Filename, profile.ProfileID, &paths, "")
		if binary != "" && isExistingFile(modelPath) {
			socketPath, serr := sidecar.DefaultSocketPath(profile.ProfileID)
			if serr == nil {
				mgr := sidecar.NewManager(sidecar.Profile{
					ProfileID:          profile.ProfileID,
					BinaryPath:         binary,
					ModelPath:          modelPath,
					CtxSize:            4096,
					NGLLayers:          -1,
					ChatTemplateKwargs: map[string]bool{"enable_thinking": false},
				}, socketPath)
				localProvider = sidecar.NewManagedProvider(mgr, socketPath, 60)
			}
		}
	}

	chosen := remoteProvider
	if localProvider != nil {
		chosen = localProvider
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

	// Grounded-lookup evidence (§8): bounded Wiktionary fetcher behind the user's
	// retrieval consent (default OFF); the SQLite store carries the TTL'd evidence
	// cache. Without consent or with a failed fetch the coordinator degrades to
	// honest local-only results — never fabricated evidence.
	retrievalEnabled := false
	if v, err := store.GetSetting("retrieval_enabled", "0"); err == nil {
		retrievalEnabled = v == "1"
	}
	evidenceFetcher := retrieval.NewWiktionaryFetcher(nil, retrieval.WiktionaryEN, 10*time.Second, 512*1024, 2, time.Second)
	defaultPolicy := app.DefaultRetrievalPolicy() // Python defaults: 7d positive / 24h negative / 15s budget
	defaultPolicy.Enabled = retrievalEnabled
	retrievalPolicy := &defaultPolicy

	// Pronunciation coordinator (ADR-0007): bounded Commons/Wiktionary fetcher
	// behind the same retrieval consent gate; cache-first replay stays zero-network.
	audioFetcher := retrieval.NewPronunciationAudioFetcher(
		nil, retrieval.WiktionaryEN, retrieval.CommonsAudio,
		10*time.Second, 512*1024, retrieval.MaxAudioBytes, 2, time.Second)
	// ADR-0007 consent is its own setting (one-time speaker-button prompt),
	// deliberately NOT coupled to the web-evidence opt-in (Python __main__ parity).
	audioEnabled := false
	if v, err := store.GetSetting("audio_enabled", "0"); err == nil {
		audioEnabled = v == "1"
	}
	audioPolicy := &app.RetrievalPolicy{Enabled: audioEnabled}
	audioCoord := app.NewPronunciationCoordinator(audioFetcher, store, audioPolicy, paths.AudioDir())

	bindings := &uiapp.App{
		Lexicon:      repo,
		Store:        store,
		Favs:         store,
		Keys:         bindingsKeys,
		Models:       models,
		ModelDir:     paths.ModelsDir(),
		Audio:        audioCoord,
		LookupCoord:  app.NewLookupCoordinator(repo, chosen, prompts.Engine{}, store, store, cacheCtx, evidenceFetcher, store, retrievalPolicy),
		TranslateCo:  app.NewTranslationCoordinator(chosen, prompts.Engine{}, store, store, cacheCtx),
		ComposeCoord: app.NewComposeCoordinator(chosen, prompts.Engine{}, store, store, cacheCtx),
	}

	// Wails v3: the app owns the event bus, dialogs and menu managers. The binding
	// layer stays decoupled (it consumes injected emit/dialog callbacks), so the
	// only change from v2 is *how* those callbacks are implemented here.
	appInstance := application.New(application.Options{
		Name:        app.DisplayName,
		Description: "Offline-first English–Chinese dictionary and compose assistant",
		Services: []application.Service{
			application.NewService(bindings),
		},
		Assets: application.AssetOptions{
			Handler: application.AssetFileServerFS(assets),
		},
		Mac: application.MacOptions{
			// Closing the single window quits (macOS convention); OnShutdown below
			// stops the sidecar first so no llama-server process is orphaned.
			ApplicationShouldTerminateAfterLastWindowClosed: true,
		},
		OnShutdown: func() {
			// Close the lazy sidecar on every exit path (window close as well as
			// the menu Quit handler) so no llama-server process is orphaned.
			if closer, ok := localProvider.(interface{ Close() error }); ok {
				_ = closer.Close()
			}
		},
	})

	// Native menu parity: Qt exposes Settings as a ⌘, action and accelerators only
	// appear in the macOS menu bar when the native menu defines them. macOS
	// convention: About sits first under the app menu; it opens the frontend About
	// dialog (icon + name + version + copyright). Custom menus replace Wails'
	// default menu — re-add the standard Edit/Window menus so keyboard shortcuts
	// (⌘C/⌘V/⌘X/⌘A) keep working in the webview and Minimize/Zoom stay available.
	appMenu := application.NewMenu()
	vocabloomMenu := appMenu.AddSubmenu(app.DisplayName)
	vocabloomMenu.Add("About " + app.DisplayName).OnClick(func(_ *application.Context) {
		appInstance.Event.Emit("open-about")
	})
	vocabloomMenu.AddSeparator()
	vocabloomMenu.Add("Settings…").SetAccelerator("CmdOrCtrl+,").OnClick(func(_ *application.Context) {
		appInstance.Event.Emit("open-settings")
	})
	vocabloomMenu.AddSeparator()
	vocabloomMenu.Add("Quit").SetAccelerator("CmdOrCtrl+q").OnClick(func(_ *application.Context) {
		appInstance.Quit()
	})
	appMenu.AddRole(application.EditMenu)
	appMenu.AddRole(application.WindowMenu)
	appInstance.Menu.SetApplicationMenu(appMenu)

	// Window title parity with the Qt implementation (user report 2026-12-28):
	// "<Product> - <version>", dev checkouts appending their git hash so field
	// reports identify the exact code; packaged installs carry the plain version.
	appInstance.Window.NewWithOptions(application.WebviewWindowOptions{
		Title:     app.DisplayName + " - " + versionStamp(),
		Width:     980,
		Height:    720,
		MinWidth:  720, // Python MainWindow minimum size parity
		MinHeight: 540,
		URL:       "/",
	})

	// Wire the binding layer's injected seams to the v3 managers.
	bindings.SetEmitter(func(line string) {
		appInstance.Event.Emit("process-log", line)
	})
	bindings.SetEventEmitter(func(name string, payload any) {
		appInstance.Event.Emit(name, payload)
	})
	// Native file dialogs: v3 exposes them Go-side via the Dialog manager.
	bindings.SetFileDialogs(
		func() (string, error) {
			return appInstance.Dialog.SaveFileWithOptions(&application.SaveFileDialogOptions{
				Title:    "Export bookmarks",
				Filename: "vocabloom-bookmarks.txt",
				Filters: []application.FileFilter{
					{DisplayName: "Text (*.txt)", Pattern: "*.txt"},
					{DisplayName: "JSON (*.json)", Pattern: "*.json"},
					{DisplayName: "CSV (*.csv)", Pattern: "*.csv"},
					{DisplayName: "Anki package (*.apkg)", Pattern: "*.apkg"},
				},
			}).PromptForSingleSelection()
		},
		func() (string, error) {
			return appInstance.Dialog.OpenFileWithOptions(&application.OpenFileDialogOptions{
				Title: "Import Anki notes (plain text)",
				Filters: []application.FileFilter{
					{DisplayName: "Anki notes (*.txt)", Pattern: "*.txt"},
					{DisplayName: "Anki package (*.apkg)", Pattern: "*.apkg"},
					{DisplayName: "All files (*)", Pattern: "*"},
				},
			}).PromptForSingleSelection()
		},
	)

	if err := appInstance.Run(); err != nil {
		log.Fatal(err)
	}
}

// resolveBackend reads the persisted AI-backend selection using the Python
// settings schema (ai_backend / remote_*), so both stacks share user-data state.
func resolveBackend(store *sqlite.AppStateRepository) (uiapp.BackendConfigView, error) {
	view := uiapp.BackendConfigView{Backend: uiapp.BackendLocal, ProviderType: "openai_compat"}
	var err error
	if view.Backend, err = store.GetSetting("ai_backend", uiapp.BackendLocal); err != nil {
		return view, err
	}
	if view.ProviderType, err = store.GetSetting("remote_provider_type", "openai_compat"); err != nil {
		return view, err
	}
	if view.BaseURL, err = store.GetSetting("remote_base_url", ""); err != nil {
		return view, err
	}
	view.Model, err = store.GetSetting("remote_model", "")
	return view, err
}

func defaultDatasetVersion(repo *lexicon.Repository) string {
	v, _ := lexicon.ReadDatasetVersion(app.ResolveLexiconPath("", nil, ""))
	if v == nil {
		return "unstamped-dev" // honest placeholder; never invent provenance (§7)
	}
	return *v
}

// versionStamp mirrors main_window.app_version_stamp/build_stamp semantics.
func versionStamp() string {
	out, err := exec.Command("git", "rev-parse", "--short", "HEAD").Output() //nolint:gosec // fixed argv
	if err != nil {
		return app.Version // packaged install: no git, honest plain version
	}
	hash := strings.TrimSpace(string(out))
	if hash == "" {
		return app.Version
	}
	return app.Version + "+" + hash
}

func isExistingFile(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}
