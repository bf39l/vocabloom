// Pronunciation-audio orchestration (ADR-0007): cache-first — when preferred
// variants are already stored the call returns from disk with ZERO network traffic;
// clearing history or bookmarks never forces a re-fetch because audio lives in its
// own table + files under user-data.
package app

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"strings"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

// PreferredVariants are surfaced first; both cached ⇒ no network at all.
var PreferredVariants = []string{"uk", "us"}

// AudioFetcher is the port for pronunciation sources (Wiktionary/Wikimedia).
type AudioFetcher interface {
	FetchClips(headword string, language domain.Language) ([]domain.AudioClip, error)
	Download(clip domain.AudioClip) ([]byte, error)
}

// AudioStore is the slice of storage the coordinator needs.
type AudioStore interface {
	ListAudioVariants(headword string, language domain.Language) ([]string, error)
	GetAudioClip(headword string, language domain.Language, variant string) (*domain.AudioClip, bool, error)
	SaveAudioClip(clip domain.AudioClip) error
}

// PronunciationCoordinator resolves clips cache-first under the §8 consent gate.
type PronunciationCoordinator struct {
	fetcher  AudioFetcher
	store    AudioStore
	policy   *RetrievalPolicy
	audioDir string
}

func NewPronunciationCoordinator(fetcher AudioFetcher, store AudioStore, policy *RetrievalPolicy, audioDir string) *PronunciationCoordinator {
	return &PronunciationCoordinator{fetcher: fetcher, store: store, policy: policy, audioDir: audioDir}
}

// Enabled reports the consent state; callers mutate the policy on their own loop.
func (c *PronunciationCoordinator) Enabled() bool { return c.policy != nil && c.policy.Enabled }

// SetEnabled flips the §8 opt-in gate.
func (c *PronunciationCoordinator) SetEnabled(value bool) {
	if c.policy != nil {
		c.policy.Enabled = value
	}
}

// Pronunciations returns cached clips first; honest empty when unavailable or unverified.
func (c *PronunciationCoordinator) Pronunciations(_ context.Context, headword string, language domain.Language) ([]domain.AudioClip, error) {
	if c.fetcher == nil || c.store == nil {
		return nil, nil
	}
	if c.policy != nil && !c.policy.Enabled {
		return nil, nil // §8 opt-in gate
	}

	cachedVariants, err := c.store.ListAudioVariants(headword, language)
	if err != nil {
		return nil, err
	}
	if len(cachedVariants) > 0 {
		// Zero-network replay once ANY clip is on disk: stability over freshness
		// for audio (user decision 2026-12-29).
		var clips []domain.AudioClip
		for _, variant := range PreferredVariants {
			stored, ok, err := c.store.GetAudioClip(headword, language, variant)
			if err != nil || !ok || stored == nil {
				continue
			}
			path := c.PathFor(headword, language, variant, stored.Filename)
			if isFileLocal(path) {
				clip := *stored
				clip.LocalPath = &path
				clip.Cached = true
				clips = append(clips, clip)
			}
		}
		return clips, nil
	}

	fetched, err := c.fetcher.FetchClips(headword, language)
	if err != nil {
		return nil, nil // failures are never cached and never invented
	}

	var out []domain.AudioClip
	for _, clip := range fetched {
		stored, ok, err := c.store.GetAudioClip(headword, language, clip.Variant)
		path := c.PathFor(headword, language, clip.Variant, clip.Filename)
		if err == nil && ok && stored != nil && isFileLocal(path) {
			clip.LocalPath = &path
			out = append(out, clip)
			continue
		}
		data, derr := c.fetcher.Download(clip)
		if derr != nil {
			continue // skip this variant honestly; others may still work
		}
		sum := sha256.Sum256(data)
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			return nil, err
		}
		if err := os.WriteFile(path, data, 0o644); err != nil { //nolint:gosec // audio clip under user-data
			return nil, err
		}
		// The fetcher resolves Commons metadata only: the cache row must carry the
		// lookup's headword + language or ListAudioVariants never matches on replay.
		clip.Headword = headword
		clip.Language = string(language)
		clip.SHA256 = hex.EncodeToString(sum[:])
		clip.Ext = filepath.Ext(path)
		if serr := c.store.SaveAudioClip(clip); serr != nil {
			return nil, serr
		}
		clip.LocalPath = &path
		out = append(out, clip)
	}
	return out, nil
}

// PathFor is the deterministic on-disk location for a clip.
func (c *PronunciationCoordinator) PathFor(headword string, language domain.Language, variant, filename string) string {
	suffix := filepath.Ext(filename)
	if suffix == "" {
		suffix = ".ogg"
	}
	var safe strings.Builder
	for _, ch := range headword {
		if (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9') || ch == '-' || ch == '_' {
			safe.WriteRune(ch)
		} else {
			safe.WriteByte('_')
		}
		if safe.Len() >= 64 {
			break
		}
	}
	return filepath.Join(c.audioDir, safe.String()+"-"+string(language)+"-"+variant+suffix)
}

func isFileLocal(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}
