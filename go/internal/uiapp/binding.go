// Package uiapp is the thin Wails binding layer (plan §3 rule 3): it marshals
// frontend calls into app-service methods and shapes presentation DTOs. No
// business logic lives here — provenance labelling rules are ported verbatim from
// the Python UI so labels never drift between implementations.
package uiapp

import (
	"context"

	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/domain"
)

// App is the bound service surface exposed to the frontend.
type App struct {
	LookupCoord *app.LookupCoordinator
	TranslateCo *app.TranslationCoordinator
	Compose     *app.ComposeCoordinator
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
	result, err := a.LookupCoord.Lookup(ctx, query, domain.EN, domain.ZH_HANS)
	if err != nil {
		return nil, err
	}
	return &LookupView{Result: result, ProvenanceLabel: ProvenanceLabel(result)}, nil
}

// Translate runs one translation and shapes the view for the frontend.
func (a *App) Translate(ctx context.Context, text string, src, tgt domain.Language) (*TranslateView, error) {
	result, err := a.TranslateCo.Translate(ctx, text, src, tgt)
	if err != nil {
		return nil, err
	}
	return &TranslateView{Result: result, ProvenanceLabel: TranslationProvenanceLabel(result)}, nil
}
