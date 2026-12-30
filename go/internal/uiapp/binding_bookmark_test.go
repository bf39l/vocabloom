package uiapp

// Backend coverage for the Bookmark-tab bindings added during the UI parity work
// (M-G7r/M-G7s): rename, move and rewrite-history clearing against a real SQLite
// store — the field report "none of the buttons work" must not regress silently.

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/adapters/sqlite"
	"github.com/bf39l/vocabloom/go/internal/domain"
	"github.com/bf39l/vocabloom/go/internal/testing/fakes"
)

func newBookmarkApp(t *testing.T) *App {
	t.Helper()
	store, err := sqlite.NewAppStateRepository(filepath.Join(t.TempDir(), "app.sqlite"))
	if err != nil {
		t.Fatalf("store: %v", err)
	}
	t.Cleanup(func() { _ = store.Close() })
	return &App{Store: store, Favs: store}
}

func TestBindingRenameLabelReachesStore(t *testing.T) {
	a := newBookmarkApp(t)
	id, err := a.CreateLabel("Games", nil)
	if err != nil || id <= 0 {
		t.Fatalf("CreateLabel: %v (id=%d)", err, id)
	}
	if err := a.RenameLabel(id, "Words"); err != nil {
		t.Fatalf("RenameLabel: %v", err)
	}
	labels, err := a.ListLabels()
	if err != nil {
		t.Fatalf("ListLabels: %v", err)
	}
	for _, l := range labels {
		if l.ID == id && l.Name != "Words" {
			t.Fatalf("rename not persisted: got %q", l.Name)
		}
	}

	// Empty names are rejected, never silently stored.
	if err := a.RenameLabel(id, "   "); err == nil {
		t.Fatal("expected error for blank rename")
	}
}

func TestBindingMoveFavouriteRepointsLabel(t *testing.T) {
	a := newBookmarkApp(t)
	labelID, err := a.CreateLabel("Games", nil)
	if err != nil || labelID <= 0 {
		t.Fatalf("CreateLabel: %v (id=%d)", err, labelID)
	}
	snapshot := `{"headword":"run"}`
	if err := a.AddFavourite("run", domain.EN, nil, nil, nil, &snapshot); err != nil {
		t.Fatalf("AddFavourite: %v", err)
	}
	items, _ := a.ListFavourites()
	if len(items) != 1 || items[0].LabelID != nil {
		t.Fatalf("expected unlabelled favourite, got %+v", items)
	}
	if err := a.MoveFavourite(items[0].ID, &labelID); err != nil {
		t.Fatalf("MoveFavourite: %v", err)
	}
	items, _ = a.ListFavourites()
	if len(items) != 1 || items[0].LabelID == nil || *items[0].LabelID != labelID {
		t.Fatalf("move not persisted: %+v", items)
	}
	// Moving back to unlabelled works too.
	if err := a.MoveFavourite(items[0].ID, nil); err != nil {
		t.Fatalf("MoveFavourite(nil): %v", err)
	}
	items, _ = a.ListFavourites()
	if items[0].LabelID != nil {
		t.Fatalf("expected unlabelled after move-to-nil: %+v", items)
	}
}

func TestBindingClearRewriteHistoryEmptiesTable(t *testing.T) {
	a := newBookmarkApp(t)
	store := a.Store.(*sqlite.AppStateRepository)
	if err := store.RecordRewrite(context.Background(), domain.RewriteRecordParams{
		OriginalText: "need create an email reply", Tone: "professional", Rewritten: "Dear team, …",
	}); err != nil {
		t.Fatalf("RecordRewrite: %v", err)
	}
	rows, err := a.ListRewrites(10)
	if err != nil || len(rows) != 1 {
		t.Fatalf("expected one rewrite row, got %d (%v)", len(rows), err)
	}
	if err := a.ClearRewriteHistory(); err != nil {
		t.Fatalf("ClearRewriteHistory: %v", err)
	}
	rows, _ = a.ListRewrites(10)
	if len(rows) != 0 {
		t.Fatalf("history not cleared: %+v", rows)
	}
}

func TestBindingChoosePathsUseInjectedDialogs(t *testing.T) {
	a := newBookmarkApp(t)
	// Without injected dialogs the bindings degrade to "" (user cancelled).
	if p, err := a.ChooseExportPath(); err != nil || p != "" {
		t.Errorf("no dialog: got %q, %v", p, err)
	}
	a.SetFileDialogs(
		func() (string, error) { return "/tmp/bookmarks.txt", nil },
		func() (string, error) { return "/tmp/notes.txt", nil },
	)
	if p, _ := a.ChooseExportPath(); p != "/tmp/bookmarks.txt" {
		t.Errorf("export path = %q", p)
	}
	if p, _ := a.ChooseImportPath(); p != "/tmp/notes.txt" {
		t.Errorf("import path = %q", p)
	}
}

func TestBindingSetAudioEnabledPersistsAndFlips(t *testing.T) {
	a := newBookmarkApp(t)
	if enabled, err := a.AudioEnabled(); err != nil || enabled {
		t.Errorf("default audio consent must be off: %v %v", enabled, err)
	}
	if err := a.SetAudioEnabled(true); err != nil {
		t.Fatalf("SetAudioEnabled: %v", err)
	}
	if enabled, _ := a.AudioEnabled(); !enabled {
		t.Error("audio consent not persisted")
	}
	if err := a.SetAudioEnabled(false); err != nil {
		t.Fatalf("SetAudioEnabled(false): %v", err)
	}
	if enabled, _ := a.AudioEnabled(); enabled {
		t.Error("audio consent not cleared")
	}
}

type fakeAudioCoord struct{ enabled bool }

func (f *fakeAudioCoord) Pronunciations(context.Context, string, domain.Language) ([]domain.AudioClip, error) {
	return nil, nil
}
func (f *fakeAudioCoord) SetEnabled(v bool) { f.enabled = v }

func TestBindingSetAudioEnabledFlipsCoordinator(t *testing.T) {
	a := newBookmarkApp(t)
	coord := &fakeAudioCoord{}
	a.Audio = coord
	if err := a.SetAudioEnabled(true); err != nil {
		t.Fatalf("set: %v", err)
	}
	if !coord.enabled {
		t.Error("in-memory coordinator gate must flip")
	}
}

func TestBindingExportImportApkgRoundTrip(t *testing.T) {
	a := newBookmarkApp(t)
	labelID, err := a.CreateLabel("English", nil)
	if err != nil {
		t.Fatalf("CreateLabel: %v", err)
	}
	snapshot := `{"headword":"hello","senses":[{"part_of_speech":null,"definition_en":"an expression of greeting","meaning_zh":["interj. 喂, 嘿"],"usage_note":null,"evidence_ids":[]}],"ipa":"hә'lәu","examples":[]}`
	if err := a.AddFavourite("hello", domain.EN, nil, nil, &labelID, &snapshot); err != nil {
		t.Fatalf("AddFavourite: %v", err)
	}
	path := filepath.Join(t.TempDir(), "bookmarks.apkg")
	if err := a.ExportToFile("apkg", path); err != nil {
		t.Fatalf("ExportToFile(apkg): %v", err)
	}
	raw, err := os.ReadFile(path)
	if err != nil || len(raw) < 4 || string(raw[:2]) != "PK" {
		t.Fatalf("apkg not written as zip: %v len=%d", err, len(raw))
	}
	// Import into a fresh store: deck path becomes a label chain, note is plain
	// text from the snapshot HTML, and the favourite is restored.
	b := newBookmarkApp(t)
	res, err := b.ImportFromFile(path)
	if err != nil {
		t.Fatalf("ImportFromFile(apkg): %v", err)
	}
	if res.Imported != 1 || res.Skipped != 0 || res.NoDeckInfo {
		t.Fatalf("unexpected import result: %+v", res)
	}
	items, err := b.ListFavourites()
	if err != nil || len(items) != 1 || items[0].Headword != "hello" {
		t.Fatalf("imported favourites wrong: %+v %v", items, err)
	}
	if items[0].LabelID == nil {
		t.Fatalf("deck chain should create a label: %+v", items[0])
	}
	if items[0].Note == nil || !strings.Contains(*items[0].Note, "an expression of greeting") {
		t.Fatalf("expected plain note back from snapshot, got %+v", items[0].Note)
	}
	labels, _ := b.ListLabels()
	if len(labels) != 1 || labels[0].Name != "English" {
		t.Fatalf("label chain not restored: %+v", labels)
	}
}

func TestBindingFavouriteDetailUsesLexiconAndLemmaFallback(t *testing.T) {
	def := "to move quickly on foot"
	lex := &fakes.FakeLexiconRepository{
		Entries: map[string][]domain.LexicalEntry{
			"en/run": {{EntryID: "ecdict:1", Headword: "run", Language: domain.EN, SourceID: "ecdict", DefinitionEn: &def}},
		},
		Lemmas: map[string]string{"en/ran": "run"},
	}
	a := &App{Lexicon: lex}
	got, err := a.FavouriteDetail("ran", domain.EN)
	if err != nil {
		t.Fatalf("FavouriteDetail: %v", err)
	}
	if len(got) != 1 || got[0].Headword != "run" {
		t.Fatalf("lemma fallback failed: %+v", got)
	}
	none, err := a.FavouriteDetail("zzz", domain.EN)
	if err != nil || len(none) != 0 {
		t.Fatalf("missing entry must be honest empty: %+v %v", none, err)
	}
	var unwired App
	if out, err := unwired.FavouriteDetail("run", domain.EN); err != nil || len(out) != 0 {
		t.Fatalf("unwired lexicon must return empty: %+v %v", out, err)
	}
}
