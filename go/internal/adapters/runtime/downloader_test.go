package runtime

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

func testProfileFor(payload []byte) ModelProfile {
	sum := sha256.Sum256(payload)
	return ModelProfile{
		ProfileID:      "test-artifact",
		Repo:           "org/repo",
		Revision:       "deadbeef",
		Filename:       "model.gguf",
		ExpectedSize:   int64(len(payload)),
		ExpectedSHA256: hex.EncodeToString(sum[:]),
	}
}

func TestDownloadSuccessVerifiesAndActivates(t *testing.T) {
	payload := []byte("gguf-bytes-here")
	profile := testProfileFor(payload)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Write(payload) //nolint:errcheck // test server
	}))
	defer srv.Close()

	dl := &ModelDownloader{BaseURL: srv.URL, Client: srv.Client()}
	dir := t.TempDir()
	var progressCalls int
	got, err := dl.Download(context.Background(), profile, dir, func(_, _ int64) { progressCalls++ }, nil)
	if err != nil {
		t.Fatalf("download: %v", err)
	}
	if filepath.Base(got) != "model.gguf" {
		t.Errorf("activated path wrong: %s", got)
	}
	content, rerr := os.ReadFile(got)
	if rerr != nil || string(content) != string(payload) {
		t.Errorf("activated content wrong: %v", rerr)
	}
	if !IsVerified(profile, got) {
		t.Error("successful download must mark verified")
	}
	if _, err := os.Stat(got + ".part"); !os.IsNotExist(err) {
		t.Error("part file must not survive activation")
	}
	if progressCalls == 0 {
		t.Error("final progress report expected")
	}
}

func TestDownloadVerificationFailureNeverActivates(t *testing.T) {
	payload := []byte("correct-bytes")
	profile := testProfileFor(payload)
	profile.ExpectedSHA256 = "0000000000000000000000000000000000000000000000000000000000000000"
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Write(payload) //nolint:errcheck // test server
	}))
	defer srv.Close()

	dl := &ModelDownloader{BaseURL: srv.URL, Client: srv.Client()}
	dir := t.TempDir()
	got, err := dl.Download(context.Background(), profile, dir, nil, nil)
	if !errors.Is(err, domain.ErrModelVerification) {
		t.Fatalf("pin mismatch must raise verification error: %v", err)
	}
	if got != "" {
		t.Errorf("failed verification must not return a path: %s", got)
	}
	entries, _ := os.ReadDir(dir)
	for _, e := range entries {
		if e.Name() == "model.gguf" || e.Name() == "model.gguf.part" {
			t.Errorf("no artifact or part file may survive failure: %s", e.Name())
		}
	}
}

func TestDownloadHTTPErrorCleansUp(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer srv.Close()

	dl := &ModelDownloader{BaseURL: srv.URL, Client: srv.Client()}
	dir := t.TempDir()
	_, err := dl.Download(context.Background(), testProfileFor([]byte("x")), dir, nil, nil)
	if !errors.Is(err, domain.ErrModelDownload) {
		t.Fatalf("HTTP 503 must raise download error: %v", err)
	}
	entries, _ := os.ReadDir(dir)
	if len(entries) != 0 {
		t.Errorf("failed download must leave nothing behind: %v", entries)
	}
}

func TestDownloadCancelCleansUp(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte("partial")) //nolint:errcheck // test server
	}))
	defer srv.Close()

	dl := &ModelDownloader{BaseURL: srv.URL, Client: srv.Client()}
	dir := t.TempDir()
	cancel := make(chan struct{})
	close(cancel) // already cancelled before the first read
	_, err := dl.Download(context.Background(), testProfileFor([]byte("partial")), dir, nil, cancel)
	if !errors.Is(err, domain.ErrModelDownload) {
		t.Fatalf("cancellation must raise download error: %v", err)
	}
	entries, _ := os.ReadDir(dir)
	if len(entries) != 0 {
		t.Errorf("cancelled download must clean up its part file: %v", entries)
	}
}
