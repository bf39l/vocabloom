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

	"github.com/bf39l/vocabloom/go/internal/adapters/lexicon"
	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/uiapp"
)

//go:embed all:frontend/dist
var assets embed.FS

func main() {
	// Production wiring (M-G3 scaffold): lexicon from the dev/release layout; the
	// sidecar client is constructed lazily by the coordinator path once a model is
	// configured — until then lookups degrade honestly to NOT_FOUND with a caveat.
	repo := lexicon.NewRepository(defaultLexiconPath())

	cacheCtx := &app.CacheContext{
		ModelFingerprint: runtime.BundleProfile().ProfileID,
		PromptVersion:    "v4",
		SchemaVersion:    1,
		DatasetVersion:   defaultDatasetVersion(repo),
	}

	bindings := &uiapp.App{
		LookupCoord: app.NewLookupCoordinator(repo, nil, nil, nil, nil, cacheCtx, nil, nil, nil),
	}

	err := wails.Run(&options.App{
		Title:       "Vocabloom",
		Width:       980,
		Height:      720,
		AssetServer: &assetserver.Options{Assets: assets},
		Bind:        []interface{}{bindings},
		OnStartup:   func(_ context.Context) {}, // service wiring lands with M-G4
	})
	if err != nil {
		log.Fatal(err)
	}
}

func defaultLexiconPath() string { return "data/lexicon.sqlite" }

func defaultDatasetVersion(repo *lexicon.Repository) string {
	v, _ := lexicon.ReadDatasetVersion(defaultLexiconPath())
	if v == nil {
		return "unstamped-dev" // honest placeholder; never invent provenance (§7)
	}
	return *v
}
