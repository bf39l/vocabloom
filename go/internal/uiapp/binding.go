// Package uiapp is the thin Wails binding layer (plan §3 rule 3): it marshals
// frontend calls into app-service methods and shapes presentation DTOs. No
// business logic lives here — provenance labelling rules are ported verbatim from
// the Python UI so labels never drift between implementations.
package uiapp

import (
	"context"
	"encoding/base64"
	"os"
	"strconv"
	"strings"
	"sync"

	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/domain"
)

// App is the bound service surface exposed to the frontend.
type App struct {
	Store        HistoryStore     // nil until the composition root wires storage
	Audio        AudioCoordinator // nil until the composition root wires audio
	Favs         FavouriteStore   // nil until the composition root wires storage
	LookupCoord  *app.LookupCoordinator
	TranslateCo  *app.TranslationCoordinator
	ComposeCoord *app.ComposeCoordinator

	mu        sync.Mutex
	active    map[string]context.CancelFunc
	emit      func(line string)              // process-log sink; nil until main.go wires Wails events
	emitEvent func(name string, payload any) // arbitrary event sink (thinking deltas etc.)
}

// SetEventEmitter installs the sink for named frontend events (compose thinking
// stream, model progress). Called from binding methods only.
func (a *App) SetEventEmitter(fn func(name string, payload any)) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.emitEvent = fn
}

func (a *App) emitNamed(name string, payload any) {
	a.mu.Lock()
	fn := a.emitEvent
	a.mu.Unlock()
	if fn != nil {
		fn(name, payload)
	}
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

// HistoryStore is the slice of storage the history/settings views need.
type HistoryStore interface {
	ListHistory(limit int, kind *string, queryContains string) ([]domain.HistoryItem, error)
	DeleteHistoryItem(id int) error
	ClearHistory(kind *string) error
	GetSetting(key, def string) (string, error)
	SetSetting(key, value string) error
}

// ListHistory returns newest-first history rows with optional kind filter and
// literal substring search (LIKE wildcards escaped inside the store).
func (a *App) ListHistory(limit int, kind *string, queryContains string) ([]domain.HistoryItem, error) {
	if a.Store == nil {
		return nil, nil // honest empty until storage is wired
	}
	return a.Store.ListHistory(limit, kind, queryContains)
}

// DeleteHistory removes one row.
func (a *App) DeleteHistory(id int) error {
	if a.Store == nil {
		return nil
	}
	return a.Store.DeleteHistoryItem(id)
}

// ClearHistory clears all history or only one kind.
func (a *App) ClearHistory(kind *string) error {
	if a.Store == nil {
		return nil
	}
	return a.Store.ClearHistory(kind)
}

// GetSetting reads a persisted setting with an honest default.
func (a *App) GetSetting(key, def string) (string, error) {
	if a.Store == nil {
		return def, nil
	}
	return a.Store.GetSetting(key, def)
}

// SetSetting persists one setting value.
func (a *App) SetSetting(key, value string) error {
	if a.Store == nil {
		return nil
	}
	return a.Store.SetSetting(key, value)
}

// FavouriteStore is the slice of storage the favourites/labels views need.
type FavouriteStore interface {
	UpsertFavourite(headword string, language domain.Language, sourceEntryID, note *string, labelID *int, resultSnapshot *string) error
	RemoveFavourite(headword string, language domain.Language) error
	ListFavourites() ([]domain.FavouriteItem, error)
	ListLabels() ([]domain.FavouriteLabel, error)
	CreateLabel(name string, parentID *int) (int, error)
	DeleteLabel(id int) error
}

// AddFavourite saves or updates a headword with optional note/label/result snapshot.
func (a *App) AddFavourite(headword string, language domain.Language, sourceEntryID, note *string, labelID *int, resultSnapshot *string) error {
	if a.Favs == nil || headword == "" {
		return nil // honest no-op until storage is wired or input invalid
	}
	return a.Favs.UpsertFavourite(headword, language, sourceEntryID, note, labelID, resultSnapshot)
}

// RemoveFavourite deletes one saved headword.
func (a *App) RemoveFavourite(headword string, language domain.Language) error {
	if a.Favs == nil {
		return nil
	}
	return a.Favs.RemoveFavourite(headword, language)
}

// ListFavourites returns saved headwords newest-first with computed label paths.
func (a *App) ListFavourites() ([]domain.FavouriteItem, error) {
	if a.Favs == nil {
		return nil, nil
	}
	return a.Favs.ListFavourites()
}

// ListLabels returns the label tree rows ordered by name.
func (a *App) ListLabels() ([]domain.FavouriteLabel, error) {
	if a.Favs == nil {
		return nil, nil
	}
	return a.Favs.ListLabels()
}

// CreateLabel inserts a label under an optional parent and returns its id.
func (a *App) CreateLabel(name string, parentID *int) (int, error) {
	if a.Favs == nil || name == "" {
		return 0, nil
	}
	return a.Favs.CreateLabel(name, parentID)
}

// DeleteLabel removes a label and its whole subtree.
func (a *App) DeleteLabel(id int) error {
	if a.Favs == nil {
		return nil
	}
	return a.Favs.DeleteLabel(id)
}

// PronunciationStore is the slice of storage the audio surface needs.
type PronunciationStore interface {
	ListAudioVariants(headword string, language domain.Language) ([]string, error)
	GetAudioClip(headword string, language domain.Language, variant string) (*domain.AudioClip, bool, error)
	SaveAudioClip(clip domain.AudioClip) error
}

// AudioCoordinator is the slice of the pronunciation service the binding needs.
type AudioCoordinator interface {
	Pronunciations(ctx context.Context, headword string, language domain.Language) ([]domain.AudioClip, error)
}

// Pronunciations returns cached/downloaded clips for a headword (honest empty when
// unwired or consent-gated off).
func (a *App) Pronunciations(ctx context.Context, headword string, language domain.Language) ([]domain.AudioClip, error) {
	if a.Audio == nil || headword == "" {
		return nil, nil
	}
	return a.Audio.Pronunciations(ctx, headword, language)
}

// AudioDataURL reads a clip file into a data: URI so the frontend <audio> element
// can play user-data files that are not part of the embedded asset tree.
func (a *App) AudioDataURL(clip domain.AudioClip) (string, error) {
	if clip.LocalPath == nil || *clip.LocalPath == "" {
		return "", nil
	}
	data, err := os.ReadFile(*clip.LocalPath) //nolint:gosec // path derived from the store's own convention
	if err != nil {
		return "", err
	}
	ext := clip.Ext
	if ext == "" {
		ext = ".ogg"
	}
	mime := "audio/ogg"
	switch strings.ToLower(ext) {
	case ".mp3":
		mime = "audio/mpeg"
	case ".wav":
		mime = "audio/wav"
	}
	return "data:" + mime + ";base64," + base64.StdEncoding.EncodeToString(data), nil
}

// ComposeView is the presentation DTO for one compose (rewrite) result.
type ComposeView struct {
	Result          *domain.RewriteResult `json:"result"`
	ProvenanceLabel string                `json:"provenance_label"`
}

// Compose runs one compose request; reasoning deltas stream out as "compose-reasoning"
// events so the chat view can show a live thinking section (plan §11 amendment 2026-12-27d).
func (a *App) Compose(ctx context.Context, text, tone string) (*ComposeView, error) {
	cctx := a.trackActive("compose", ctx)
	defer a.untrackActive("compose")
	a.logLine("compose: submitting " + strconv.Itoa(len(text)) + " chars (" + tone + ")")
	result, err := a.ComposeCoord.Rewrite(cctx, text, tone, func(delta string) {
		a.emitNamed("compose-reasoning", delta)
	})
	if err != nil {
		a.logLine("compose: failed — " + err.Error())
		return nil, err
	}
	label := "AI-generated — unverified"
	if result.Cached {
		label += " (cached)"
	}
	a.logLine("compose: done")
	return &ComposeView{Result: result, ProvenanceLabel: label}, nil
}

// CancelCompose cancels the in-flight compose request, if any.
func (a *App) CancelCompose() { a.cancelActive("compose") }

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
