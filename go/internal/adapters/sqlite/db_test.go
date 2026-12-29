package sqlite

import (
	"database/sql"
	"embed"
	"path/filepath"
	"testing"
	"testing/fstest"
)

//go:embed migrations/*.sql
var migrationFS embed.FS

func TestApplyMigrationsReachesAppSchemaVersion8(t *testing.T) {
	migrations, err := LoadMigrations(migrationFS, "migrations")
	if err != nil {
		t.Fatalf("load migrations: %v", err)
	}
	dbPath := filepath.Join(t.TempDir(), "nested", "app.sqlite")
	db, err := Connect(dbPath, false)
	if err != nil {
		t.Fatalf("connect: %v", err)
	}
	defer db.Close()

	version, err := ApplyMigrations(db, migrations)
	if err != nil {
		t.Fatalf("apply: %v", err)
	}
	if version != 8 {
		t.Errorf("app schema should reach version 8, got %d", version)
	}
	// Idempotent re-run: nothing pending, same version.
	again, err := ApplyMigrations(db, migrations)
	if err != nil || again != 8 {
		t.Fatalf("re-apply must be a no-op: version=%d err=%v", again, err)
	}
	// Core tables exist (settings + history from migration 001).
	for _, table := range []string{"schema_version", "settings", "history"} {
		var name string
		err := db.QueryRow("SELECT name FROM sqlite_master WHERE type='table' AND name=?", table).Scan(&name)
		if err != nil {
			t.Errorf("table %s missing: %v", table, err)
		}
	}
}

func TestLoadMigrationsRejectsBadNamesAndDuplicates(t *testing.T) {
	bad := fstest.MapFS{"migrations/not_a_migration.sql": &fstest.MapFile{Data: []byte("SELECT 1;")}}
	if _, err := LoadMigrations(bad, "migrations"); err == nil {
		t.Fatal("bad filename must fail loudly")
	}
	dup := fstest.MapFS{
		"migrations/001_a.sql": &fstest.MapFile{Data: []byte("SELECT 1;")},
		"migrations/001_b.sql": &fstest.MapFile{Data: []byte("SELECT 2;")},
	}
	if _, err := LoadMigrations(dup, "migrations"); err == nil {
		t.Fatal("duplicate versions must fail loudly")
	}
}

func TestCurrentVersionOnFreshDatabaseIsZero(t *testing.T) {
	db, err := Connect(filepath.Join(t.TempDir(), "fresh.sqlite"), false)
	if err != nil {
		t.Fatalf("connect: %v", err)
	}
	defer db.Close()
	version, err := CurrentVersion(db)
	if err != nil || version != 0 {
		t.Fatalf("fresh database must report version 0 without error: %d %v", version, err)
	}
	var _ = sql.ErrNoRows // keep database/sql import meaningful for future tests
}
