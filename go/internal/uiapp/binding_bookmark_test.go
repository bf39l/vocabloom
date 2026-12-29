package uiapp

// Backend coverage for the Bookmark-tab bindings added during the UI parity work
// (M-G7r/M-G7s): rename, move and rewrite-history clearing against a real SQLite
// store — the field report "none of the buttons work" must not regress silently.

import (
	"context"
	"path/filepath"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/adapters/sqlite"
	"github.com/bf39l/vocabloom/go/internal/domain"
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
