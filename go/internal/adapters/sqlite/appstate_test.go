package sqlite

import (
	"context"
	"path/filepath"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

func newRepo(t *testing.T) *AppStateRepository {
	t.Helper()
	repo, err := NewAppStateRepository(filepath.Join(t.TempDir(), "app.sqlite"))
	if err != nil {
		t.Fatalf("open repo: %v", err)
	}
	t.Cleanup(func() { repo.Close() })
	return repo
}

func TestSettingsRoundTripAndHistoryToggleGate(t *testing.T) {
	repo := newRepo(t)
	ctx := context.Background()

	if v, _ := repo.GetSetting("missing", "fallback"); v != "fallback" {
		t.Errorf("default not returned: %q", v)
	}
	if err := repo.SetSetting("history_enabled", "0"); err != nil {
		t.Fatalf("set setting: %v", err)
	}
	enabled, _ := repo.HistoryEnabled()
	if enabled {
		t.Fatal("toggle off must disable history")
	}

	rec := domain.HistoryRecord{Query: "q", Title: "t", Kind: "lookup", Status: domain.StatusFound, ResultJSON: "{}"}
	if err := repo.RecordHistory(ctx, rec); err != nil {
		t.Fatalf("record while disabled: %v", err)
	}
	items, _ := repo.ListHistory(50, nil, "")
	if len(items) != 0 {
		t.Fatal("disabled storage must record nothing (§12)")
	}

	if err := repo.SetSetting("history_enabled", "1"); err != nil {
		t.Fatalf("set setting: %v", err)
	}
	if err := repo.RecordHistory(ctx, rec); err != nil {
		t.Fatalf("record while enabled: %v", err)
	}
	items, _ = repo.ListHistory(50, nil, "")
	if len(items) != 1 || items[0].Query != "q" {
		t.Errorf("enabled storage must record: %+v", items)
	}
}

func TestHistoryCapPerKindBoundsLog(t *testing.T) {
	repo := newRepo(t)
	ctx := context.Background()
	for i := 0; i < HistoryCapPerKind+5; i++ {
		rec := domain.HistoryRecord{Query: "q", Title: "t", Kind: "lookup", Status: domain.StatusFound, ResultJSON: "{}"}
		if err := repo.RecordHistory(ctx, rec); err != nil {
			t.Fatalf("record %d: %v", i, err)
		}
	}
	items, _ := repo.ListHistory(1000, nil, "")
	if len(items) != HistoryCapPerKind {
		t.Errorf("cap must bound each kind at %d, got %d", HistoryCapPerKind, len(items))
	}
}

func TestListHistoryEscapesLikeWildcards(t *testing.T) {
	repo := newRepo(t)
	ctx := context.Background()
	for _, q := range []string{"100% off", "plain_word", "normal"} {
		rec := domain.HistoryRecord{Query: q, Title: q, Kind: "lookup", Status: domain.StatusFound, ResultJSON: "{}"}
		if err := repo.RecordHistory(ctx, rec); err != nil {
			t.Fatalf("record: %v", err)
		}
	}
	items, _ := repo.ListHistory(50, nil, "%")
	if len(items) != 1 || items[0].Query != "100% off" {
		t.Errorf("LIKE wildcard must stay literal (ADR-0003): %+v", items)
	}
	items, _ = repo.ListHistory(50, nil, "_word")
	if len(items) != 1 || items[0].Query != "plain_word" {
		t.Errorf("underscore must stay literal: %+v", items)
	}
}

func TestCachesRoundTripWithKindPreserved(t *testing.T) {
	repo := newRepo(t)
	ctx := context.Background()
	if err := repo.CacheLookup(ctx, "k1", `{"a":1}`, domain.CacheGrounded); err != nil {
		t.Fatalf("cache lookup: %v", err)
	}
	v, ok, _ := repo.GetCachedLookup(ctx, "k1")
	if !ok || v != `{"a":1}` {
		t.Errorf("lookup cache round-trip wrong: %q %v", v, ok)
	}
	var kind string
	err := repo.db.QueryRow("SELECT kind FROM lookup_cache WHERE cache_key = ?", "k1").Scan(&kind)
	if err != nil || kind != "grounded" {
		t.Errorf("cache kind lost: %q %v", kind, err)
	}
	if err := repo.CacheTranslation(ctx, "k2", `{"b":2}`); err != nil {
		t.Fatalf("cache translation: %v", err)
	}
	if v, ok, _ := repo.GetCachedTranslation(ctx, "k2"); !ok || v != `{"b":2}` {
		t.Error("translation cache round-trip wrong")
	}
	if err := repo.CacheRewrite(ctx, "k3", `{"c":3}`); err != nil {
		t.Fatalf("cache rewrite: %v", err)
	}
	if v, ok, _ := repo.GetCachedRewrite(ctx, "k3"); !ok || v != `{"c":3}` {
		t.Error("rewrite cache round-trip wrong")
	}
}

func TestWebCacheExpiredRowReadsAsAbsent(t *testing.T) {
	repo := newRepo(t)
	ctx := context.Background()
	js := `[{"evidence_id":"ev1"}]`
	if err := repo.PutCachedEvidence(ctx, "k", "wiktionary-en", "world", domain.EN, "found", &js, 60); err != nil {
		t.Fatalf("put: %v", err)
	}
	row, ok, _ := repo.GetCachedEvidence(ctx, "k")
	if !ok || row == nil {
		t.Fatal("fresh row must read back")
	}
	// Force expiry by rewriting the column directly (no clock injection needed).
	if _, err := repo.db.Exec("UPDATE web_cache SET expires_at_utc = '2000-01-01T00:00:00Z' WHERE cache_key = ?", "k"); err != nil {
		t.Fatalf("force expiry: %v", err)
	}
	if _, ok, _ := repo.GetCachedEvidence(ctx, "k"); ok {
		t.Fatal("expired row must read as absent (§12)")
	}
}

func TestAudioClipUpsertAndVariantListing(t *testing.T) {
	repo := newRepo(t)
	clip := domain.AudioClip{Headword: "world", Language: "en", Variant: "us", Filename: "En-us-world.ogg", SourceURL: "https://x/y.ogg", LicenseShort: "CC BY-SA 4.0", SHA256: "abc", Ext: "ogg"}
	if err := repo.SaveAudioClip(clip); err != nil {
		t.Fatalf("save clip: %v", err)
	}
	// Upsert on the unique (headword, language, variant) key replaces, never duplicates.
	clip.Variant = "us"
	clip.Filename = "En-us-world-v2.ogg"
	if err := repo.SaveAudioClip(clip); err != nil {
		t.Fatalf("upsert clip: %v", err)
	}
	got, ok, _ := repo.GetAudioClip("world", domain.EN, "us")
	if !ok || got.Filename != "En-us-world-v2.ogg" {
		t.Errorf("upsert wrong: %+v", got)
	}
	variants, _ := repo.ListAudioVariants("world", domain.EN)
	if len(variants) != 1 || variants[0] != "us" {
		t.Errorf("variant listing wrong: %v", variants)
	}
}

func TestRewriteHistoryOrderingAndClear(t *testing.T) {
	repo := newRepo(t)
	ctx := context.Background()
	for _, tone := range []string{"neutral", "friendly"} {
		if err := repo.RecordRewrite(ctx, domain.RewriteRecordParams{OriginalText: "a", Tone: tone, Rewritten: "b"}); err != nil {
			t.Fatalf("record rewrite: %v", err)
		}
	}
	items, _ := repo.ListRewrites(10)
	if len(items) != 2 || items[0].Tone != "friendly" {
		t.Errorf("newest-first ordering wrong: %+v", items)
	}
	if err := repo.ClearRewrites(); err != nil {
		t.Fatalf("clear: %v", err)
	}
	items, _ = repo.ListRewrites(10)
	if len(items) != 0 {
		t.Error("clear must empty the table")
	}
}

func TestFavouriteSnapshotAndLabelSubtreeDelete(t *testing.T) {
	repo := newRepo(t)
	parentID, err := repo.CreateLabel("Games", nil)
	if err != nil {
		t.Fatalf("create label: %v", err)
	}
	childID, err := repo.CreateLabel("FireEmblem", &parentID)
	if err != nil {
		t.Fatalf("create child label: %v", err)
	}
	snapshot := `{"query":"run"}`
	if err := repo.UpsertFavourite("run", domain.EN, strPtrLocal("demo-en-3"), nil, &childID, &snapshot); err != nil {
		t.Fatalf("upsert favourite: %v", err)
	}
	items, _ := repo.ListFavourites()
	if len(items) != 1 || items[0].ResultSnapshot == nil || *items[0].ResultSnapshot != snapshot {
		t.Errorf("snapshot not stored: %+v", items)
	}
	if len(items[0].LabelPath) != 2 || items[0].LabelPath[0] != "Games" || items[0].LabelPath[1] != "FireEmblem" {
		t.Errorf("label path wrong: %v", items[0].LabelPath)
	}
	if err := repo.DeleteLabel(parentID); err != nil {
		t.Fatalf("delete label subtree: %v", err)
	}
	items, _ = repo.ListFavourites()
	if len(items) != 0 {
		t.Errorf("subtree delete must remove favourites in the subtree: %+v", items)
	}
	labels, _ := repo.ListLabels()
	if len(labels) != 0 {
		t.Errorf("subtree labels must be gone: %v", labels)
	}
}

func strPtrLocal(s string) *string { return &s }
