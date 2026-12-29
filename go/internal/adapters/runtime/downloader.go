package runtime

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

const (
	progressStepBytes = 4 * 1024 * 1024 // bounds UI signal volume on multi-GB files
	chunkBytes        = 1 << 20
)

// ProgressCallback reports (downloaded, total) bytes; throttled by the downloader.
type ProgressCallback func(downloaded, total int64)

// ModelDownloader fetches a pinned artifact with verify-before-activate semantics:
// URLs are built ONLY from manifest pins; nothing user- or model-supplied reaches
// the network layer (§10). The HuggingFace resolve→CDN redirect is expected here.
type ModelDownloader struct {
	// BaseURL overrides the artifact origin; empty means the pinned HuggingFace
	// host. Tests point it at an httptest server — production never sets it, so
	// URLs remain built ONLY from manifest pins (§10).
	BaseURL string
	// Client is injectable for tests (httptest server); nil builds a default one
	// with redirects followed per download.
	Client *http.Client
}

// Download streams profile into targetDir and returns the activated path. It raises
// domain.ErrModelDownload for network/IO/cancellation failures and
// domain.ErrModelVerification when the artifact does not match its pin (never
// activated in that case). Interrupted downloads clean up their partial file.
func (d *ModelDownloader) Download(ctx context.Context, profile ModelProfile, targetDir string, onProgress ProgressCallback, cancel <-chan struct{}) (string, error) {
	baseURL := d.BaseURL
	if baseURL == "" {
		baseURL = "https://huggingface.co" // pinned origin; pins supply repo+revision+filename only
	}
	url := fmt.Sprintf("%s/%s/resolve/%s/%s", baseURL, profile.Repo, profile.Revision, profile.Filename)
	if err := os.MkdirAll(targetDir, 0o755); err != nil {
		return "", &domain.ModelDownloadError{Msg: fmt.Sprintf("create target dir: %v", err)}
	}
	finalPath := filepath.Join(targetDir, profile.Filename)
	partPath := finalPath + ".part"

	client := d.Client
	if client == nil {
		client = &http.Client{} // redirects followed by default (pinned origin)
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return "", &domain.ModelDownloadError{Msg: fmt.Sprintf("build request: %v", err)}
	}
	resp, err := client.Do(req)
	if err != nil {
		os.Remove(partPath)
		return "", &domain.ModelDownloadError{Msg: fmt.Sprintf("artifact download failed: %v", err)}
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		os.Remove(partPath)
		return "", &domain.ModelDownloadError{Msg: fmt.Sprintf("HTTP %d from artifact host", resp.StatusCode)}
	}

	f, err := os.OpenFile(partPath, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o644) //nolint:gosec // model artifact path under user data
	if err != nil {
		os.Remove(partPath)
		return "", &domain.ModelDownloadError{Msg: fmt.Sprintf("open part file: %v", err)}
	}

	downloaded := int64(0)
	nextReport := int64(progressStepBytes)
	buf := make([]byte, chunkBytes)
	cleanup := true
	defer func() {
		f.Close()
		if cleanup {
			os.Remove(partPath) // §10: interrupted downloads clean up their partial file
		}
	}()

	for {
		select {
		case <-ctx.Done():
			return "", &domain.ModelDownloadError{Msg: "download cancelled"}
		case <-cancel:
			return "", &domain.ModelDownloadError{Msg: "download cancelled"}
		default:
		}
		n, rerr := resp.Body.Read(buf)
		if n > 0 {
			if _, werr := f.Write(buf[:n]); werr != nil {
				return "", &domain.ModelDownloadError{Msg: fmt.Sprintf("write part file: %v", werr)}
			}
			downloaded += int64(n)
			if onProgress != nil && downloaded >= nextReport {
				onProgress(downloaded, profile.ExpectedSize)
				nextReport = downloaded + progressStepBytes
			}
		}
		if errors.Is(rerr, io.EOF) {
			break
		}
		if rerr != nil {
			return "", &domain.ModelDownloadError{Msg: fmt.Sprintf("artifact download failed: %v", rerr)}
		}
	}

	// Verify BEFORE activation (§10): size + SHA-256 against the pin.
	if !Verify(profile, partPath) {
		return "", &domain.ModelVerificationError{Msg: fmt.Sprintf("%s: downloaded artifact failed verification", profile.ProfileID)}
	}
	if onProgress != nil {
		onProgress(profile.ExpectedSize, profile.ExpectedSize)
	}
	if err := f.Close(); err != nil {
		return "", &domain.ModelDownloadError{Msg: fmt.Sprintf("close part file: %v", err)}
	}
	cleanup = false // ownership transferred to the rename below
	if err := os.Rename(partPath, finalPath); err != nil {
		os.Remove(partPath)
		return "", &domain.ModelDownloadError{Msg: fmt.Sprintf("activate artifact: %v", err)}
	}
	if err := MarkVerified(profile, finalPath); err != nil {
		return "", &domain.ModelDownloadError{Msg: fmt.Sprintf("mark verified: %v", err)}
	}
	return finalPath, nil
}
