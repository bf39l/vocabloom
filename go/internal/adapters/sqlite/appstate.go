package sqlite

import (
	"context"
	"database/sql"
	"embed"
	"fmt"
	"strings"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

//go:embed migrations/*.sql
var appMigrations embed.FS

// HistoryCapPerKind bounds the expendable activity log (ADR-0003).
const HistoryCapPerKind = 200

// AppStateRepository is typed access to app.sqlite (settings/history/favourites/
// caches/audio). Connections are opened per operation so threads never share one;
// every write is a short transaction (§12 rules encoded here: only completed
// successful results reach history/caches, the storage toggle lives inside).
type AppStateRepository struct {
	path string
	db   *sql.DB
}

// NewAppStateRepository opens (creating parents as needed) and migrates app.sqlite.
func NewAppStateRepository(path string) (*AppStateRepository, error) {
	db, err := Connect(path, false)
	if err != nil {
		return nil, err
	}
	migrations, err := LoadMigrations(appMigrations, "migrations")
	if err != nil {
		db.Close()
		return nil, err
	}
	if _, err := ApplyMigrations(db, migrations); err != nil {
		db.Close()
		return nil, err
	}
	return &AppStateRepository{path: path, db: db}, nil
}

// Close releases the underlying handle.
func (r *AppStateRepository) Close() error { return r.db.Close() }

// DB exposes the handle for inspection seams (tests asserting secret isolation);
// production code paths go through the typed methods only.
func (r *AppStateRepository) DB() *sql.DB { return r.db }

func nowUTC() string { return time.Now().UTC().Format("2006-01-02T15:04:05Z") }

// likePattern escapes LIKE wildcards so user search text stays literal (ADR-0003).
func likePattern(needle string) string {
	escaped := strings.NewReplacer(`\`, `\\`, `%`, `\%`, `_`, `\_`).Replace(needle)
	return "%" + escaped + "%"
}

// -- settings -------------------------------------------------------------------

func (r *AppStateRepository) GetSetting(key, def string) (string, error) {
	var value string
	err := r.db.QueryRow("SELECT value FROM settings WHERE key = ?", key).Scan(&value)
	if err == sql.ErrNoRows {
		return def, nil
	}
	if err != nil {
		return "", err
	}
	return value, nil
}

func (r *AppStateRepository) SetSetting(key, value string) error {
	_, err := r.db.Exec(
		"INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
		key, value,
	)
	return err
}

// HistoryEnabled is the §12 user control; enabled by default.
func (r *AppStateRepository) HistoryEnabled() (bool, error) {
	v, err := r.GetSetting("history_enabled", "1")
	if err != nil {
		return false, err
	}
	return v == "1", nil
}

// -- history --------------------------------------------------------------------

// RecordHistory stores one COMPLETED result; no-op when history is disabled (§12).
func (r *AppStateRepository) RecordHistory(_ context.Context, rec domain.HistoryRecord) error {
	enabled, err := r.HistoryEnabled()
	if err != nil || !enabled {
		return err
	}
	tx, err := r.db.Begin()
	if err != nil {
		return err
	}
	defer tx.Rollback() //nolint:errcheck // no-op after commit
	if _, err := tx.Exec(
		`INSERT INTO history (query, title, source_language, target_language, kind, status, result_json, created_at_utc)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
		rec.Query, rec.Title, string(rec.SourceLanguage), string(rec.TargetLanguage),
		rec.Kind, string(rec.Status), rec.ResultJSON, nowUTC(),
	); err != nil {
		return err
	}
	if _, err := tx.Exec(
		"DELETE FROM history WHERE kind = ? AND id NOT IN (SELECT id FROM history WHERE kind = ? ORDER BY id DESC LIMIT ?)",
		rec.Kind, rec.Kind, HistoryCapPerKind,
	); err != nil {
		return err
	}
	return tx.Commit()
}

// ListHistory returns newest-first rows with optional kind filter and literal
// substring search over query/title.
func (r *AppStateRepository) ListHistory(limit int, kind *string, queryContains string) ([]domain.HistoryItem, error) {
	sb := strings.Builder{}
	sb.WriteString("SELECT id, query, title, source_language, target_language, kind, status, result_json, created_at_utc FROM history")
	var args []any
	var clauses []string
	if kind != nil {
		clauses = append(clauses, "kind = ?")
		args = append(args, *kind)
	}
	needle := strings.TrimSpace(queryContains)
	if needle != "" {
		clauses = append(clauses, `(query LIKE ? ESCAPE '\' OR title LIKE ? ESCAPE '\')`)
		pattern := likePattern(needle)
		args = append(args, pattern, pattern)
	}
	if len(clauses) > 0 {
		sb.WriteString(" WHERE " + strings.Join(clauses, " AND "))
	}
	sb.WriteString(" ORDER BY created_at_utc DESC, id DESC LIMIT ?")
	args = append(args, limit)

	rows, err := r.db.Query(sb.String(), args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []domain.HistoryItem{}
	for rows.Next() {
		var item domain.HistoryItem
		if err := rows.Scan(&item.ID, &item.Query, &item.Title, &item.SourceLanguage, &item.TargetLanguage,
			&item.Kind, &item.Status, &item.ResultJSON, &item.CreatedAtUTC); err != nil {
			return nil, err
		}
		out = append(out, item)
	}
	return out, rows.Err()
}

func (r *AppStateRepository) DeleteHistoryItem(id int) error {
	_, err := r.db.Exec("DELETE FROM history WHERE id = ?", id)
	return err
}

// ClearHistory clears all history or only one kind.
func (r *AppStateRepository) ClearHistory(kind *string) error {
	if kind == nil {
		_, err := r.db.Exec("DELETE FROM history")
		return err
	}
	_, err := r.db.Exec("DELETE FROM history WHERE kind = ?", *kind)
	return err
}

// -- caches ---------------------------------------------------------------------

func (r *AppStateRepository) GetCachedLookup(_ context.Context, key string) (string, bool, error) {
	var value string
	err := r.db.QueryRow("SELECT result_json FROM lookup_cache WHERE cache_key = ?", key).Scan(&value)
	if err == sql.ErrNoRows {
		return "", false, nil
	}
	if err != nil {
		return "", false, err
	}
	return value, true, nil
}

func (r *AppStateRepository) CacheLookup(_ context.Context, key, resultJSON string, kind domain.CacheKind) error {
	_, err := r.db.Exec(
		"INSERT OR REPLACE INTO lookup_cache (cache_key, result_json, kind, created_at_utc) VALUES (?, ?, ?, ?)",
		key, resultJSON, string(kind), nowUTC(),
	)
	return err
}

func (r *AppStateRepository) GetCachedTranslation(_ context.Context, key string) (string, bool, error) {
	var value string
	err := r.db.QueryRow("SELECT result_json FROM translation_cache WHERE cache_key = ?", key).Scan(&value)
	if err == sql.ErrNoRows {
		return "", false, nil
	}
	if err != nil {
		return "", false, err
	}
	return value, true, nil
}

func (r *AppStateRepository) CacheTranslation(_ context.Context, key, resultJSON string) error {
	_, err := r.db.Exec(
		"INSERT OR REPLACE INTO translation_cache (cache_key, result_json, created_at_utc) VALUES (?, ?, ?)",
		key, resultJSON, nowUTC(),
	)
	return err
}

func (r *AppStateRepository) GetCachedRewrite(_ context.Context, key string) (string, bool, error) {
	var value string
	err := r.db.QueryRow("SELECT result_json FROM rewrite_cache WHERE cache_key = ?", key).Scan(&value)
	if err == sql.ErrNoRows {
		return "", false, nil
	}
	if err != nil {
		return "", false, err
	}
	return value, true, nil
}

func (r *AppStateRepository) CacheRewrite(_ context.Context, key, resultJSON string) error {
	_, err := r.db.Exec(
		"INSERT OR REPLACE INTO rewrite_cache (cache_key, result_json, created_at_utc) VALUES (?, ?, ?)",
		key, resultJSON, nowUTC(),
	)
	return err
}

// -- web evidence cache (§8/§12 TTL semantics) -----------------------------------

func (r *AppStateRepository) GetCachedEvidence(_ context.Context, key string) (*domain.CachedEvidence, bool, error) {
	var (
		row      domain.CachedEvidence
		expires  string
		evidence sql.NullString
	)
	err := r.db.QueryRow(
		"SELECT source_id, term, language, status, evidence_json, expires_at_utc FROM web_cache WHERE cache_key = ?",
		key,
	).Scan(&row.SourceID, &row.Term, &row.Language, &row.Status, &evidence, &expires)
	if err == sql.ErrNoRows {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	// ISO-8601 UTC compares lexicographically = chronologically.
	if expires <= nowUTC() {
		return nil, false, nil // expired reads as absent (§12)
	}
	if evidence.Valid {
		s := evidence.String
		row.EvidenceJSON = &s
	}
	return &row, true, nil
}

func (r *AppStateRepository) PutCachedEvidence(_ context.Context, key, sourceID, term string, language domain.Language, status string, evidenceJSON *string, ttlSeconds float64) error {
	expires := time.Now().UTC().Add(time.Duration(ttlSeconds * float64(time.Second))).Format("2006-01-02T15:04:05Z")
	_, err := r.db.Exec(
		`INSERT OR REPLACE INTO web_cache (cache_key, source_id, term, language, status, evidence_json, fetched_at_utc, expires_at_utc)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
		key, sourceID, term, string(language), status, evidenceJSON, nowUTC(), expires,
	)
	return err
}

// -- audio cache (ADR-0007) -------------------------------------------------------

func (r *AppStateRepository) SaveAudioClip(clip domain.AudioClip) error {
	_, err := r.db.Exec(
		`INSERT OR REPLACE INTO audio_cache (headword, language, variant, filename, source_url, license_short, artist, sha256, ext, fetched_at_utc)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		clip.Headword, clip.Language, clip.Variant, clip.Filename, clip.SourceURL,
		clip.LicenseShort, clip.Artist, clip.SHA256, clip.Ext, nowUTC(),
	)
	return err
}

func (r *AppStateRepository) GetAudioClip(headword string, language domain.Language, variant string) (*domain.AudioClip, bool, error) {
	var (
		clip   domain.AudioClip
		artist sql.NullString
	)
	err := r.db.QueryRow(
		`SELECT headword, language, variant, filename, source_url, license_short, artist, sha256, ext, fetched_at_utc
		 FROM audio_cache WHERE headword = ? AND language = ? AND variant = ?`,
		headword, string(language), variant,
	).Scan(&clip.Headword, &clip.Language, &clip.Variant, &clip.Filename, &clip.SourceURL,
		&clip.LicenseShort, &artist, &clip.SHA256, &clip.Ext, &clip.FetchedAtUTC)
	if err == sql.ErrNoRows {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	if artist.Valid {
		s := artist.String
		clip.Artist = &s
	}
	return &clip, true, nil
}

// ListAudioVariants returns the cached accent variants for a headword+language.
func (r *AppStateRepository) ListAudioVariants(headword string, language domain.Language) ([]string, error) {
	rows, err := r.db.Query(
		"SELECT variant FROM audio_cache WHERE headword = ? AND language = ?", headword, string(language),
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []string{}
	for rows.Next() {
		var v string
		if err := rows.Scan(&v); err != nil {
			return nil, err
		}
		out = append(out, v)
	}
	return out, rows.Err()
}

// -- rewrite history (plan §11 amendment 2026-12-27) ------------------------------

func (r *AppStateRepository) RecordRewrite(_ context.Context, params domain.RewriteRecordParams) error {
	cachedInt := 0
	if params.Cached {
		cachedInt = 1
	}
	_, err := r.db.Exec(
		"INSERT INTO rewrite_history (original_text, tone, rewritten, note, cached, created_at_utc) VALUES (?, ?, ?, ?, ?, ?)",
		params.OriginalText, params.Tone, params.Rewritten, params.Note, cachedInt, nowUTC(),
	)
	return err
}

func (r *AppStateRepository) ListRewrites(limit int) ([]domain.RewriteHistoryItem, error) {
	rows, err := r.db.Query(
		`SELECT id, original_text, tone, rewritten, note, cached, created_at_utc FROM rewrite_history
		 ORDER BY created_at_utc DESC, id DESC LIMIT ?`, limit,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []domain.RewriteHistoryItem{}
	for rows.Next() {
		var (
			item   domain.RewriteHistoryItem
			note   sql.NullString
			cached int
		)
		if err := rows.Scan(&item.ID, &item.OriginalText, &item.Tone, &item.Rewritten, &note, &cached, &item.CreatedAtUTC); err != nil {
			return nil, err
		}
		item.Cached = cached == 1
		if note.Valid {
			s := note.String
			item.Note = &s
		}
		out = append(out, item)
	}
	return out, rows.Err()
}

func (r *AppStateRepository) DeleteRewrite(id int) error {
	_, err := r.db.Exec("DELETE FROM rewrite_history WHERE id = ?", id)
	return err
}

func (r *AppStateRepository) ClearRewrites() error {
	_, err := r.db.Exec("DELETE FROM rewrite_history")
	return err
}

// -- favourites + labels (ADR-0003) ------------------------------------------------

func (r *AppStateRepository) UpsertFavourite(headword string, language domain.Language, sourceEntryID, note *string, labelID *int, resultSnapshot *string) error {
	_, err := r.db.Exec(
		`INSERT INTO favourites (headword, language, source_entry_id, note, created_at_utc, label_id, result_json)
		 VALUES (?, ?, ?, ?, ?, ?, ?)
		 ON CONFLICT(headword, language) DO UPDATE SET
		   source_entry_id = excluded.source_entry_id,
		   note = excluded.note,
		   label_id = excluded.label_id,
		   result_json = excluded.result_json`,
		headword, string(language), sourceEntryID, note, nowUTC(), labelID, resultSnapshot,
	)
	return err
}

func (r *AppStateRepository) RemoveFavourite(headword string, language domain.Language) error {
	_, err := r.db.Exec("DELETE FROM favourites WHERE headword = ? AND language = ?", headword, string(language))
	return err
}

// ListFavourites returns saved headwords newest-first with label paths computed
// from the chain at read time (never stored, so renames cannot drift).
func (r *AppStateRepository) ListFavourites() ([]domain.FavouriteItem, error) {
	rows, err := r.db.Query(
		`SELECT id, headword, language, source_entry_id, note, label_id, result_json, created_at_utc
		 FROM favourites ORDER BY created_at_utc DESC, id DESC`,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	labels, err := r.ListLabels()
	if err != nil {
		return nil, err
	}
	byID := map[int]domain.FavouriteLabel{}
	for _, l := range labels {
		byID[l.ID] = l
	}
	pathOf := func(id int) []string {
		var path []string
		guard := 0
		cur, ok := byID[id]
		for ok && guard < 64 {
			path = append([]string{cur.Name}, path...)
			if cur.ParentID == nil {
				break
			}
			cur, ok = byID[*cur.ParentID]
			guard++
		}
		return path
	}

	out := []domain.FavouriteItem{}
	for rows.Next() {
		var (
			item     domain.FavouriteItem
			entryID  sql.NullString
			note     sql.NullString
			labelID  sql.NullInt64
			snapshot sql.NullString
		)
		if err := rows.Scan(&item.ID, &item.Headword, &item.Language, &entryID, &note, &labelID, &snapshot, &item.CreatedAtUTC); err != nil {
			return nil, err
		}
		if entryID.Valid {
			s := entryID.String
			item.SourceEntryID = &s
		}
		if note.Valid {
			s := note.String
			item.Note = &s
		}
		if snapshot.Valid {
			s := snapshot.String
			item.ResultSnapshot = &s
		}
		if labelID.Valid {
			id := int(labelID.Int64)
			item.LabelID = &id
			item.LabelPath = pathOf(id)
		}
		out = append(out, item)
	}
	return out, rows.Err()
}

func (r *AppStateRepository) ListLabels() ([]domain.FavouriteLabel, error) {
	rows, err := r.db.Query(
		"SELECT id, name, parent_id, created_at_utc FROM favourite_labels ORDER BY name",
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []domain.FavouriteLabel{}
	for rows.Next() {
		var (
			item     domain.FavouriteLabel
			parentID sql.NullInt64
		)
		if err := rows.Scan(&item.ID, &item.Name, &parentID, &item.CreatedAtUTC); err != nil {
			return nil, err
		}
		if parentID.Valid {
			id := int(parentID.Int64)
			item.ParentID = &id
		}
		out = append(out, item)
	}
	return out, rows.Err()
}

// CreateLabel inserts a label under an optional parent and returns its id.
func (r *AppStateRepository) CreateLabel(name string, parentID *int) (int, error) {
	res, err := r.db.Exec(
		"INSERT INTO favourite_labels (name, parent_id, created_at_utc) VALUES (?, ?, ?)",
		name, parentID, nowUTC(),
	)
	if err != nil {
		return 0, fmt.Errorf("create label %q: %w", name, err)
	}
	id, err := res.LastInsertId()
	if err != nil {
		return 0, err
	}
	return int(id), nil
}

// MoveFavourite re-points one favourite at another label (nil = unlabelled),
// mirroring Python's UPDATE favourites SET label_id.
func (r *AppStateRepository) MoveFavourite(id int, labelID *int) error {
	_, err := r.db.Exec("UPDATE favourites SET label_id = ? WHERE id = ?", labelID, id)
	if err != nil {
		return fmt.Errorf("move favourite %d: %w", id, err)
	}
	return nil
}

// RenameLabel updates one label's name (parity: the Bookmark tab's Rename action).
func (r *AppStateRepository) RenameLabel(id int, name string) error {
	clean := strings.TrimSpace(name)
	if clean == "" {
		return fmt.Errorf("rename label %d: empty name", id)
	}
	_, err := r.db.Exec("UPDATE favourite_labels SET name = ? WHERE id = ?", clean, id)
	if err != nil {
		return fmt.Errorf("rename label %d: %w", id, err)
	}
	return nil
}

// DeleteLabel removes a label and its whole subtree (children re-parent to NULL
// via ON DELETE SET NULL on parent_id; favourites in the subtree are deleted).
func (r *AppStateRepository) DeleteLabel(id int) error {
	tx, err := r.db.Begin()
	if err != nil {
		return err
	}
	defer tx.Rollback() //nolint:errcheck

	// Collect subtree ids breadth-first.
	subtree := []int{id}
	frontier := []int{id}
	for len(frontier) > 0 {
		var next []int
		for _, parent := range frontier {
			rows, err := tx.Query("SELECT id FROM favourite_labels WHERE parent_id = ?", parent)
			if err != nil {
				return err
			}
			for rows.Next() {
				var child int
				if err := rows.Scan(&child); err != nil {
					rows.Close()
					return err
				}
				subtree = append(subtree, child)
				next = append(next, child)
			}
			rows.Close()
		}
		frontier = next
	}
	for _, sid := range subtree {
		if _, err := tx.Exec("DELETE FROM favourites WHERE label_id = ?", sid); err != nil {
			return err
		}
	}
	for _, sid := range subtree {
		if _, err := tx.Exec("DELETE FROM favourite_labels WHERE id = ?", sid); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// Compile-time proof the store satisfies the §12 ports it implements.
var (
	_ interface {
		RecordHistory(ctx context.Context, rec domain.HistoryRecord) error
	} = (*AppStateRepository)(nil)
)
