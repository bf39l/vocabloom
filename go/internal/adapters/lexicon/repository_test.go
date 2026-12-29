package lexicon

import (
	"context"
	"path/filepath"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/adapters/sqlite"
	"github.com/bf39l/vocabloom/go/internal/domain"
)

// fixturePack builds a tiny pack exercising exact/fold/variant branches, the
// zh-Hant→zh-Hans fallback chain and lemma mapping.
func fixturePack(t *testing.T) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "lexicon.sqlite")
	db, err := sqlite.Connect(path, false)
	if err != nil {
		t.Fatalf("connect: %v", err)
	}
	defer db.Close()
	if err := ApplyLexiconMigrations(db); err != nil {
		t.Fatalf("migrate: %v", err)
	}
	stmts := []string{
		// char(10): SQLite does not interpret \n escapes inside string literals.
		`INSERT INTO entries (entry_id, headword, language, source_id, part_of_speech, definition_en, meaning_zh, ipa, pinyin, headword_fold)
		 VALUES ('ecdict:1', 'run', 'en', 'ecdict', 'verb', 'to move quickly on foot', '跑' || char(10) || '奔跑', '/rʌn/', NULL, 'run')`,
		`INSERT INTO entries (entry_id, headword, language, source_id, definition_en, meaning_zh, pinyin, headword_fold)
		 VALUES ('cc-cedict:2', '学习', 'zh-Hans', 'cc-cedict', 'to study', '學習\n學習', 'xué xí', '学习')`,
		// Builder ground truth (scripts/build_lexicon.py): variant rows carry the
		// ENTRY's language with the folded traditional form as value, so a zh-Hant
		// query reaches them through the fallback chain's zh-Hans branch.
		`INSERT INTO headword_variants (variant, language, entry_id) VALUES ('學習', 'zh-Hans', 'cc-cedict:2')`,
		`INSERT INTO inflections (lemma, language, inflected_form, kind, entry_id) VALUES ('run', 'en', 'ran', 'p', 'ecdict:1')`,
	}
	for _, stmt := range stmts {
		if _, err := db.Exec(stmt); err != nil {
			t.Fatalf("seed fixture: %v", err)
		}
	}
	return path
}

func TestLookupExactFoldAndOrdering(t *testing.T) {
	repo := NewRepository(fixturePack(t))
	got, err := repo.LookupExact(context.Background(), "RUN", domain.EN)
	if err != nil {
		t.Fatalf("lookup: %v", err)
	}
	if len(got) != 1 || got[0].Headword != "run" {
		t.Fatalf("folded lookup wrong: %+v", got)
	}
	if got[0].MeaningZh == nil || len(got[0].MeaningZh) != 2 || got[0].MeaningZh[1] != "奔跑" {
		t.Errorf("meaning_zh newline split wrong: %v", got[0].MeaningZh)
	}
	if got[0].IPA == nil || *got[0].IPA != "/rʌn/" {
		t.Errorf("ipa lost: %+v", got[0])
	}
}

func TestLookupTraditionalResolvesThroughSimplifiedStorage(t *testing.T) {
	repo := NewRepository(fixturePack(t))
	got, err := repo.LookupExact(context.Background(), "學習", domain.ZH_HANT)
	if err != nil {
		t.Fatalf("lookup: %v", err)
	}
	if len(got) != 1 || got[0].Headword != "学习" {
		t.Fatalf("zh-Hant input must resolve to the zh-Hans headword: %+v", got)
	}
}

func TestLookupMissIsHonestEmpty(t *testing.T) {
	repo := NewRepository(fixturePack(t))
	got, err := repo.LookupExact(context.Background(), "zzzunknown", domain.EN)
	if err != nil {
		t.Fatalf("lookup: %v", err)
	}
	if len(got) != 0 {
		t.Errorf("miss must be empty, never invented: %+v", got)
	}
}

func TestLookupLemmaForInflectedForm(t *testing.T) {
	repo := NewRepository(fixturePack(t))
	lemma, err := repo.LookupLemmaFor(context.Background(), "RAN", domain.EN)
	if err != nil {
		t.Fatalf("lemma: %v", err)
	}
	if lemma == nil || *lemma != "run" {
		t.Errorf("lemma mapping wrong: %v", lemma)
	}
	none, err := repo.LookupLemmaFor(context.Background(), "hello", domain.EN)
	if err != nil || none != nil {
		t.Errorf("unmapped form must be nil: %v %v", none, err)
	}
}

func TestReadDatasetVersionToleratesMissingPack(t *testing.T) {
	v, err := ReadDatasetVersion(filepath.Join(t.TempDir(), "absent.sqlite"))
	if err != nil || v != nil {
		t.Errorf("missing pack must degrade to nil: %v %v", v, err)
	}
	meta, err := ReadPackMetadata(filepath.Join(t.TempDir(), "absent.sqlite"))
	if err != nil || len(meta) != 0 {
		t.Errorf("missing pack metadata must be empty: %v %v", meta, err)
	}
}
