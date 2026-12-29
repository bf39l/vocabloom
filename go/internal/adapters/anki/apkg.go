// Package anki implements clean-room Anki .apkg container read/write
// (Python infrastructure/anki/apkg.py parity, user request 2026-12-28).
//
// Format facts (no AGPL code/schema blobs copied):
//   - modern package: protobuf meta{version=3}, zstd-compressed
//     collection.anki21b SQLite (schema V18), plus legacy copy;
//   - legacy package (what we write): meta = protobuf {version=2}, plain
//     SQLite member collection.anki21 (schema V11), media = "{}".
package anki

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"html"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/klauspost/compress/zstd"
	"modernc.org/sqlite"
	_ "modernc.org/sqlite"
)

// ApkgError is the honest failure for unreadable or unsupported apkg containers.
type ApkgError struct{ Msg string }

func (e *ApkgError) Error() string { return e.Msg }

// ApkgNote is one imported note: plain-text front, raw back HTML, deck path.
type ApkgNote struct {
	Headword     string
	BackHTML     string
	DeckSegments []string
}

// ApkgExportRow is one note to write into an apkg package.
type ApkgExportRow struct {
	Headword     string
	BackHTML     string
	DeckSegments []string
}

var (
	legacyMeta    = []byte{0x08, 0x02} // PackageMetadata{version=2}
	mediaEmpty    = []byte("{}")
	collationOnce bool
)

func ensureCollation() {
	if !collationOnce {
		collationOnce = true
		_ = sqlite.RegisterCollationUtf8("unicase", strings.Compare)
	}
}

// FieldToText strips Anki rich-text markup to collapsed plain text; never raises.
// Block-level tags become spaces so '<div>a</div><div>b</div>' keeps a word break.
func FieldToText(raw string) string {
	var b strings.Builder
	inTag := false
	for i := 0; i < len(raw); {
		ch := raw[i]
		if ch == '<' {
			j := strings.IndexByte(raw[i:], '>')
			if j < 0 {
				// malformed/unclosed tag: drop the remainder rather than leaking '<'
				break
			}
			end := i + j
			tag := raw[i : end+1]
			lower := strings.ToLower(tag)
			if strings.HasPrefix(lower, "<br") || strings.HasPrefix(lower, "<div") ||
				strings.HasPrefix(lower, "<p") || strings.HasPrefix(lower, "<li") {
				b.WriteByte(' ')
			}
			inTag = false
			i = end + 1
			_ = inTag
			continue
		}
		b.WriteByte(ch)
		i++
	}
	text := html.UnescapeString(b.String())
	return strings.Join(strings.Fields(text), " ")
}

// ReadApkg extracts notes from an .apkg file.
func ReadApkg(path string) ([]ApkgNote, error) {
	ensureCollation()
	archive, err := zip.OpenReader(path)
	if err != nil {
		var pathErr *os.PathError
		if errors.As(err, &pathErr) {
			// OSError-style permission/missing file errors are real errors, not zip errors.
		}
		if strings.Contains(err.Error(), "not a valid zip file") || strings.Contains(err.Error(), "zip") {
			return nil, &ApkgError{Msg: fmt.Sprintf("%s: not a zip archive", filepath.Base(path))}
		}
		return nil, err
	}
	defer archive.Close()

	var member *zip.File
	var zstdCompressed bool
	for _, f := range archive.File {
		switch f.Name {
		case "collection.anki21b":
			if member == nil || member.Name != "collection.anki21b" {
				member = f
				zstdCompressed = true
			}
		case "collection.anki21":
			if member == nil || member.Name == "collection.anki2" {
				member = f
				zstdCompressed = false
			}
		case "collection.anki2":
			if member == nil {
				member = f
				zstdCompressed = false
			}
		}
	}
	if member == nil {
		// Preserve priority: anki21b > anki21 > anki2.
		for _, name := range []string{"collection.anki21b", "collection.anki21", "collection.anki2"} {
			for _, f := range archive.File {
				if f.Name == name {
					member = f
					break
				}
			}
			if member != nil {
				break
			}
		}
	}
	if member == nil {
		return nil, &ApkgError{Msg: fmt.Sprintf("%s: no collection member found", filepath.Base(path))}
	}
	// Re-evaluate zstd flag by member name (priority loop above may pick differently).
	zstdCompressed = member.Name == "collection.anki21b"

	rc, err := member.Open()
	if err != nil {
		return nil, err
	}
	raw, err := io.ReadAll(rc)
	_ = rc.Close()
	if err != nil {
		return nil, err
	}
	payload := raw
	if zstdCompressed {
		dec, derr := zstd.NewReader(nil)
		if derr != nil {
			return nil, &ApkgError{Msg: fmt.Sprintf("%s: zstd decode failed: %v", filepath.Base(path), derr)}
		}
		payload, derr = dec.DecodeAll(raw, nil)
		dec.Close()
		if derr != nil {
			return nil, &ApkgError{Msg: fmt.Sprintf("%s: zstd decode failed: %v", filepath.Base(path), derr)}
		}
	}

	tmp, err := os.CreateTemp("", "vocabloom-anki-member-*.db")
	if err != nil {
		return nil, err
	}
	tmpPath := tmp.Name()
	defer os.Remove(tmpPath)
	if _, err := tmp.Write(payload); err != nil {
		_ = tmp.Close()
		return nil, err
	}
	if err := tmp.Close(); err != nil {
		return nil, err
	}

	db, err := sql.Open("sqlite", tmpPath)
	if err != nil {
		return nil, err
	}
	defer db.Close()

	decks := map[int64]string{}
	if member.Name == "collection.anki21b" {
		rows, derr := db.Query("SELECT id, name FROM decks")
		if derr != nil {
			return nil, &ApkgError{Msg: fmt.Sprintf("%s: cannot read decks: %v", filepath.Base(path), derr)}
		}
		for rows.Next() {
			var id int64
			var name string
			if serr := rows.Scan(&id, &name); serr == nil {
				decks[id] = name
			}
		}
		_ = rows.Err()
		_ = rows.Close()
	} else {
		var payload string
		if qerr := db.QueryRow("SELECT decks FROM col LIMIT 1").Scan(&payload); qerr == nil && payload != "" {
			var rawDecks map[string]map[string]any
			if jerr := json.Unmarshal([]byte(payload), &rawDecks); jerr == nil {
				for k, v := range rawDecks {
					var id int64
					if _, perr := fmt.Sscan(k, &id); perr == nil {
						name, _ := v["name"].(string)
						decks[id] = name
					}
				}
			}
		}
	}

	rows, err := db.Query("SELECT n.flds, c.did FROM notes n JOIN cards c ON c.nid = n.id")
	if err != nil {
		return nil, &ApkgError{Msg: fmt.Sprintf("%s: cannot read notes: %v", filepath.Base(path), err)}
	}
	defer rows.Close()
	var notes []ApkgNote
	for rows.Next() {
		var flds string
		var did int64
		if serr := rows.Scan(&flds, &did); serr != nil {
			return nil, serr
		}
		fields := strings.Split(flds, "\x1f")
		headword := FieldToText(fields[0])
		back := ""
		if len(fields) > 1 {
			back = fields[1]
		}
		deckName := decks[did]
		var segments []string
		for _, seg := range strings.Split(deckName, "\x1f") {
			if seg != "" && seg != "Default" {
				segments = append(segments, seg)
			}
		}
		if headword != "" {
			notes = append(notes, ApkgNote{Headword: headword, BackHTML: back, DeckSegments: segments})
		}
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	return notes, nil
}

const schema11DDL = `
CREATE TABLE col (
    id INTEGER PRIMARY KEY, crt INTEGER NOT NULL, mod INTEGER NOT NULL,
    scm INTEGER NOT NULL, ver INTEGER NOT NULL, dty INTEGER NOT NULL,
    usn INTEGER NOT NULL, ls INTEGER NOT NULL, conf TEXT NOT NULL,
    models TEXT NOT NULL, decks TEXT NOT NULL, dconf TEXT NOT NULL, tags TEXT NOT NULL
);
CREATE TABLE notes (
    id INTEGER PRIMARY KEY, guid TEXT NOT NULL, mid INTEGER NOT NULL,
    mod INTEGER NOT NULL, usn INTEGER NOT NULL, tags TEXT NOT NULL,
    flds TEXT NOT NULL, sfld TEXT NOT NULL, csum INTEGER NOT NULL,
    flags INTEGER NOT NULL, data TEXT NOT NULL
);
CREATE TABLE cards (
    id INTEGER PRIMARY KEY, nid INTEGER NOT NULL, did INTEGER NOT NULL,
    ord INTEGER NOT NULL, mod INTEGER NOT NULL, usn INTEGER NOT NULL,
    type INTEGER NOT NULL, queue INTEGER NOT NULL, due INTEGER NOT NULL,
    ivl INTEGER NOT NULL, factor INTEGER NOT NULL, reps INTEGER NOT NULL,
    lapses INTEGER NOT NULL, left INTEGER NOT NULL, odue INTEGER NOT NULL,
    odid INTEGER NOT NULL, flags INTEGER NOT NULL, data TEXT NOT NULL
);
CREATE TABLE revlog (
    id INTEGER PRIMARY KEY, cid INTEGER NOT NULL, usn INTEGER NOT NULL,
    ease INTEGER NOT NULL, ivl INTEGER NOT NULL, lastIvl INTEGER NOT NULL,
    factor INTEGER NOT NULL, time INTEGER NOT NULL, type INTEGER NOT NULL
);
CREATE TABLE graves (usn INTEGER NOT NULL, oid INTEGER NOT NULL, type INTEGER NOT NULL);
`

func deckEntry(deckID int64, name string, stamp int64) map[string]any {
	return map[string]any{
		"id": deckID, "mod": stamp / 1000, "name": name, "usn": -1,
		"lrnToday": []int{0, 0}, "revToday": []int{0, 0}, "newToday": []int{0, 0},
		"timeToday": []int{0, 0}, "collapsed": false, "browserCollapsed": false,
		"desc": "", "dyn": 0, "conf": 1,
	}
}

func basicModel(modelID int64) map[string]any {
	return map[string]any{
		fmt.Sprint(modelID): map[string]any{
			"id": modelID, "name": "Basic", "type": 0, "mod": 0, "usn": -1,
			"sortf": 0, "did": nil,
			"flds": []any{
				map[string]any{"name": "Front", "ord": 0, "sticky": false, "rtl": false, "font": "Arial", "size": 20},
				map[string]any{"name": "Back", "ord": 1, "sticky": false, "rtl": false, "font": "Arial", "size": 20},
			},
			"tmpls": []any{
				map[string]any{
					"name": "Card 1", "ord": 0, "qfmt": "{{Front}}",
					"afmt":  "{{FrontSide}}\n\n<hr id=answer>\n\n{{Back}}",
					"bqfmt": "", "bafmt": "", "did": nil, "bfont": "", "bsize": 0,
				},
			},
			"css": ".card {\n  font-family: arial;\n  text-align: center;\n}\n",
		},
	}
}

func guidFor(headword string, index int) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("%s#%d", headword, index)))
	return hex.EncodeToString(sum[:])[:10]
}

// WriteApkg builds a legacy-shape apkg (meta v2 + collection.anki21 + media).
func WriteApkg(rows []ApkgExportRow) ([]byte, error) {
	return WriteApkgAt(rows, 0)
}

// WriteApkgAt builds an apkg with an explicit timestamp (tests determinism).
func WriteApkgAt(rows []ApkgExportRow, nowMs int64) ([]byte, error) {
	stamp := nowMs
	if stamp == 0 {
		stamp = time.Now().UnixMilli()
	}
	tmp, err := os.CreateTemp("", "vocabloom-anki-out-*.db")
	if err != nil {
		return nil, err
	}
	tmpPath := tmp.Name()
	if err := tmp.Close(); err != nil {
		_ = os.Remove(tmpPath)
		return nil, err
	}
	defer os.Remove(tmpPath)

	db, err := sql.Open("sqlite", tmpPath)
	if err != nil {
		return nil, err
	}
	if _, err := db.Exec(schema11DDL); err != nil {
		_ = db.Close()
		return nil, err
	}

	deckIDs := map[string]int64{}
	decksJSON := map[string]any{"1": deckEntry(1, "Default", stamp)}
	var nextDeckID int64 = 2
	for _, row := range rows {
		if len(row.DeckSegments) == 0 {
			continue
		}
		key := strings.Join(row.DeckSegments, "\x1f")
		if _, ok := deckIDs[key]; ok {
			continue
		}
		deckIDs[key] = nextDeckID
		decksJSON[fmt.Sprint(nextDeckID)] = deckEntry(nextDeckID, key, stamp)
		nextDeckID++
	}
	modelID := stamp + 1
	modelJSON, _ := json.Marshal(basicModel(modelID))
	decksBytes, _ := json.Marshal(decksJSON)
	if _, err := db.Exec(
		`INSERT INTO col (id, crt, mod, scm, ver, dty, usn, ls, conf, models, decks, dconf, tags)
		 VALUES (1, ?, ?, ?, 11, 0, -1, 0, '{}', ?, ?, '{}', '{}')`,
		stamp/1000, stamp, stamp, string(modelJSON), string(decksBytes),
	); err != nil {
		_ = db.Close()
		return nil, err
	}

	noteIDs := make([]int64, len(rows))
	for index, row := range rows {
		noteID := stamp + 10 + int64(index)*2
		noteIDs[index] = noteID
		if _, err := db.Exec(
			`INSERT INTO notes (id, guid, mid, mod, usn, tags, flds, sfld, csum, flags, data)
			 VALUES (?, ?, ?, ?, -1, '', ?, ?, 0, 0, '')`,
			noteID, guidFor(row.Headword, index), modelID, stamp,
			row.Headword+"\x1f"+row.BackHTML, row.Headword,
		); err != nil {
			_ = db.Close()
			return nil, err
		}
	}
	for index, row := range rows {
		dID := int64(1)
		if len(row.DeckSegments) > 0 {
			if id, ok := deckIDs[strings.Join(row.DeckSegments, "\x1f")]; ok {
				dID = id
			}
		}
		if _, err := db.Exec(
			`INSERT INTO cards (id, nid, did, ord, mod, usn, type, queue, due, ivl, factor, reps, lapses, left, odue, odid, flags, data)
			 VALUES (?, ?, ?, 0, ?, -1, 0, 0, ?, 0, 0, 0, 0, 0, 0, 0, 0, '{}')`,
			stamp+20+int64(index)*2, noteIDs[index], dID, stamp, stamp,
		); err != nil {
			_ = db.Close()
			return nil, err
		}
	}
	if err := db.Close(); err != nil {
		return nil, err
	}
	collectionBytes, err := os.ReadFile(tmpPath)
	if err != nil {
		return nil, err
	}

	var buf bytes.Buffer
	zw := zip.NewWriter(&buf)
	writeMember := func(name string, data []byte) error {
		w, werr := zw.Create(name)
		if werr != nil {
			return werr
		}
		_, werr = w.Write(data)
		return werr
	}
	if err := writeMember("meta", legacyMeta); err != nil {
		return nil, err
	}
	if err := writeMember("collection.anki21", collectionBytes); err != nil {
		return nil, err
	}
	if err := writeMember("media", mediaEmpty); err != nil {
		return nil, err
	}
	if err := zw.Close(); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}
