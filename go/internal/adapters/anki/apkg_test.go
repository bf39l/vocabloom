package anki

import (
	"archive/zip"
	"bytes"
	"database/sql"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/klauspost/compress/zstd"
	_ "modernc.org/sqlite"
)

func TestWriteShapeLegacyMembersAndMeta(t *testing.T) {
	payload, err := WriteApkg([]ApkgExportRow{
		{Headword: "hello", BackHTML: "<br>greeting", DeckSegments: []string{"English"}},
	})
	if err != nil {
		t.Fatalf("write: %v", err)
	}
	zr, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		t.Fatalf("zip: %v", err)
	}
	names := map[string]bool{}
	for _, f := range zr.File {
		names[f.Name] = true
	}
	if len(names) != 3 || !names["meta"] || !names["collection.anki21"] || !names["media"] {
		t.Fatalf("unexpected members: %v", names)
	}
	for _, f := range zr.File {
		if f.Name == "meta" {
			rc, _ := f.Open()
			buf := new(bytes.Buffer)
			_, _ = buf.ReadFrom(rc)
			_ = rc.Close()
			if !bytes.Equal(buf.Bytes(), []byte{0x08, 0x02}) {
				t.Fatalf("meta mismatch: %x", buf.Bytes())
			}
		}
	}
}

func TestRoundTripPreservesRows(t *testing.T) {
	rows := []ApkgExportRow{
		{Headword: "hello", BackHTML: "/həˈloʊ/<br>n. 喂", DeckSegments: []string{"English", "Gaming"}},
		{Headword: "ache", BackHTML: "v. 疼痛", DeckSegments: []string{"English"}},
	}
	payload, err := WriteApkgAt(rows, 1700000000000)
	if err != nil {
		t.Fatalf("write: %v", err)
	}
	path := filepath.Join(t.TempDir(), "rt.apkg")
	if err := os.WriteFile(path, payload, 0o644); err != nil {
		t.Fatal(err)
	}
	notes, err := ReadApkg(path)
	if err != nil {
		t.Fatalf("read: %v", err)
	}
	if len(notes) != 2 {
		t.Fatalf("notes=%d", len(notes))
	}
	if notes[0].Headword != "hello" || strings.Join(notes[0].DeckSegments, "/") != "English/Gaming" {
		t.Fatalf("note0=%+v", notes[0])
	}
	if notes[0].BackHTML != "/həˈloʊ/<br>n. 喂" {
		t.Fatalf("back html changed: %q", notes[0].BackHTML)
	}
	if notes[1].Headword != "ache" || strings.Join(notes[1].DeckSegments, "/") != "English" {
		t.Fatalf("note1=%+v", notes[1])
	}
}

func TestRoundTripUnlabelledRowsLandInDefaultDeck(t *testing.T) {
	payload, err := WriteApkgAt([]ApkgExportRow{{Headword: "hello", DeckSegments: nil}}, 1700000000000)
	if err != nil {
		t.Fatalf("write: %v", err)
	}
	path := filepath.Join(t.TempDir(), "d.apkg")
	if err := os.WriteFile(path, payload, 0o644); err != nil {
		t.Fatal(err)
	}
	notes, err := ReadApkg(path)
	if err != nil || len(notes) != 1 {
		t.Fatalf("read: %+v %v", notes, err)
	}
	if len(notes[0].DeckSegments) != 0 {
		t.Fatalf("Default must be filtered: %+v", notes[0].DeckSegments)
	}
}

func TestReaderErrorsHonest(t *testing.T) {
	path := filepath.Join(t.TempDir(), "bad.apkg")
	if err := os.WriteFile(path, []byte("not a zip"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := ReadApkg(path); err == nil {
		t.Fatal("expected error for non-zip")
	} else {
		var aer *ApkgError
		if !errors.As(err, &aer) {
			t.Fatalf("expected ApkgError, got %T %v", err, err)
		}
	}
}

func TestFieldToTextStripsMarkup(t *testing.T) {
	cases := map[string]string{
		"<div>ambush</div>":                "ambush",
		"a<br>b":                           "a b",
		"<span>hello &amp; welcome</span>": "hello & welcome",
		"  plain  text ":                   "plain text",
	}
	for in, want := range cases {
		if got := FieldToText(in); got != want {
			t.Errorf("FieldToText(%q)=%q want %q", in, got, want)
		}
	}
	if got := FieldToText("<div>unclosed <b>bold"); strings.Contains(got, "<") {
		t.Errorf("malformed markup leaked '<': %q", got)
	}
}

func TestReadModernZstdPackage(t *testing.T) {
	// Build a minimal modern-layout SQLite (decks table) and zstd-compress it
	// as collection.anki21b; reader must detect + decode it.
	tmpDB := filepath.Join(t.TempDir(), "modern.db")
	db, err := sql.Open("sqlite", tmpDB)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := db.Exec(`CREATE TABLE decks (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE notes (id INTEGER PRIMARY KEY, flds TEXT);
CREATE TABLE cards (id INTEGER PRIMARY KEY, nid INTEGER, did INTEGER);
INSERT INTO decks (id, name) VALUES (10, 'English'||char(31)||'Gaming');
INSERT INTO notes (id, flds) VALUES (1, '<b>hello</b>'||char(31)||'back');
INSERT INTO cards (id, nid, did) VALUES (1, 1, 10);`); err != nil {
		t.Fatal(err)
	}
	_ = db.Close()
	raw, err := os.ReadFile(tmpDB)
	if err != nil {
		t.Fatal(err)
	}
	enc, err := zstd.NewWriter(nil)
	if err != nil {
		t.Fatal(err)
	}
	compressed := enc.EncodeAll(raw, nil)
	_ = enc.Close()

	var buf bytes.Buffer
	zw := zip.NewWriter(&buf)
	for _, m := range []struct {
		name string
		data []byte
	}{{"collection.anki21b", compressed}, {"meta", []byte{0x08, 0x03}}} {
		w, werr := zw.Create(m.name)
		if werr != nil {
			t.Fatal(werr)
		}
		_, _ = w.Write(m.data)
	}
	if err := zw.Close(); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "modern.apkg")
	if err := os.WriteFile(path, buf.Bytes(), 0o644); err != nil {
		t.Fatal(err)
	}
	notes, err := ReadApkg(path)
	if err != nil {
		t.Fatalf("read: %v", err)
	}
	if len(notes) != 1 || notes[0].Headword != "hello" || strings.Join(notes[0].DeckSegments, "/") != "English/Gaming" {
		t.Fatalf("notes=%+v", notes)
	}
}
