// Package app — settings resolution policy (plan §13, M3): one place decides where
// user-writable state lives so entry points, tests and packaging share a resolver.
// Resolution order: explicit CLI override > platform user-data directory >
// development-checkout fallback. Callers degrade honestly on nil — never invent paths.
package app

import (
	"os"
	"path/filepath"
	"runtime"
)

// Storage identity keys (ADR-0004 amendment 2): renamed with the product;
// pre-rename installs are migrated once by MigrateLegacyUserData.
const (
	AppName        = "vocabloom"
	AppAuthor      = "Vocabloom"
	legacyAppName  = "ai-dictionary"
	legacyAppAutho = "AI Dictionary"
)

// AppDisplayNames is the product name shown to users (ADR-0004).
const AppDisplayName = "Vocabloom"

// AppPaths holds platform-convention locations for user-writable state.
type AppPaths struct {
	UserData string
}

func (p AppPaths) AppSQLite() string   { return filepath.Join(p.UserData, "app.sqlite") }
func (p AppPaths) ModelsDir() string   { return filepath.Join(p.UserData, "models") }
func (p AppPaths) AudioDir() string    { return filepath.Join(p.UserData, "audio") } // ADR-0007
func (p AppPaths) LexiconPath() string { return filepath.Join(p.UserData, "lexicon.sqlite") }

// userDataDirFn is the platformdirs seam; tests substitute it to stay hermetic.
var userDataDirFn = defaultUserDataDir

func defaultUserDataDir(appName, author string) string {
	base, err := os.UserConfigDir()
	if err != nil {
		base = homeFallback()
	}
	switch runtime.GOOS {
	case "darwin":
		return filepath.Join(homeFallback(), "Library", "Application Support", appName)
	default: // linux/windows follow XDG / APPDATA conventions via UserConfigDir
		return filepath.Join(base, appName)
	}
}

func homeFallback() string {
	if h, err := os.UserHomeDir(); err == nil {
		return h
	}
	return "."
}

// DefaultAppPaths migrates legacy user data once and returns the current roots.
func DefaultAppPaths() AppPaths {
	MigrateLegacyUserData()
	return AppPaths{UserData: userDataDirFn(AppName, AppAuthor)}
}

// MigrateLegacyUserData performs the one-time move of pre-rename user data
// (ADR-0004 amendment 2). Only runs when the new location is absent and a legacy
// one exists; any failure is swallowed — startup must never die over migration.
func MigrateLegacyUserData() {
	oldRoot := userDataDirFn(legacyAppName, legacyAppAutho)
	newRoot := userDataDirFn(AppName, AppAuthor)
	if oldRoot == newRoot {
		return
	}
	if _, err := os.Stat(oldRoot); err != nil {
		return // no legacy install to migrate
	}
	if _, err := os.Stat(newRoot); err == nil {
		return // already migrated or fresh install with data
	}
	if err := os.MkdirAll(filepath.Dir(newRoot), 0o755); err != nil {
		return
	}
	_ = os.Rename(oldRoot, newRoot) // best effort; failures swallowed by design
}

// ResolveLexiconPath locates the lexical pack; "" when no pack exists anywhere.
// CLI override wins as-is (caller validates); user-data beats bundled and dev so an
// installed pack is never shadowed by a stale source-tree build.
func ResolveLexiconPath(cliOverride string, appPaths *AppPaths, repoRoot string) string {
	if cliOverride != "" {
		return cliOverride
	}
	paths := AppPaths{}
	if appPaths != nil {
		paths = *appPaths
	} else {
		paths = DefaultAppPaths()
	}
	if isFile(paths.LexiconPath()) {
		return paths.LexiconPath()
	}
	// Bundled pack shipped inside the installer/bundle (ADR-0001 amended: release
	// artifacts bundle the read-only lexical pack so users never fetch or build it).
	if exe, err := os.Executable(); err == nil {
		for _, candidate := range bundledLexiconCandidates(filepath.Dir(exe)) {
			if isFile(candidate) {
				return candidate
			}
		}
	}
	root := repoRoot
	if root == "" {
		root = DevRepoRoot()
	}
	candidate := filepath.Join(root, "data", "lexicon.sqlite")
	if isFile(candidate) {
		return candidate
	}
	return "" // honest nil: caller degrades (dictionary-only without pack)
}

// bundledLexiconCandidates returns the conventional pack locations for each
// packaged layout, relative to the directory holding the executable:
//   - alongside the executable (Windows installer installs the pack next to the exe)
//   - ../Resources (macOS .app bundle)
//   - ../share/Vocabloom (Linux AppImage / installed share dir)
func bundledLexiconCandidates(exeDir string) []string {
	return []string{
		filepath.Join(exeDir, "lexicon.sqlite"),
		filepath.Join(exeDir, "..", "Resources", "lexicon.sqlite"),
		filepath.Join(exeDir, "..", "share", "Vocabloom", "lexicon.sqlite"),
	}
}

// ResolveRuntimeBinary locates the pinned llama.cpp sidecar; "" when absent.
func ResolveRuntimeBinary(repoRoot string) string {
	exeName := "llama-server"
	if runtime.GOOS == "windows" {
		exeName = "llama-server.exe"
	}
	// Bundled runtime shipped inside the installer/bundle (release artifacts
	// bundle the sidecar so the local backend works out of the box).
	if exe, err := os.Executable(); err == nil {
		for _, candidate := range bundledRuntimeCandidates(filepath.Dir(exe), exeName) {
			if isFile(candidate) {
				return candidate
			}
		}
	}
	root := repoRoot
	if root == "" {
		root = DevRepoRoot()
	}
	candidate := filepath.Join(root, "tools", "llama-b13698", exeName)
	if isFile(candidate) {
		return candidate
	}
	return "" // callers degrade honestly — never invent a path
}

// bundledRuntimeCandidates returns the conventional sidecar locations for each
// packaged layout, relative to the directory holding the executable. The whole
// llama-b13698 directory (binary + its @loader_path dylibs) ships together.
func bundledRuntimeCandidates(exeDir, exeName string) []string {
	return []string{
		filepath.Join(exeDir, "llama-b13698", exeName),
		filepath.Join(exeDir, "..", "Resources", "llama-b13698", exeName),
		filepath.Join(exeDir, "..", "lib", "Vocabloom", "llama-b13698", exeName),
	}
}

// ResolveModelFile locates a model artifact; falls back to the canonical download
// target so callers always have a stable repair destination.
func ResolveModelFile(filename, profileID string, appPaths *AppPaths, repoRoot string) string {
	paths := AppPaths{}
	if appPaths != nil {
		paths = *appPaths
	} else {
		paths = DefaultAppPaths()
	}
	userCandidate := filepath.Join(paths.ModelsDir(), filename)
	if isFile(userCandidate) {
		return userCandidate
	}
	root := repoRoot
	if root == "" {
		root = DevRepoRoot()
	}
	devCandidate := filepath.Join(root, "models", profileID, filename)
	if isFile(devCandidate) {
		return devCandidate
	}
	return userCandidate // stable download/repair destination
}

// DevRepoRoot walks up from the executable's source layout; in a built binary this
// falls back to the working directory, which callers treat as "no dev checkout".
func DevRepoRoot() string {
	exe, err := os.Executable()
	if err != nil {
		return "."
	}
	dir := filepath.Dir(exe)
	// The checkout root is the directory that holds the Go module (go/go.mod) and
	// its sibling data/ + tools/ dirs. After the Python removal the old
	// pyproject.toml marker is gone, so anchor on go/go.mod and return its parent.
	for i := 0; i < 8; i++ {
		if isFile(filepath.Join(dir, "go", "go.mod")) {
			return dir
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			break
		}
		dir = parent
	}
	// Fallback: the binary sits directly inside the Go module dir (cwd == go/),
	// so go.mod is here and the checkout root is its parent.
	dir = filepath.Dir(exe)
	for i := 0; i < 8; i++ {
		if isFile(filepath.Join(dir, "go.mod")) {
			return filepath.Dir(dir)
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			break
		}
		dir = parent
	}
	return "."
}

func isFile(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}
