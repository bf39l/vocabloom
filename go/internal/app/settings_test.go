package app

import (
	"os"
	"path/filepath"
	"testing"
)

func withFakeUserDataDir(t *testing.T, root string) {
	t.Helper()
	orig := userDataDirFn
	userDataDirFn = func(_, _ string) string { return filepath.Join(root, "userdata") }
	t.Cleanup(func() { userDataDirFn = orig })
}

func TestAppPathsLayout(t *testing.T) {
	p := AppPaths{UserData: "/tmp/x"}
	if p.AppSQLite() != "/tmp/x/app.sqlite" || p.ModelsDir() != "/tmp/x/models" ||
		p.AudioDir() != "/tmp/x/audio" || p.LexiconPath() != "/tmp/x/lexicon.sqlite" {
		t.Errorf("layout wrong: %+v", p)
	}
}

func TestResolveLexiconOrderCLIWinsThenUserData(t *testing.T) {
	dir := t.TempDir()
	withFakeUserDataDir(t, dir)

	if got := ResolveLexiconPath("/explicit/pack.sqlite", nil, ""); got != "/explicit/pack.sqlite" {
		t.Errorf("CLI override must win as-is: %q", got)
	}

	userPack := filepath.Join(dir, "userdata", "lexicon.sqlite")
	if err := os.MkdirAll(filepath.Dir(userPack), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(userPack, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	repoRoot := t.TempDir() // no data/ inside → dev candidate absent
	if got := ResolveLexiconPath("", nil, repoRoot); got != userPack {
		t.Errorf("user-data must win over dev checkout: %q", got)
	}

	// Dev fallback when user-data has none.
	dir2 := t.TempDir()
	withFakeUserDataDir(t, dir2)
	repo2 := t.TempDir()
	devPack := filepath.Join(repo2, "data", "lexicon.sqlite")
	if err := os.MkdirAll(filepath.Dir(devPack), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(devPack, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	if got := ResolveLexiconPath("", nil, repo2); got != devPack {
		t.Errorf("dev fallback wrong: %q", got)
	}

	// Nothing anywhere → honest empty.
	dir3 := t.TempDir()
	withFakeUserDataDir(t, dir3)
	if got := ResolveLexiconPath("", nil, t.TempDir()); got != "" {
		t.Errorf("missing pack must be empty string: %q", got)
	}
}

func TestResolveModelFileFallsBackToDownloadTarget(t *testing.T) {
	dir := t.TempDir()
	withFakeUserDataDir(t, dir)
	repoRoot := t.TempDir()

	got := ResolveModelFile("Qwen3-4B-UD-Q3_K_XL.gguf", "qwen3-4b-ud-q3kxl", nil, repoRoot)
	want := filepath.Join(dir, "userdata", "models", "Qwen3-4B-UD-Q3_K_XL.gguf")
	if got != want {
		t.Errorf("fallback must be the user-data download target: %q", got)
	}

	devModel := filepath.Join(repoRoot, "models", "qwen3-4b-ud-q3kxl", "Qwen3-4B-UD-Q3_K_XL.gguf")
	if err := os.MkdirAll(filepath.Dir(devModel), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(devModel, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	if got := ResolveModelFile("Qwen3-4B-UD-Q3_K_XL.gguf", "qwen3-4b-ud-q3kxl", nil, repoRoot); got != devModel {
		t.Errorf("dev checkout must win over the fallback target: %q", got)
	}
}

func TestBundledLexiconCandidates(t *testing.T) {
	got := bundledLexiconCandidates("/apps/vocabloom/bin")
	want := []string{
		"/apps/vocabloom/bin/lexicon.sqlite",
		"/apps/vocabloom/Resources/lexicon.sqlite",
		"/apps/vocabloom/share/Vocabloom/lexicon.sqlite",
	}
	for i := range want {
		if got[i] != want[i] {
			t.Errorf("candidate[%d] = %q, want %q", i, got[i], want[i])
		}
	}
}

func TestBundledRuntimeCandidates(t *testing.T) {
	got := bundledRuntimeCandidates("/apps/vocabloom/bin", "llama-server")
	want := []string{
		"/apps/vocabloom/bin/llama-b13698/llama-server",
		"/apps/vocabloom/Resources/llama-b13698/llama-server",
		"/apps/vocabloom/lib/Vocabloom/llama-b13698/llama-server",
	}
	for i := range want {
		if got[i] != want[i] {
			t.Errorf("candidate[%d] = %q, want %q", i, got[i], want[i])
		}
	}
}

func TestMigrateLegacyUserDataMovesOnce(t *testing.T) {
	dir := t.TempDir()
	legacy := filepath.Join(dir, "legacy")
	newRoot := filepath.Join(dir, "new")
	userDataDirFn = func(appName, _ string) string {
		if appName == legacyAppName {
			return legacy
		}
		return newRoot
	}
	t.Cleanup(func() { userDataDirFn = defaultUserDataDir })

	if err := os.MkdirAll(legacy, 0o755); err != nil {
		t.Fatal(err)
	}
	MigrateLegacyUserData()
	if _, err := os.Stat(newRoot); err != nil {
		t.Errorf("legacy data must move to the new root: %v", err)
	}

	// Second call with a populated new root must not clobber it.
	if err := os.WriteFile(filepath.Join(newRoot, "marker"), []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	MigrateLegacyUserData()
	if _, err := os.Stat(filepath.Join(newRoot, "marker")); err != nil {
		t.Error("migration must never overwrite an existing new root")
	}
}
