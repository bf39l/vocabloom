// Package modelmgmt implements the settings-UI model management surface over the
// pinned manifest + streaming downloader. Path resolution is injected by the
// composition root so this adapter never imports application-layer policy
// (dependency direction stays inward, plan §3 rule 1).
package modelmgmt

import (
	"context"

	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
	"github.com/bf39l/vocabloom/go/internal/domain"
)

// PathFor resolves a profile's artifact location; injected from the composition root.
type PathFor func(profileID string) (runtime.ModelProfile, string, bool)

// Manager exposes status/verify/download for one pinned registry.
type Manager struct {
	pathFor    PathFor
	downloader *runtime.ModelDownloader
}

func NewManager(pathFor PathFor, downloader *runtime.ModelDownloader) *Manager {
	return &Manager{pathFor: pathFor, downloader: downloader}
}

// Status is the fast stat+marker integrity snapshot (never hashes).
func (m *Manager) Status(profileID string) (runtime.ArtifactStatus, error) {
	profile, path, ok := m.pathFor(profileID)
	if !ok {
		return runtime.ArtifactStatus{ProfileID: profileID, State: runtime.StateMissing}, nil
	}
	return runtime.ArtifactStatusOf(profile, path), nil
}

// Verify runs the full SHA-256 pass against the manifest pin.
func (m *Manager) Verify(_ context.Context, profileID string) (bool, error) {
	profile, path, ok := m.pathFor(profileID)
	if !ok {
		return false, nil // honest: nothing installed to verify
	}
	return runtime.Verify(profile, path), nil
}

// Download streams the pinned artifact with verify-before-activate semantics.
func (m *Manager) Download(ctx context.Context, profileID, targetDir string, onProgress func(done, total int64), cancel <-chan struct{}) (string, error) {
	profile, _, ok := m.pathFor(profileID)
	if !ok {
		return "", &domain.ModelVerificationError{Msg: "unknown profile " + profileID}
	}
	dl := m.downloader
	if dl == nil {
		dl = &runtime.ModelDownloader{}
	}
	return dl.Download(ctx, profile, targetDir, onProgress, cancel)
}
