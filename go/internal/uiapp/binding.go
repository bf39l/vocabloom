// Package uiapp is the thin Wails binding layer (plan §3 rule 3): it marshals
// frontend calls into app-service methods and shapes presentation DTOs. No
// business logic lives here — provenance labelling rules are ported verbatim from
// the Python UI so labels never drift between implementations.
package uiapp

import (
	"context"
	"strconv"
	"sync"

	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/domain"
)

// App is the bound service surface exposed to the frontend.
type App struct {
	LookupCoord *app.LookupCoordinator
	TranslateCo *app.TranslationCoordinator
	Compose     *app.ComposeCoordinator

	mu     sync.Mutex
	active map[string]context.CancelFunc
	emit   func(line string) // process-log sink; nil until main.go wires Wails events
}

// SetEmitter installs the process-log sink (plan §11 amendment 2026-12-27b: every
// tab shows what the app is doing). Called from binding methods only.
func (a *App) SetEmitter(fn func(line string)) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.emit = fn
}

func (a *App) logLine(line string) {
	a.mu.Lock()
	fn := a.emit
	a.mu.Unlock()
	if fn != nil {
		fn(line)
	}
}

// CancelLookup cancels the in-flight lookup, if any (worker-bridge parity: stale
// results are discarded by request identity; here by context cancellation).
func (a *App) CancelLookup() { a.cancelActive("lookup") }

// CancelTranslate cancels the in-flight translation, if any.
func (a *App) CancelTranslate() { a.cancelActive("translate") }

func (a *App) cancelActive(key string) {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.active == nil {
		return
	}
	if cancel, ok := a.active[key]; ok {
		cancel()
		delete(a.active, key)
	}
}

func (a *App) trackActive(key string, ctx context.Context) context.Context {
	cctx, cancel := context.WithCancel(ctx)
	a.mu.Lock()
	if a.active == nil {
		a.active = map[string]context.CancelFunc{}
	}
	a.active[key] = cancel
	a.mu.Unlock()
	return cctx
}

func (a *App) untrackActive(key string) {
	a.mu.Lock()
	delete(a.active, key)
	a.mu.Unlock()
}

// LookupView is the presentation DTO for one lookup result.
type LookupView struct {
	Result          *domain.LookupResult `json:"result"`
	ProvenanceLabel string               `json:"provenance_label"`
}

// TranslateView is the presentation DTO for one translation result.
type TranslateView struct {
	Result          *domain.TranslationResult `json:"result"`
	ProvenanceLabel string                    `json:"provenance_label"`
}

// ProvenanceLabel derives the §11 status display from evidence — never
// self-reported by the model (ported verbatim from main_window.provenance_label).
func ProvenanceLabel(result *domain.LookupResult) string {
	if result.Status == domain.StatusNotFound {
		return "No result"
	}
	kinds := map[domain.EvidenceKind]bool{}
	for _, origin := range result.Origins {
		kinds[origin.Kind] = true
	}
	var label string
	switch {
	case len(kinds) == 1 && kinds[domain.KindLexicon]:
		label = "Verified local dictionary data"
	case kinds[domain.KindWeb]:
		// §8 grounded synthesis: WEB takes precedence so retrieved content is
		// never labelled plain AI-only.
		label = "Web-sourced — AI explanation"
	case kinds[domain.KindAIGenerated]:
		label = "AI-generated — unverified"
	default:
		label = "Status: " + string(result.Status)
	}
	if result.Cached {
		label += " (cached)"
	}
	return label
}

// TranslationProvenanceLabel labels translation results by evidence kind.
func TranslationProvenanceLabel(result *domain.TranslationResult) string {
	switch result.EvidenceKind {
	case domain.KindWeb:
		return "Web-sourced — AI explanation"
	case domain.KindAIGenerated:
		if result.Cached {
			return "AI-generated — unverified (cached)"
		}
		return "AI-generated — unverified"
	default:
		if result.Status == domain.StatusNotFound {
			return "No result"
		}
		return "Status: " + string(result.Status)
	}
}

// Lookup runs one dictionary lookup and shapes the view for the frontend.
func (a *App) Lookup(ctx context.Context, query string) (*LookupView, error) {
	cctx := a.trackActive("lookup", ctx)
	defer a.untrackActive("lookup")
	a.logLine("dictionary: looking up " + query)
	result, err := a.LookupCoord.Lookup(cctx, query, domain.EN, domain.ZH_HANS)
	if err != nil {
		a.logLine("dictionary: failed — " + err.Error())
		return nil, err
	}
	a.logLine("dictionary: " + string(result.Status))
	return &LookupView{Result: result, ProvenanceLabel: ProvenanceLabel(result)}, nil
}

// Translate runs one translation and shapes the view for the frontend.
func (a *App) Translate(ctx context.Context, text string, src, tgt domain.Language) (*TranslateView, error) {
	cctx := a.trackActive("translate", ctx)
	defer a.untrackActive("translate")
	a.logLine("translate: submitting " + strconv.Itoa(len(text)) + " chars")
	result, err := a.TranslateCo.Translate(cctx, text, src, tgt)
	if err != nil {
		a.logLine("translate: failed — " + err.Error())
		return nil, err
	}
	a.logLine("translate: " + string(result.Status))
	return &TranslateView{Result: result, ProvenanceLabel: TranslationProvenanceLabel(result)}, nil
}
