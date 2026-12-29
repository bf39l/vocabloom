// Package uiapp is the thin Wails binding layer (plan §3 rule 3): it marshals
// frontend calls into app-service methods and shapes presentation DTOs. No
// business logic lives here — provenance labelling rules are ported verbatim from
// the Python UI so labels never drift between implementations.
package uiapp

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"

	"github.com/bf39l/vocabloom/go/internal/adapters/anki"
	"github.com/bf39l/vocabloom/go/internal/adapters/providers"
	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/domain"
)

// App is the bound service surface exposed to the frontend.
// RewriteHistoryStore is the slice of storage the chat view seeds from.
type RewriteHistoryStore interface {
	ListRewrites(limit int) ([]domain.RewriteHistoryItem, error)
	ClearRewrites() error
}

// AppStateStore combines the storage surfaces the binding layer needs; the SQLite
// adapter satisfies both halves with one type.
type AppStateStore interface {
	HistoryStore
	RewriteHistoryStore
}

// LexiconReader is the read-only lexical-pack surface used by favourite-detail
// expansion (Python workers._load_favourite_detail parity).
type LexiconReader interface {
	LookupExact(ctx context.Context, term string, language domain.Language) ([]domain.LexicalEntry, error)
	LookupLemmaFor(ctx context.Context, form string, language domain.Language) (*string, error)
}

type App struct {
	Lexicon      LexiconReader    // read-only pack for favourite detail expansion
	Store        AppStateStore    // nil until the composition root wires storage
	Models       ModelManager     // nil until the composition root wires runtime management
	ModelDir     string           // canonical download destination (user-data models dir)
	Keys         KeyStore         // owner-only credential store (ADR-0001)
	Audio        AudioCoordinator // nil until the composition root wires audio
	Favs         FavouriteStore   // nil until the composition root wires storage
	LookupCoord  *app.LookupCoordinator
	TranslateCo  *app.TranslationCoordinator
	ComposeCoord *app.ComposeCoordinator

	mu         sync.Mutex
	active     map[string]context.CancelFunc
	emit       func(line string)              // process-log sink; nil until main.go wires Wails events
	emitEvent  func(name string, payload any) // arbitrary event sink (thinking deltas etc.)
	saveDialog func() (string, error)         // Wails SaveFileDialog (Go-side only in v2)
	openDialog func() (string, error)         // Wails OpenFileDialog
}

// SetFileDialogs installs native dialog callbacks (Wails has no JS dialog API —
// the bindings must open them Go-side from the startup context).
func (a *App) SetFileDialogs(save func() (string, error), open func() (string, error)) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.saveDialog = save
	a.openDialog = open
}

// ChooseExportPath opens the native save dialog for a bookmark export file and
// returns the chosen path ("" when cancelled).
func (a *App) ChooseExportPath() (string, error) {
	a.mu.Lock()
	dlg := a.saveDialog
	a.mu.Unlock()
	if dlg == nil {
		return "", nil
	}
	return dlg()
}

// ChooseImportPath opens the native open dialog for an Anki notes file.
func (a *App) ChooseImportPath() (string, error) {
	a.mu.Lock()
	dlg := a.openDialog
	a.mu.Unlock()
	if dlg == nil {
		return "", nil
	}
	return dlg()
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

func (a *App) trackActive(key string) context.Context {
	cctx, cancel := context.WithCancel(context.Background())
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
// Lookup runs one dictionary lookup in the requested direction; empty language
// codes default to EN → zh-Hans (the product's primary pair). Direction parity with
// the Qt direction combo (_DIRECTIONS) is a user-visible control.
func (a *App) Lookup(query, srcLang, tgtLang string) (*LookupView, error) {
	src := domain.Language(srcLang)
	if src == "" {
		src = domain.EN
	}
	tgt := domain.Language(tgtLang)
	if tgt == "" {
		tgt = domain.ZH_HANS
	}
	cctx := a.trackActive("lookup")
	defer a.untrackActive("lookup")
	a.logLine("dictionary: looking up " + query)
	result, err := a.LookupCoord.Lookup(cctx, query, src, tgt)
	if err != nil {
		a.logLine("dictionary: failed — " + err.Error())
		return nil, err
	}
	a.logLine("dictionary: " + string(result.Status))
	return &LookupView{Result: result, ProvenanceLabel: ProvenanceLabel(result)}, nil
}

// Examples generates background AI usage examples for a verified headword
// (ADR-0005): honest empty slice on any failure mode, never invented examples
// and never cached failures. Binding parity with Python's request_examples.
func (a *App) Examples(headword string) ([]domain.Example, error) {
	if a.LookupCoord == nil {
		return nil, nil
	}
	return a.LookupCoord.GenerateExamples(context.Background(), headword)
}

// SetRetrievalEnabled persists the online-lookup consent and updates the live
// coordinator policy immediately (Python worker.set_retrieval_enabled parity;
// previously the Go policy was only seeded at launch).
func (a *App) SetRetrievalEnabled(enabled bool) error {
	value := "0"
	if enabled {
		value = "1"
	}
	if a.Store != nil {
		if err := a.Store.SetSetting("retrieval_enabled", value); err != nil {
			return err
		}
	}
	if a.LookupCoord != nil {
		a.LookupCoord.SetRetrievalEnabled(enabled)
	}
	return nil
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
	RenameLabel(id int, name string) error
	MoveFavourite(id int, labelID *int) error
	DeleteLabel(id int) error
}

// AddFavourite saves or updates a headword with optional note/label/result snapshot.
func (a *App) AddFavourite(headword string, language domain.Language, sourceEntryID, note *string, labelID *int, resultSnapshot *string) error {
	if a.Favs == nil || headword == "" {
		return nil // honest no-op until storage is wired or input invalid
	}
	a.logLine("bookmark: saved " + headword)
	return a.Favs.UpsertFavourite(headword, language, sourceEntryID, note, labelID, resultSnapshot)
}

// RemoveFavourite deletes one saved headword.
func (a *App) RemoveFavourite(headword string, language domain.Language) error {
	if a.Favs == nil {
		return nil
	}
	a.logLine("bookmark: removed " + headword)
	return a.Favs.RemoveFavourite(headword, language)
}

// FavouriteDetail returns the lexical-pack entries for a favourite without a
// stored snapshot (Python workers._load_favourite_detail parity: exact lookup
// then the EN lemma fallback chain — never a model/web call).
func (a *App) FavouriteDetail(headword string, language domain.Language) ([]domain.LexicalEntry, error) {
	if a.Lexicon == nil || headword == "" {
		return nil, nil
	}
	entries, err := a.Lexicon.LookupExact(context.Background(), headword, language)
	if err != nil {
		return nil, err
	}
	if len(entries) == 0 && language == domain.EN {
		lemma, lerr := a.Lexicon.LookupLemmaFor(context.Background(), headword, language)
		if lerr == nil && lemma != nil {
			entries, err = a.Lexicon.LookupExact(context.Background(), *lemma, language)
			if err != nil {
				return nil, err
			}
		}
	}
	return entries, nil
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
// RenameLabel renames one bookmark label (parity: Qt's Rename action on the tree).
func (a *App) RenameLabel(id int, name string) error {
	if a.Favs == nil || id <= 0 {
		return nil
	}
	return a.Favs.RenameLabel(id, name)
}

// MoveFavourite re-points a favourite at another label (parity: Qt "Move to…").
func (a *App) MoveFavourite(id int, labelID *int) error {
	if a.Favs == nil || id <= 0 {
		return nil
	}
	a.logLine("bookmark: moved favourite")
	return a.Favs.MoveFavourite(id, labelID)
}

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
	SetEnabled(value bool)
}

// SetAudioEnabled persists the ADR-0007 pronunciation consent (own setting,
// separate from web retrieval) and flips the in-memory gate for this session.
func (a *App) SetAudioEnabled(enabled bool) error {
	if a.Store != nil {
		value := "0"
		if enabled {
			value = "1"
		}
		if err := a.Store.SetSetting("audio_enabled", value); err != nil {
			return err
		}
	}
	if a.Audio != nil {
		a.Audio.SetEnabled(enabled)
	}
	return nil
}

// AudioEnabled reports the persisted pronunciation consent.
func (a *App) AudioEnabled() (bool, error) {
	if a.Store == nil {
		return false, nil
	}
	v, err := a.Store.GetSetting("audio_enabled", "0")
	if err != nil {
		return false, err
	}
	return v == "1", nil
}

// Pronunciations returns cached/downloaded clips for a headword (honest empty when
// unwired or consent-gated off).
func (a *App) Pronunciations(headword string, language domain.Language) ([]domain.AudioClip, error) {
	if a.Audio == nil || headword == "" {
		return nil, nil
	}
	return a.Audio.Pronunciations(context.Background(), headword, language)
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

// KeyStore is the slice of credential storage the backend-selection surface needs.
type KeyStore interface {
	Store(name, secret string) error
	Get(name string) (*string, error)
	Delete(name string) error
}

// BackendConfigView is the persisted AI-backend selection for the settings UI.
// Field names and settings keys mirror the Python implementation (workers.py
// _remote_state_locked): ai_backend ∈ none|local|remote (default local),
// remote_provider_type, remote_base_url, remote_model.
type BackendConfigView struct {
	Backend         string `json:"backend"`
	ProviderType    string `json:"provider_type"`
	BaseURL         string `json:"base_url"`
	Model           string `json:"model"`
	HasKey          bool   `json:"has_key"` // key for the selected provider
	HasOpenAIKey    bool   `json:"has_openai_key"`
	HasAnthropicKey bool   `json:"has_anthropic_key"`
}

// AI backend choices, matching Python's _AI_BACKENDS.
const (
	BackendNone   = "none"
	BackendLocal  = "local"
	BackendRemote = "remote"
)

// GetBackend reads the persisted backend selection plus whether keys are stored
// (Python settings schema, so both stacks share user-data state).
func (a *App) GetBackend() (BackendConfigView, error) {
	view := BackendConfigView{Backend: BackendLocal, ProviderType: "openai_compat"}
	if a.Store == nil {
		return view, nil
	}
	var err error
	if view.Backend, err = a.Store.GetSetting("ai_backend", BackendLocal); err != nil {
		return view, err
	}
	if view.ProviderType, err = a.Store.GetSetting("remote_provider_type", "openai_compat"); err != nil {
		return view, err
	}
	if view.BaseURL, err = a.Store.GetSetting("remote_base_url", ""); err != nil {
		return view, err
	}
	if view.Model, err = a.Store.GetSetting("remote_model", ""); err != nil {
		return view, err
	}
	if a.Keys != nil {
		for _, pt := range []string{"openai_compat", "anthropic"} {
			key, kerr := a.Keys.Get(providers.APIKeyName(pt))
			if kerr != nil {
				return view, kerr // corrupt store must surface, never silently discard
			}
			has := key != nil && *key != ""
			if pt == "openai_compat" {
				view.HasOpenAIKey = has
			} else {
				view.HasAnthropicKey = has
			}
		}
		if view.ProviderType == "anthropic" {
			view.HasKey = view.HasAnthropicKey
		} else {
			view.HasKey = view.HasOpenAIKey
		}
	}
	return view, nil
}

// SetBackend persists which AI backend the app uses: none | local | remote
// (Python's ai_backend setting; applies on next launch per ADR-0001).
func (a *App) SetBackend(backend string) error {
	if a.Store == nil {
		return nil
	}
	switch backend {
	case BackendNone, BackendLocal, BackendRemote:
	default:
		return nil // invalid modes degrade silently, matching Python's guard
	}
	return a.Store.SetSetting("ai_backend", backend)
}

// SaveRemoteConfig persists the remote provider configuration (Python's
// remote_provider_type / remote_base_url / remote_model).
func (a *App) SaveRemoteConfig(providerType, baseURL, model string) error {
	if a.Store == nil {
		return nil
	}
	if providerType != "openai_compat" && providerType != "anthropic" {
		return nil
	}
	if err := a.Store.SetSetting("remote_provider_type", providerType); err != nil {
		return err
	}
	if err := a.Store.SetSetting("remote_base_url", strings.TrimSpace(baseURL)); err != nil {
		return err
	}
	return a.Store.SetSetting("remote_model", strings.TrimSpace(model))
}

// SaveRemoteKey stores the API key in the owner-only keystore under the provider's
// canonical name; the secret never travels through settings or logs.
func (a *App) SaveRemoteKey(providerType, key string) error {
	if a.Keys == nil || key == "" {
		return nil
	}
	return a.Keys.Store(providers.APIKeyName(providerType), key)
}

// ForgetRemoteKey deletes the stored API key for a provider type.
func (a *App) ForgetRemoteKey(providerType string) error {
	if a.Keys == nil {
		return nil
	}
	return a.Keys.Delete(providers.APIKeyName(providerType))
}

// ModelManager is the slice of runtime management the settings UI needs.
type ModelManager interface {
	Status(profileID string) (runtime.ArtifactStatus, error)
	Verify(ctx context.Context, profileID string) (bool, error)
	Download(ctx context.Context, profileID, targetDir string, onProgress func(done, total int64), cancel <-chan struct{}) (string, error)
}

// ModelStatusView is the presentation DTO for one pinned artifact's integrity.
type ModelStatusView struct {
	ProfileID    string `json:"profile_id"`
	Path         string `json:"path"`
	State        string `json:"state"`
	ExpectedSize int64  `json:"expected_size"`
}

// ModelStatus returns the fast stat+marker integrity snapshot for a profile.
func (a *App) ModelStatus(profileID string) (ModelStatusView, error) {
	if a.Models == nil {
		return ModelStatusView{ProfileID: profileID, State: "missing"}, nil // honest until wired
	}
	status, err := a.Models.Status(profileID)
	if err != nil {
		return ModelStatusView{}, err
	}
	return ModelStatusView{ProfileID: status.ProfileID, Path: status.Path, State: status.State.String(), ExpectedSize: status.ExpectedSize}, nil
}

// VerifyModel runs the full SHA-256 pass against the manifest pin.
func (a *App) VerifyModel(profileID string) (bool, error) {
	if a.Models == nil {
		return false, nil // honest: nothing installed to verify
	}
	return a.Models.Verify(context.Background(), profileID)
}

// DownloadModel streams the pinned artifact with progress events and cancellation;
// verify-before-activate semantics live inside the downloader.
func (a *App) DownloadModel(profileID string) (string, error) {
	if a.Models == nil || a.ModelDir == "" {
		return "", &domain.ProviderError{Msg: "model management unavailable"}
	}
	a.logLine("model: downloading " + profileID)
	cctx := a.trackActive("model-download")
	path, err := a.Models.Download(cctx, profileID, a.ModelDir, func(done, total int64) {
		a.emitNamed("model-progress", map[string]int64{"done": done, "total": total})
	}, cctx.Done())
	if err != nil {
		a.logLine("model: download failed — " + err.Error())
		return "", err
	}
	a.logLine("model: verified and activated")
	return path, nil
}

// CancelModelDownload cancels the in-flight model download, if any.
func (a *App) CancelModelDownload() { a.cancelActive("model-download") }

// BookmarkStore is the slice of storage the Anki round trip needs.
type BookmarkStore interface {
	ListFavourites() ([]domain.FavouriteItem, error)
	ListLabels() ([]domain.FavouriteLabel, error)
	UpsertFavourite(headword string, language domain.Language, sourceEntryID, note *string, labelID *int, resultSnapshot *string) error
}

// ExportBookmarks renders favourites in the requested format ("text" = Anki notes,
// "json", "csv"); the text shape round-trips through ImportBookmarks.
func (a *App) ExportBookmarks(format string) (string, error) {
	if a.Favs == nil {
		return "", &domain.ProviderError{Msg: "bookmarks unavailable"}
	}
	favourites, err := a.Favs.ListFavourites()
	if err != nil {
		return "", err
	}
	labels, err := a.Favs.ListLabels()
	if err != nil {
		return "", err
	}
	switch format {
	case "json":
		return app.ExportJSON(favourites, labels)
	case "csv":
		return app.ExportCSV(favourites, labels)
	default: // "text" — the canonical Anki notes round-trip shape
		return app.ExportText(favourites, labels)
	}
}

// ImportResult reports what an import applied (honest counts for the UI).
type ImportResult struct {
	Imported   int  `json:"imported"`
	Skipped    int  `json:"skipped"`
	NoDeckInfo bool `json:"no_deck_info,omitempty"`
}

// ImportBookmarks parses an Anki notes export and applies it: deck paths become
// label chains under the root, headwords upsert as favourites. Malformed files
// raise instead of guessing (plan §7 honesty discipline).
func (a *App) ImportBookmarks(text string) (ImportResult, error) {
	if a.Favs == nil {
		return ImportResult{}, &domain.ProviderError{Msg: "bookmarks unavailable"}
	}
	rows, err := app.ParseAnkiNotes(text)
	if err != nil {
		return ImportResult{}, err
	}
	return a.applyImportRows(rows)
}

func (a *App) applyImportRows(rows []app.NoteRow) (ImportResult, error) {
	result := ImportResult{NoDeckInfo: true}
	for _, row := range rows {
		if len(row.DeckSegments) > 0 {
			result.NoDeckInfo = false
		}
		var labelID *int
		if len(row.DeckSegments) > 0 {
			// FavouriteStore already carries the LabelStore surface.
			id, cerr := app.EnsureLabelChain(a.Favs, row.DeckSegments)
			if cerr != nil {
				return result, cerr
			}
			labelID = id
		}
		if err := a.Favs.UpsertFavourite(row.Headword, domain.EN, nil, row.Note, labelID, nil); err != nil {
			result.Skipped++
			continue
		}
		result.Imported++
	}
	return result, nil
}

// ExportToFile renders bookmarks in the requested format and writes them to a
// user-chosen path (the frontend obtains it from a native save dialog).
func (a *App) ExportToFile(format, path string) error {
	if path == "" {
		return &domain.ProviderError{Msg: "no destination chosen"}
	}
	if strings.EqualFold(format, "apkg") || strings.EqualFold(filepath.Ext(path), ".apkg") {
		if a.Favs == nil {
			return &domain.ProviderError{Msg: "bookmarks unavailable"}
		}
		favourites, err := a.Favs.ListFavourites()
		if err != nil {
			return err
		}
		labels, err := a.Favs.ListLabels()
		if err != nil {
			return err
		}
		rows := make([]anki.ApkgExportRow, 0, len(favourites))
		for _, item := range favourites {
			var snapshot *domain.LookupResult
			if item.ResultSnapshot != nil && *item.ResultSnapshot != "" {
				var parsed domain.LookupResult
				if uerr := json.Unmarshal([]byte(*item.ResultSnapshot), &parsed); uerr == nil {
					snapshot = &parsed
				}
			}
			rows = append(rows, anki.ApkgExportRow{
				Headword:     item.Headword,
				BackHTML:     app.RenderNoteBack(snapshot, item.Note),
				DeckSegments: app.LabelChain(labels, item.LabelID),
			})
		}
		payload, werr := anki.WriteApkg(rows)
		if werr != nil {
			return werr
		}
		return os.WriteFile(path, payload, 0o644) //nolint:gosec // user-chosen export path
	}
	content, err := a.ExportBookmarks(format)
	if err != nil {
		return err
	}
	return os.WriteFile(path, []byte(content), 0o644) //nolint:gosec // user-chosen export path
}

// ImportFromFile reads an Anki notes file from a user-chosen path and applies it.
func (a *App) ImportFromFile(path string) (ImportResult, error) {
	if path == "" {
		return ImportResult{}, &domain.ProviderError{Msg: "no source chosen"}
	}
	if a.Favs == nil {
		return ImportResult{}, &domain.ProviderError{Msg: "bookmarks unavailable"}
	}
	if strings.EqualFold(filepath.Ext(path), ".apkg") {
		notes, err := anki.ReadApkg(path)
		if err != nil {
			return ImportResult{}, err
		}
		rows := make([]app.NoteRow, 0, len(notes))
		for _, note := range notes {
			plain := app.HTMLToPlain(note.BackHTML)
			var notePtr *string
			if plain != "" {
				notePtr = &plain
			}
			rows = append(rows, app.NoteRow{Headword: note.Headword, Note: notePtr, DeckSegments: note.DeckSegments})
		}
		return a.applyImportRows(rows)
	}
	raw, err := os.ReadFile(path) //nolint:gosec // user-chosen import path
	if err != nil {
		return ImportResult{}, err
	}
	return a.ImportBookmarks(string(raw))
}

// Version returns the product version string shown in the UI footer.
func (a *App) Version() string { return app.Version }

// ListRewrites returns persistent rewrite history newest-first; the Compose chat
// view seeds conversation bubbles from it ONCE (amendment 2026-12-27).
// ClearRewriteHistory wipes persistent compose history (parity: the Compose tab's
// "Clear history" button; Qt confirms before calling).
func (a *App) ClearRewriteHistory() error {
	if a.Store == nil {
		return nil
	}
	a.logLine("compose: cleared rewrite history")
	return a.Store.ClearRewrites()
}

func (a *App) ListRewrites(limit int) ([]domain.RewriteHistoryItem, error) {
	if a.Store == nil {
		return nil, nil // honest empty until storage is wired
	}
	return a.Store.ListRewrites(limit)
}

// ComposeView is the presentation DTO for one compose (rewrite) result.
type ComposeView struct {
	Result          *domain.RewriteResult `json:"result"`
	ProvenanceLabel string                `json:"provenance_label"`
}

// Compose runs one compose request; reasoning deltas stream out as "compose-reasoning"
// events so the chat view can show a live thinking section (plan §11 amendment 2026-12-27d).
func (a *App) Compose(text, tone string) (*ComposeView, error) {
	cctx := a.trackActive("compose")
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
func (a *App) Translate(text string, src, tgt domain.Language) (*TranslateView, error) {
	cctx := a.trackActive("translate")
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
