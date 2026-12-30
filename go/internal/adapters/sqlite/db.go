// Package sqlite holds the storage adapters: connection helpers, the explicit
// versioned migration runner and the app-state store (plan §3/§12). Rules
// encoded here mirror the Python implementation: migrations are plain SQL files
// applied in version order exactly once, tracked in schema_version; parameterised
// SQL only; connections opened per operation so threads never share one.
package sqlite

import (
	"database/sql"
	"fmt"
	"io/fs"
	"os"
	"path"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	_ "modernc.org/sqlite" // pure-Go driver: no cgo toolchain friction in CI
)

// Migration is one versioned SQL script.
type Migration struct {
	Version int
	Name    string
	SQL     string
}

var migrationFilename = regexp.MustCompile(`^(\d{3})_.+\.sql$`)

// LoadMigrations reads packaged migrations from f (a directory of NNN_name.sql),
// sorted by version; it fails loudly on bad names or duplicate versions.
func LoadMigrations(f fs.FS, dir string) ([]Migration, error) {
	entries, err := fs.ReadDir(f, dir)
	if err != nil {
		return nil, fmt.Errorf("read migrations dir %s: %w", dir, err)
	}
	migrations := make([]Migration, 0, len(entries))
	for _, entry := range entries {
		if entry.IsDir() {
			continue
		}
		match := migrationFilename.FindStringSubmatch(entry.Name())
		if match == nil {
			return nil, fmt.Errorf("unexpected migration file name: %s", entry.Name())
		}
		sqlBytes, rerr := fs.ReadFile(f, path.Join(dir, entry.Name()))
		if rerr != nil {
			return nil, rerr
		}
		version, cerr := strconv.Atoi(match[1])
		if cerr != nil {
			return nil, fmt.Errorf("bad migration version in %s: %w", entry.Name(), cerr)
		}
		migrations = append(migrations, Migration{Version: version, Name: entry.Name(), SQL: string(sqlBytes)})
	}
	sort.Slice(migrations, func(i, j int) bool { return migrations[i].Version < migrations[j].Version })
	seen := map[int]bool{}
	for _, m := range migrations {
		if seen[m.Version] {
			return nil, fmt.Errorf("duplicate migration versions: %d", m.Version)
		}
		seen[m.Version] = true
	}
	return migrations, nil
}

// Connect opens a connection with sane defaults; readOnly mode is for pack access.
func Connect(dbPath string, readOnly bool) (*sql.DB, error) {
	dsn := dbPath
	if readOnly {
		dsn = "file:" + dbPath + "?mode=ro"
	} else if err := ensureParentDir(dbPath); err != nil {
		return nil, err
	}
	db, err := sql.Open("sqlite", dsn)
	if err != nil {
		return nil, fmt.Errorf("open sqlite %s: %w", dbPath, err)
	}
	if _, err := db.Exec("PRAGMA foreign_keys = ON"); err != nil {
		db.Close()
		return nil, fmt.Errorf("enable foreign keys: %w", err)
	}
	return db, nil
}

func ensureParentDir(dbPath string) error {
	idx := strings.LastIndex(dbPath, "/")
	if idx <= 0 {
		return nil
	}
	dir := dbPath[:idx]
	return os.MkdirAll(dir, 0o755)
}

// CurrentVersion returns the highest applied migration version (0 when the
// schema_version table does not exist yet).
func CurrentVersion(db *sql.DB) (int, error) {
	var version int
	err := db.QueryRow("SELECT COALESCE(MAX(version), 0) AS v FROM schema_version").Scan(&version)
	if err != nil {
		if strings.Contains(err.Error(), "no such table") {
			return 0, nil // schema_version does not exist yet
		}
		return 0, err
	}
	return version, nil
}

// ApplyMigrations applies pending migrations in order and returns the new schema
// version. Each migration runs as its own script followed by a version-row insert;
// the app-state package is idempotent (CREATE TABLE IF NOT EXISTS throughout) and
// safe for user databases.
func ApplyMigrations(db *sql.DB, migrations []Migration) (int, error) {
	applied, err := CurrentVersion(db)
	if err != nil {
		return 0, err
	}
	for _, m := range migrations {
		if m.Version <= applied {
			continue
		}
		if _, err := db.Exec(m.SQL); err != nil {
			return applied, fmt.Errorf("migration %s failed: %w", m.Name, err)
		}
		stamp := time.Now().UTC().Format("2006-01-02T15:04:05Z")
		if _, err := db.Exec(
			"INSERT INTO schema_version (version, applied_at_utc) VALUES (?, ?)", m.Version, stamp,
		); err != nil {
			return applied, fmt.Errorf("record migration %s failed: %w", m.Name, err)
		}
		applied = m.Version
	}
	return applied, nil
}
