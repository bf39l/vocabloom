// Command downloadruntime fetches the pinned llama.cpp sidecar binary (plan §10)
// into a directory, verifying its SHA-256 before extracting. Used by the release
// workflow to bundle the sidecar into Linux/Windows installers.
//
// Usage:
//
//	go run ./cmd/downloadruntime -key ubuntu-x64 -out tools/llama-b13698
package main

import (
	"archive/tar"
	"archive/zip"
	"compress/gzip"
	"crypto/sha256"
	"encoding/hex"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"

	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
)

func main() {
	key := flag.String("key", "", "runtime pin key (macos-arm64, ubuntu-x64, ubuntu-arm64, win-x64)")
	out := flag.String("out", "tools/llama-b13698", "output directory")
	flag.Parse()

	pin, ok := runtime.RuntimePins[*key]
	if !ok {
		fatalf("unknown runtime key %q", *key)
	}
	url := runtime.RuntimeURL(*key)
	if url == "" {
		fatalf("no URL for runtime key %q", *key)
	}

	archive := filepath.Join(os.TempDir(), pin.Asset)
	fmt.Printf("downloading %s\n", url)
	if err := download(url, archive); err != nil {
		fatalf("download: %v", err)
	}
	actual := sha256File(archive)
	if actual != pin.SHA256 {
		_ = os.Remove(archive)
		fatalf("sha256 mismatch (got %s, pinned %s)", actual, pin.SHA256)
	}
	fmt.Printf("sha256 verified\n")

	// Locate the sidecar binary and copy its directory (binary + @loader_path
	// dylibs/dlls) flat into the output dir, tolerant of nested archive layouts.
	tmp := filepath.Join(os.TempDir(), "runtime-extract")
	_ = os.RemoveAll(tmp)
	if err := os.MkdirAll(tmp, 0o755); err != nil {
		fatalf("mkdir: %v", err)
	}
	if err := extract(archive, tmp); err != nil {
		fatalf("extract: %v", err)
	}
	exeName := "llama-server"
	if strings.HasSuffix(pin.Asset, ".zip") {
		exeName = "llama-server.exe"
	}
	bin := findFile(tmp, exeName)
	if bin == "" {
		fatalf("%s not found in archive", exeName)
	}
	if err := os.MkdirAll(*out, 0o755); err != nil {
		fatalf("mkdir out: %v", err)
	}
	if err := copyDir(filepath.Dir(bin), *out); err != nil {
		fatalf("copy sidecar dir: %v", err)
	}
	_ = os.Chmod(filepath.Join(*out, exeName), 0o755)
	fmt.Printf("sidecar extracted to %s\n", *out)
}

func download(url, dest string) error {
	resp, err := http.Get(url) //nolint:gosec // fixed pinned URL only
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
	_, err = io.Copy(out, resp.Body)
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

func extract(archive, dest string) error {
	if strings.HasSuffix(archive, ".zip") {
		return extractZip(archive, dest)
	}
	return extractTarGz(archive, dest)
}

func extractTarGz(archive, dest string) error {
	f, err := os.Open(archive) //nolint:gosec
	if err != nil {
		return err
	}
	defer f.Close()
	gz, err := gzip.NewReader(f)
	if err != nil {
		return err
	}
	defer gz.Close()
	tr := tar.NewReader(gz)
	for {
		hdr, err := tr.Next()
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return err
		}
		if hdr.Typeflag == tar.TypeDir {
			continue
		}
		target := filepath.Join(dest, filepath.Base(hdr.Name)) // flatten
		if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
			return err
		}
		out, err := os.Create(target) //nolint:gosec
		if err != nil {
			return err
		}
		if _, err := io.Copy(out, tr); err != nil {
			out.Close()
			return err
		}
		out.Close()
	}
}

func extractZip(archive, dest string) error {
	zr, err := zip.OpenReader(archive)
	if err != nil {
		return err
	}
	defer zr.Close()
	for _, f := range zr.File {
		if f.FileInfo().IsDir() {
			continue
		}
		target := filepath.Join(dest, filepath.Base(f.Name)) // flatten
		rc, err := f.Open()
		if err != nil {
			return err
		}
		out, err := os.Create(target) //nolint:gosec
		if err != nil {
			rc.Close()
			return err
		}
		if _, err := io.Copy(out, rc); err != nil {
			out.Close()
			rc.Close()
			return err
		}
		out.Close()
		rc.Close()
	}
	return nil
}

func findFile(root, name string) string {
	var found string
	_ = filepath.Walk(root, func(path string, info os.FileInfo, err error) error {
		if err == nil && !info.IsDir() && info.Name() == name && found == "" {
			found = path
		}
		return nil
	})
	return found
}

func copyDir(src, dst string) error {
	return filepath.Walk(src, func(path string, info os.FileInfo, err error) error {
		if err != nil {
			return err
		}
		rel, err := filepath.Rel(src, path)
		if err != nil {
			return err
		}
		target := filepath.Join(dst, rel)
		if info.IsDir() {
			return os.MkdirAll(target, 0o755)
		}
		in, err := os.Open(path) //nolint:gosec
		if err != nil {
			return err
		}
		defer in.Close()
		out, err := os.Create(target) //nolint:gosec
		if err != nil {
			return err
		}
		defer out.Close()
		_, err = io.Copy(out, in)
		return err
	})
}

func fatalf(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "[fail] "+format+"\n", args...)
	os.Exit(1)
}
