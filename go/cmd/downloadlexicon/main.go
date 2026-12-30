// Command downloadlexicon fetches the pinned lexical source files into data/
// (Go port of scripts/download_lexicon.py). URLs and retrieval dates live in
// docs/data-licenses.md; hashes are verified against the lexicon pins before any
// file is placed. The CC-CEDICT .gz export is gunzipped.
//
// Usage (from the repo root):
//
//	go run ./cmd/downloadlexicon
package main

import (
	"compress/gzip"
	"crypto/sha256"
	"encoding/hex"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"

	"github.com/bf39l/vocabloom/go/internal/adapters/lexicon"
)

func main() {
	force := flag.Bool("force", false, "re-download even if present and verified")
	flag.Parse()

	type source struct {
		name   string
		url    string
		dest   string
		sha    string
		gunzip bool
	}
	sources := []source{
		{"cc-cedict", lexicon.CCEDICTURL, lexicon.CCEDICTFile, lexicon.CCEDICTSHA, true},
		{"ecdict", lexicon.ECDICTURL, lexicon.ECDICTFile, lexicon.ECDICTSHA, false},
	}

	for _, s := range sources {
		dest := filepath.Join(repoRoot(), s.dest)
		if !*force && sha256File(dest) == s.sha {
			fmt.Printf("%s: already present and verified at %s\n", s.name, dest)
			continue
		}
		if err := os.MkdirAll(filepath.Dir(dest), 0o755); err != nil {
			fatalf("mkdir: %v", err)
		}
		tmp := dest + ".part"
		fmt.Printf("%s: downloading %s\n", s.name, s.url)
		if err := download(s.url, tmp, s.gunzip); err != nil {
			_ = os.Remove(tmp)
			fatalf("%s: %v", s.name, err)
		}
		if actual := sha256File(tmp); actual != s.sha {
			_ = os.Remove(tmp)
			fatalf("%s: sha256 mismatch (got %s, pinned %s)", s.name, actual, s.sha)
		}
		if err := os.Rename(tmp, dest); err != nil {
			fatalf("%s: place file: %v", s.name, err)
		}
		fmt.Printf("%s: verified and placed at %s\n", s.name, dest)
	}
}

func download(url, dest string, gunzip bool) error {
	resp, err := http.Get(url) //nolint:gosec // fixed pinned URLs only
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	out, err := os.Create(dest) //nolint:gosec
	if err != nil {
		return err
	}
	defer out.Close()
	var reader io.Reader = resp.Body
	if gunzip {
		gz, err := gzip.NewReader(resp.Body)
		if err != nil {
			return fmt.Errorf("gunzip: %w", err)
		}
		defer gz.Close()
		reader = gz
	}
	_, err = io.Copy(out, reader)
	return err
}

func sha256File(path string) string {
	f, err := os.Open(path) //nolint:gosec
	if err != nil {
		return ""
	}
	defer f.Close()
	h := sha256.New()
	_, _ = io.Copy(h, f)
	return hex.EncodeToString(h.Sum(nil))
}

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

func fatalf(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "[fail] "+format+"\n", args...)
	os.Exit(1)
}
