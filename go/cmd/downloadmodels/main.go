// Command downloadmodels downloads and verifies the pinned GGUF model artifacts.
// This is the Go port of scripts/download_models.py: every artifact is pinned to
// an immutable HuggingFace revision and verified (size + SHA-256) before use;
// downloads are atomic (part file renamed only after verification).
//
// Usage (from the repo root):
//
//	go run ./cmd/downloadmodels
//	go run ./cmd/downloadmodels --only qwen3-4b-ud-q3kxl
//	go run ./cmd/downloadmodels --list
package main

import (
	"context"
	"flag"
	"fmt"
	"os"
	"path/filepath"

	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
)

func main() {
	var only multiFlag
	flag.Var(&only, "only", "subset of profile IDs")
	force := flag.Bool("force", false, "re-download even if verified")
	list := flag.Bool("list", false, "list pinned profiles and exit")
	flag.Parse()

	profiles := runtime.Profiles
	if *list {
		for _, p := range profiles {
			fmt.Printf("%s: %s@%s %s (%d bytes, %s)\n",
				p.ProfileID, p.Repo, p.Revision[:12], p.Filename, p.ExpectedSize, p.LicenseID)
		}
		return
	}

	if len(only) > 0 {
		wanted := map[string]bool{}
		for _, id := range only {
			wanted[id] = true
		}
		var unknown []string
		known := map[string]bool{}
		for _, p := range profiles {
			known[p.ProfileID] = true
		}
		for id := range wanted {
			if !known[id] {
				unknown = append(unknown, id)
			}
		}
		if len(unknown) > 0 {
			fmt.Fprintf(os.Stderr, "unknown profile ids: %v\n", unknown)
			os.Exit(2)
		}
		filtered := make([]runtime.ModelProfile, 0, len(profiles))
		for _, p := range profiles {
			if wanted[p.ProfileID] {
				filtered = append(filtered, p)
			}
		}
		profiles = filtered
	}

	modelsDir := filepath.Join(repoRoot(), "models")
	downloader := &runtime.ModelDownloader{}

	failures := 0
	for _, p := range profiles {
		targetDir := filepath.Join(modelsDir, p.ProfileID)
		finalPath := filepath.Join(targetDir, p.Filename)
		if !*force && runtime.Verify(p, finalPath) {
			fmt.Printf("[skip] %s: already present and verified\n", p.ProfileID)
			continue
		}
		url := fmt.Sprintf("https://huggingface.co/%s/resolve/%s/%s", p.Repo, p.Revision, p.Filename)
		fmt.Printf("[get ] %s: %s\n", p.ProfileID, url)
		path, err := downloader.Download(context.Background(), p, targetDir, nil, nil)
		if err != nil {
			failures++
			fmt.Fprintf(os.Stderr, "[fail] %s: %v\n", p.ProfileID, err)
			continue
		}
		info, _ := os.Stat(path)
		fmt.Printf("[ok  ] %s: verified (%d bytes)\n", p.ProfileID, info.Size())
	}
	if failures > 0 {
		os.Exit(1)
	}
}

// multiFlag collects repeated --only values.
type multiFlag []string

func (m *multiFlag) String() string { return fmt.Sprint([]string(*m)) }
func (m *multiFlag) Set(v string) error {
	*m = append(*m, v)
	return nil
}

// repoRoot resolves the repository root (parent of the Go module directory).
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
