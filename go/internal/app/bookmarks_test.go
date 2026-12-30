package app

import (
	"strings"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

func strP(s string) *string { return &s }

func TestHTMLToPlainUnescapesLast(t *testing.T) {
	cases := map[string]string{
		"a<br>b":           "a\nb",
		"<b>bold</b>":      "bold",
		"&lt;b&gt;literal": "<b>literal", // escaped literals survive as visible text
		"  spaced  ":       "spaced",
		"x&amp;y<br/>z":    "x&y\nz",
	}
	for in, want := range cases {
		if got := HTMLToPlain(in); got != want {
			t.Errorf("HTMLToPlain(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestRenderNoteBackShape(t *testing.T) {
	result := &domain.LookupResult{
		Senses: []domain.Sense{{
			PartOfSpeech: strP("verb"),
			DefinitionEn: strP("to move quickly on foot"),
			MeaningZh:    []string{"跑", "奔跑"},
		}},
		IPA: strP("rʌn"), // stored form excludes the slashes; RenderNoteBack adds them
	}
	got := RenderNoteBack(result, nil)
	want := "/rʌn/<br>verb. to move quickly on foot — 跑；奔跑"
	if got != want {
		t.Errorf("back field wrong:\n got %q\nwant %q", got, want)
	}
	// Note-only fallback when no result.
	if got := RenderNoteBack(nil, strP("my note")); got != "my note" {
		t.Errorf("note fallback wrong: %q", got)
	}
}

func TestExportTextRoundTripsThroughImport(t *testing.T) {
	labels := []domain.FavouriteLabel{
		{ID: 1, Name: "English"},
		{ID: 2, Name: "Gaming", ParentID: intPtr(1)},
	}
	favs := []domain.FavouriteItem{{
		ID: 10, Headword: "run", Language: "en", LabelID: intPtr(2), Note: strP("n"),
	}}
	text, err := ExportText(favs, labels)
	if err != nil {
		t.Fatalf("export: %v", err)
	}
	if !strings.HasPrefix(text, "#separator:tab\n#html:true\n#deck column:3\n") {
		t.Errorf("directives missing: %q", text[:40])
	}
	rows, err := ParseAnkiNotes(text)
	if err != nil {
		t.Fatalf("import round trip: %v", err)
	}
	if len(rows) != 1 || rows[0].Headword != "run" {
		t.Fatalf("round trip lost the row: %+v", rows)
	}
	if strings.Join(rows[0].DeckSegments, "::") != "English::Gaming" {
		t.Errorf("deck chain lost: %v", rows[0].DeckSegments)
	}
}

func TestParseAnkiNotesRejectsGarbage(t *testing.T) {
	if _, err := ParseAnkiNotes(""); err == nil {
		t.Error("empty file must raise, never guess")
	}
	if _, err := ParseAnkiNotes("#deck column:abc\nrun\tx\t"); err == nil {
		t.Error("bad deck directive must raise")
	}
	// Tags-column fallback maps "::" paths when no deck column exists.
	// #tags column:N is 1-based: column 3 carries the "::" path in this row.
	rows, err := ParseAnkiNotes("#tags column:3\nrun\tnote\tEnglish::Gaming\n")
	if err != nil {
		t.Fatalf("tags fallback parse: %v", err)
	}
	if strings.Join(rows[0].DeckSegments, "::") != "English::Gaming" {
		t.Errorf("tags fallback wrong: %v", rows[0].DeckSegments)
	}
}

func TestEnsureLabelChainReusesExisting(t *testing.T) {
	store := &fakeLabelStore{labels: []domain.FavouriteLabel{{ID: 7, Name: "English"}}}
	id, err := EnsureLabelChain(store, []string{"English", "Gaming"})
	if err != nil {
		t.Fatalf("ensure chain: %v", err)
	}
	if id == nil || *id != store.labels[len(store.labels)-1].ID {
		t.Errorf("leaf id wrong: %v", id)
	}
	if len(store.created) != 1 || store.created[0] != "Gaming" {
		t.Errorf("only the missing segment must be created: %v", store.created)
	}
	// Second call reuses everything.
	before := len(store.created)
	if _, err := EnsureLabelChain(store, []string{"English", "Gaming"}); err != nil {
		t.Fatalf("ensure chain reuse: %v", err)
	}
	if len(store.created) != before {
		t.Error("existing chain must be reused, not duplicated")
	}
}

type fakeLabelStore struct {
	labels  []domain.FavouriteLabel
	created []string
	nextID  int
}

func (f *fakeLabelStore) ListLabels() ([]domain.FavouriteLabel, error) { return f.labels, nil }

func (f *fakeLabelStore) CreateLabel(name string, parentID *int) (int, error) {
	f.nextID++
	f.created = append(f.created, name)
	f.labels = append(f.labels, domain.FavouriteLabel{ID: f.nextID + 100, Name: name, ParentID: parentID})
	return f.nextID + 100, nil
}

func intPtr(i int) *int { return &i }
