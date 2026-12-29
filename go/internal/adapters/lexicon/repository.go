// Package lexicon provides read-only access to the built lexical pack (plan §7/§12):
// a fresh read-only connection per query keeps threads isolated without locks;
// lookup order is exact case-preserving headword, then folded key and registered
// variants. The split indexed queries replace the former single OR/EXISTS statement
// that made SQLite full-scan every entry (measured 215 ms/query on the 896k pack).
package lexicon

import (
	"context"
	"database/sql"
	"embed"
	"fmt"
	"os"
	"sort"
	"strings"

	"golang.org/x/text/unicode/norm"

	"github.com/bf39l/vocabloom/go/internal/adapters/sqlite"
	"github.com/bf39l/vocabloom/go/internal/domain"
)

//go:embed migrations/*.sql
var lexiconMigrations embed.FS

// FoldKey is the normalized lookup key: NFC + trim + casefold (plan §7). Go's
// strings.ToLower performs simple folding; full Unicode casefold differs only for
// exotic characters absent from dictionary headwords.
func FoldKey(word string) string {
	return strings.ToLower(strings.TrimSpace(norm.NFC.String(word)))
}

const entryColumns = `e.entry_id, e.headword, e.language, e.source_id, e.part_of_speech,
       e.definition_en, e.meaning_zh, e.ipa, e.pinyin`

var (
	exactSQL   = fmt.Sprintf("SELECT %s FROM entries AS e WHERE e.language = ? AND e.headword = ?", entryColumns)
	foldSQL    = fmt.Sprintf("SELECT %s FROM entries AS e WHERE e.language = ? AND e.headword_fold = ?", entryColumns)
	variantSQL = fmt.Sprintf(`SELECT %s FROM entries AS e JOIN headword_variants AS v ON v.entry_id = e.entry_id WHERE v.language = ? AND v.variant = ? AND e.language = v.language`, entryColumns)
	lemmaSQL   = `SELECT i.lemma FROM inflections AS i WHERE i.language = ? AND i.inflected_form = ? ORDER BY i.lemma LIMIT 1`
)

// fallbackLanguages: traditional-character input resolves through simplified
// storage — the pack stores every Chinese entry under zh-Hans (measured on the
// pinned pack), and CC-CEDICT treats T/S as equivalent headword forms.
var fallbackLanguages = map[domain.Language][]domain.Language{
	domain.ZH_HANT: {domain.ZH_HANT, domain.ZH_HANS},
}

// Repository is the production LexiconRepository over a versioned pack database.
type Repository struct {
	dbPath string
}

func NewRepository(dbPath string) *Repository { return &Repository{dbPath: dbPath} }

func (r *Repository) connect() (*sql.DB, error) {
	return sqlite.Connect(r.dbPath, true) // read-only: pack is immutable (§12)
}

// LookupExact resolves a term through the fallback language chain and the three
// indexed branches, deduping by entry_id and ordering by (source_id, entry_id).
func (r *Repository) LookupExact(_ context.Context, term string, language domain.Language) ([]domain.LexicalEntry, error) {
	folded := FoldKey(term)
	conn, err := r.connect()
	if err != nil {
		return nil, err
	}
	defer conn.Close()

	type row struct {
		entryID   string
		sourceID  string
		headword  string
		language  string
		pos       sql.NullString
		defEn     sql.NullString
		meaningZh sql.NullString
		ipa       sql.NullString
		pinyin    sql.NullString
	}
	merged := map[string]row{}

	scan := func(query string, args ...any) error {
		rows, err := conn.Query(query, args...)
		if err != nil {
			return err
		}
		defer rows.Close()
		for rows.Next() {
			var rec row
			if err := rows.Scan(&rec.entryID, &rec.headword, &rec.language, &rec.sourceID,
				&rec.pos, &rec.defEn, &rec.meaningZh, &rec.ipa, &rec.pinyin); err != nil {
				return err
			}
			if _, exists := merged[rec.entryID]; !exists {
				merged[rec.entryID] = rec // first occurrence wins; ordering matches the old ORDER BY
			}
		}
		return rows.Err()
	}

	langs := fallbackLanguages[language]
	if langs == nil {
		langs = []domain.Language{language}
	}
	for _, lang := range langs {
		for _, branch := range []struct {
			query string
			args  []any
		}{
			{exactSQL, []any{string(lang), term}},
			{foldSQL, []any{string(lang), folded}},
			{variantSQL, []any{string(lang), folded}},
		} {
			if err := scan(branch.query, branch.args...); err != nil {
				return nil, err
			}
		}
	}

	keys := make([]string, 0, len(merged))
	for k := range merged {
		keys = append(keys, k)
	}
	sort.Slice(keys, func(i, j int) bool {
		a, b := merged[keys[i]], merged[keys[j]]
		if a.sourceID != b.sourceID {
			return a.sourceID < b.sourceID
		}
		return a.entryID < b.entryID
	})

	out := make([]domain.LexicalEntry, 0, len(keys))
	for _, k := range keys {
		rec := merged[k]
		entry := domain.LexicalEntry{
			EntryID: rec.entryID, Headword: rec.headword, Language: domain.Language(rec.language), SourceID: rec.sourceID,
		}
		if rec.pos.Valid {
			s := rec.pos.String
			entry.PartOfSpeech = &s
		}
		if rec.defEn.Valid {
			s := rec.defEn.String
			entry.DefinitionEn = &s
		}
		if rec.meaningZh.Valid && rec.meaningZh.String != "" {
			for _, part := range strings.Split(rec.meaningZh.String, "\n") {
				if strings.TrimSpace(part) != "" {
					entry.MeaningZh = append(entry.MeaningZh, part)
				}
			}
		}
		if rec.ipa.Valid {
			s := rec.ipa.String
			entry.IPA = &s
		}
		if rec.pinyin.Valid {
			s := rec.pinyin.String
			entry.Pinyin = &s
		}
		out = append(out, entry)
	}
	return out, nil
}

// LookupLemmaFor returns the lemma for an inflected English form when known (plan §7).
func (r *Repository) LookupLemmaFor(_ context.Context, form string, language domain.Language) (*string, error) {
	conn, err := r.connect()
	if err != nil {
		return nil, err
	}
	defer conn.Close()
	var lemma string
	err = conn.QueryRow(lemmaSQL, string(language), FoldKey(form)).Scan(&lemma)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &lemma, nil
}

// ReadPackMetadata returns all pack_metadata rows; {} when absent or pre-M3.
func ReadPackMetadata(packPath string) (map[string]string, error) {
	if _, err := os.Stat(packPath); err != nil {
		return map[string]string{}, nil // missing file degrades honestly
	}
	conn, err := sqlite.Connect(packPath, true)
	if err != nil {
		return map[string]string{}, nil
	}
	defer conn.Close()
	rows, err := conn.Query("SELECT key, value FROM pack_metadata")
	if err != nil {
		return map[string]string{}, nil // pre-M3 pack without the metadata table
	}
	defer rows.Close()
	out := map[string]string{}
	for rows.Next() {
		var k, v string
		if err := rows.Scan(&k, &v); err != nil {
			return nil, err
		}
		out[k] = v
	}
	return out, rows.Err()
}

// ReadDatasetVersion returns the stamped dataset version, or nil for pre-M3 packs.
func ReadDatasetVersion(packPath string) (*string, error) {
	if _, err := os.Stat(packPath); err != nil {
		return nil, nil
	}
	conn, err := sqlite.Connect(packPath, true)
	if err != nil {
		return nil, nil
	}
	defer conn.Close()
	var value string
	err = conn.QueryRow("SELECT value FROM pack_metadata WHERE key = 'dataset_version'").Scan(&value)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, nil // pre-M3 pack without the metadata table
	}
	return &value, nil
}

// ApplyLexiconMigrations builds a fresh pack schema (used by tests and any future
// Go-side pack builder); production packs are built by scripts/build_lexicon.py.
func ApplyLexiconMigrations(db *sql.DB) error {
	migrations, err := sqlite.LoadMigrations(lexiconMigrations, "migrations")
	if err != nil {
		return err
	}
	_, err = sqlite.ApplyMigrations(db, migrations)
	return err
}
