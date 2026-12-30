// Command buildlexicon builds the lexical pack database from the pinned CC-CEDICT
// and ECDICT sources (plan §7/§12). This is the Go port of scripts/build_lexicon.py.
//
// Usage (from the repo root):
//
//	go run ./cmd/buildlexicon
//	go run ./cmd/buildlexicon --out data/lexicon.sqlite
package main

import (
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"

	"golang.org/x/text/unicode/norm"

	"github.com/bf39l/vocabloom/go/internal/adapters/lexicon"
	"github.com/bf39l/vocabloom/go/internal/adapters/sqlite"
)

// Pinned source hashes — mirror of the table in docs/data-licenses.md
// (retrieved 2026-12-25). The build FAILS on mismatch; never edit these to
// accommodate a changed download without re-verifying rights.
const (
	ccCedictPath = "data/cc-cedict/cedict_1_0_ts_utf-8_mdbg.txt"
	ecdictPath   = "data/ecdict/ecdict.csv"
	ccCedictSHA  = "0c4bfe13d02e4f0583c56eb8abd196246ffc61a0cbde54a18ad47b813e4c17e8"
	ecdictSHA    = "d1ecbdf9ee2b920afb6f430ca6b6bb9f559588cf0dff86e04bd255f9390843cc"
)

const insertBatch = 10_000

// BuildStats mirrors scripts/build_lexicon.py's BuildStats (asdict JSON keys).
type BuildStats struct {
	CCEDICTParsed       int     `json:"cc_cedict_parsed"`
	CCEDICTRejected     int     `json:"cc_cedict_rejected"`
	ECDICTParsed        int     `json:"ecdict_parsed"`
	ECDICTRejected      int     `json:"ecdict_rejected"`
	InflectionsImported int     `json:"inflections_imported"`
	VariantsImported    int     `json:"variants_imported"`
	ElapsedSeconds      float64 `json:"elapsed_seconds"`
}

// entryInsertSQL matches the schema column order (11 columns).
const entryInsertSQL = `INSERT INTO entries
	(entry_id, headword, language, source_id, part_of_speech, definition_en, meaning_zh, ipa, pinyin, headword_fold, meta_json)
	VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`

func main() {
	outFlag := flag.String("out", "data/lexicon.sqlite", "output SQLite path")
	statsOutFlag := flag.String("stats-out", "", "write build stats JSON here (default: <out>.stats.json)")
	flag.Parse()

	started := time.Now()
	stats := BuildStats{}

	if err := verifySource(sourcePath(ccCedictPath), ccCedictSHA); err != nil {
		fatalf("%v", err)
	}
	if err := verifySource(sourcePath(ecdictPath), ecdictSHA); err != nil {
		fatalf("%v", err)
	}

	if err := os.MkdirAll(filepath.Dir(*outFlag), 0o755); err != nil {
		fatalf("create out dir: %v", err)
	}
	_ = os.Remove(*outFlag) // dev builds are replaced wholesale

	db, err := sqlite.Connect(*outFlag, false)
	if err != nil {
		fatalf("open out db: %v", err)
	}
	defer db.Close()

	if err := lexicon.ApplyLexiconMigrations(db); err != nil {
		fatalf("apply migrations: %v", err)
	}
	version, _ := sqlite.CurrentVersion(db)
	fmt.Printf("[build] schema version %d\n", version)

	// -- CC-CEDICT (Chinese headwords; canonical form = simplified) ---------
	ccFile, err := os.Open(sourcePath(ccCedictPath)) //nolint:gosec
	if err != nil {
		fatalf("open cc-cedict: %v", err)
	}
	ccRecords, ccReport := lexicon.ParseCCEDICT(ccFile)
	_ = ccFile.Close()
	stats.CCEDICTParsed = ccReport.Parsed
	stats.CCEDICTRejected = ccReport.Rejected

	var entryRows [][]any
	var variantRows [][3]string
	for _, rec := range ccRecords {
		headword := normalizeHeadword(rec.HeadwordSimplified)
		traditional := normalizeHeadword(rec.HeadwordTraditional)
		entryID := fmt.Sprintf("cc-cedict:%d", rec.LineNo)
		defJSON, _ := json.Marshal(map[string]any{"definitions": rec.Definitions})
		definitions := strings.Join(rec.Definitions, "; ")
		entryRows = append(entryRows, []any{
			entryID, headword, "zh-Hans", "cc-cedict", nil,
			orNil(definitions), nil, nil, rec.Pinyin, lexicon.FoldKey(headword), string(defJSON),
		})
		if traditional != headword {
			variantRows = append(variantRows, [3]string{lexicon.FoldKey(traditional), "zh-Hans", entryID})
		}
	}
	insertEntryBatches(db, entryRows, "cc-cedict")
	for _, batch := range chunkVariants(variantRows) {
		if err := withTx(db, func(tx *sql.Tx) error {
			for _, v := range batch {
				if _, err := tx.Exec("INSERT OR IGNORE INTO headword_variants (variant, language, entry_id) VALUES (?, ?, ?)", v[0], v[1], v[2]); err != nil {
					return err
				}
			}
			return nil
		}); err != nil {
			fatalf("insert variants: %v", err)
		}
	}
	stats.VariantsImported += len(variantRows)

	// -- ECDICT (English headwords → Chinese translations) ------------------
	ecFile, err := os.Open(sourcePath(ecdictPath)) //nolint:gosec
	if err != nil {
		fatalf("open ecdict: %v", err)
	}
	ecRecords, ecReport, err := lexicon.ImportECDICT(ecFile)
	_ = ecFile.Close()
	if err != nil {
		fatalf("import ecdict: %v", err)
	}
	stats.ECDICTParsed = ecReport.Parsed
	stats.ECDICTRejected = ecReport.Rejected

	entryRows = nil
	var inflectionRows [][4]string
	for _, rec := range ecRecords {
		headword := normalizeHeadword(rec.Word)
		entryID := fmt.Sprintf("ecdict:%d", rec.RowNo)
		extras := map[string]any{}
		for k, v := range rec.Extras {
			extras[k] = v
		}
		if lemma := lexicon.ExtractLemma(rec.ExchangeRaw); lemma != nil {
			extras["lemma"] = *lemma
		}
		var meta *string
		if len(extras) > 0 {
			b, _ := json.Marshal(extras)
			s := string(b)
			meta = &s
		}
		var meaningZh *string
		if len(rec.MeaningZh) > 0 {
			s := strings.Join(rec.MeaningZh, "\n")
			meaningZh = &s
		}
		entryRows = append(entryRows, []any{
			entryID, headword, "en", "ecdict", rec.PartOfSpeech,
			rec.DefinitionEn, meaningZh, rec.Phonetic, nil, lexicon.FoldKey(headword), meta,
		})
		for _, pair := range lexicon.ParseExchange(rec.ExchangeRaw) {
			if lexicon.EXCHANGE_INFLECTION_CODES[pair[0]] {
				inflectionRows = append(inflectionRows, [4]string{headword, "en", lexicon.FoldKey(pair[1]), pair[0]})
			}
		}
	}
	insertEntryBatches(db, entryRows, "ecdict")
	for _, batch := range chunkInflections(inflectionRows) {
		if err := withTx(db, func(tx *sql.Tx) error {
			for _, v := range batch {
				if _, err := tx.Exec("INSERT INTO inflections (lemma, language, inflected_form, kind) VALUES (?, ?, ?, ?)", v[0], v[1], v[2], v[3]); err != nil {
					return err
				}
			}
			return nil
		}); err != nil {
			fatalf("insert inflections: %v", err)
		}
	}
	stats.InflectionsImported += len(inflectionRows)

	// -- provenance stamp ---------------------------------------------------
	if err := stampMetadata(db, ccCedictSHA, ecdictSHA); err != nil {
		fatalf("stamp metadata: %v", err)
	}

	var total int
	if err := db.QueryRow("SELECT COUNT(*) AS n FROM entries").Scan(&total); err != nil {
		fatalf("count entries: %v", err)
	}
	fmt.Printf("[build] total entries: %d\n", total)

	stats.ElapsedSeconds = round2(time.Since(started).Seconds())

	statsOut := *statsOutFlag
	if statsOut == "" {
		statsOut = strings.TrimSuffix(*outFlag, filepath.Ext(*outFlag)) + ".stats.json"
	}
	b, err := json.MarshalIndent(stats, "", "  ")
	if err != nil {
		fatalf("marshal stats: %v", err)
	}
	if err := os.WriteFile(statsOut, b, 0o644); err != nil { //nolint:gosec
		fatalf("write stats: %v", err)
	}

	fmt.Printf("[done] cc-cedict %d parsed / %d rejected; ecdict %d parsed / %d rejected; %d inflections, %d variants; %.2fs → %s\n",
		stats.CCEDICTParsed, stats.CCEDICTRejected, stats.ECDICTParsed, stats.ECDICTRejected,
		stats.InflectionsImported, stats.VariantsImported, stats.ElapsedSeconds, *outFlag)
}

func fatalf(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "[fail] "+format+"\n", args...)
	os.Exit(1)
}

// repoRoot resolves the repository root (the parent of the Go module directory),
// so the pinned data/ paths work regardless of whether the CLI is run from the
// repo root or from go/. Falls back to the current directory.
func repoRoot() string {
	dir, err := os.Getwd()
	if err != nil {
		return "."
	}
	for {
		if _, err := os.Stat(filepath.Join(dir, "go.mod")); err == nil {
			return filepath.Dir(dir)
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			return "."
		}
		dir = parent
	}
}

func sourcePath(rel string) string {
	return filepath.Join(repoRoot(), rel)
}

// normalizeHeadword trims whitespace and applies Unicode NFC (the canonical
// stored/display form — Python normalize_headword).
func normalizeHeadword(raw string) string {
	return strings.TrimSpace(norm.NFC.String(raw))
}

func orNil(s string) *string {
	if s == "" {
		return nil
	}
	return &s
}

func round2(f float64) float64 {
	return float64(int(f*100+0.5)) / 100
}

func verifySource(path, expected string) error {
	f, err := os.Open(path) //nolint:gosec // pinned source path from build config
	if err != nil {
		return fmt.Errorf("pinned source missing: %s — run the download step first (see docs/data-licenses.md for URLs)", path)
	}
	defer f.Close()
	digest := sha256.New()
	if _, err := io.Copy(digest, f); err != nil {
		return fmt.Errorf("hash %s: %w", path, err)
	}
	actual := hex.EncodeToString(digest.Sum(nil))
	if actual != expected {
		return fmt.Errorf("%s: SHA-256 mismatch (got %s, expected %s)", filepath.Base(path), actual, expected)
	}
	return nil
}

func insertEntryBatches(db *sql.DB, rows [][]any, label string) {
	for i := 0; i < len(rows); i += insertBatch {
		end := i + insertBatch
		if end > len(rows) {
			end = len(rows)
		}
		batch := rows[i:end]
		if err := withTx(db, func(tx *sql.Tx) error {
			stmt, err := tx.Prepare(entryInsertSQL)
			if err != nil {
				return err
			}
			defer stmt.Close()
			for _, row := range batch {
				if _, err := stmt.Exec(row...); err != nil {
					return err
				}
			}
			return nil
		}); err != nil {
			fatalf("insert %s: %v", label, err)
		}
		fmt.Printf("[build] %s: inserted %d entries\n", label, len(batch))
	}
}

func chunkVariants(rows [][3]string) [][][3]string {
	var out [][][3]string
	for i := 0; i < len(rows); i += insertBatch {
		end := i + insertBatch
		if end > len(rows) {
			end = len(rows)
		}
		out = append(out, rows[i:end])
	}
	return out
}

func chunkInflections(rows [][4]string) [][][4]string {
	var out [][][4]string
	for i := 0; i < len(rows); i += insertBatch {
		end := i + insertBatch
		if end > len(rows) {
			end = len(rows)
		}
		out = append(out, rows[i:end])
	}
	return out
}

func withTx(db *sql.DB, fn func(tx *sql.Tx) error) error {
	tx, err := db.Begin()
	if err != nil {
		return err
	}
	if err := fn(tx); err != nil {
		_ = tx.Rollback()
		return err
	}
	return tx.Commit()
}

// stampMetadata records provenance in pack_metadata (lexicon migration 002).
// dataset_version combines the build date with source-checksum prefixes so a
// rebuilt pack from different sources invalidates §12 caches.
func stampMetadata(db *sql.DB, ccSHA, ecSHA string) error {
	now := time.Now().UTC()
	ccPart := prefix(ccSHA)
	ecPart := prefix(ecSHA)
	rows := [][2]string{
		{"dataset_version", fmt.Sprintf("%s-cc%s-ec%s", now.Format("20060102"), ccPart, ecPart)},
		{"built_at_utc", now.Format("2006-01-02T15:04:05Z")},
		{"cc_cedict_sha256", ccSHA},
		{"ecdict_sha256", ecSHA},
	}
	return withTx(db, func(tx *sql.Tx) error {
		for _, row := range rows {
			if _, err := tx.Exec("INSERT OR REPLACE INTO pack_metadata (key, value) VALUES (?, ?)", row[0], row[1]); err != nil {
				return err
			}
		}
		return nil
	})
}

func prefix(sha string) string {
	if sha == "" {
		return "unpinned"
	}
	if len(sha) > 8 {
		return sha[:8]
	}
	return sha
}
