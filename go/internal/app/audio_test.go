package app

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

type fakeAudioFetcher struct {
	clips      []domain.AudioClip
	downloads  map[string][]byte // variant → bytes; missing variant fails honestly
	fetchCalls int
}

func (f *fakeAudioFetcher) FetchClips(_ string, _ domain.Language) ([]domain.AudioClip, error) {
	f.fetchCalls++
	return f.clips, nil
}

func (f *fakeAudioFetcher) Download(clip domain.AudioClip) ([]byte, error) {
	data, ok := f.downloads[clip.Variant]
	if !ok {
		return nil, fmt.Errorf("%w: variant unavailable", domain.ErrRetrievalUnavailable)
	}
	return data, nil
}

type fakeAudioStore struct {
	variants map[string][]string // headword → variants
	clips    map[string]domain.AudioClip
	saved    []domain.AudioClip
}

func (s *fakeAudioStore) ListAudioVariants(headword string, _ domain.Language) ([]string, error) {
	return s.variants[headword], nil
}

func (s *fakeAudioStore) GetAudioClip(headword string, _ domain.Language, variant string) (*domain.AudioClip, bool, error) {
	key := headword + "/" + variant
	clip, ok := s.clips[key]
	if !ok {
		return nil, false, nil
	}
	return &clip, true, nil
}

func (s *fakeAudioStore) SaveAudioClip(clip domain.AudioClip) error {
	s.saved = append(s.saved, clip)
	s.variants[clip.Headword] = append(s.variants[clip.Headword], clip.Variant)
	s.clips[clip.Headword+"/"+clip.Variant] = clip
	return nil
}

func TestPronunciationsCachedReplayIsZeroNetwork(t *testing.T) {
	dir := t.TempDir()
	store := &fakeAudioStore{variants: map[string][]string{"run": {"us"}}, clips: map[string]domain.AudioClip{}}
	path := filepath.Join(dir, "run-en-us.ogg")
	if err := os.WriteFile(path, []byte("ogg"), 0o644); err != nil {
		t.Fatal(err)
	}
	// Filename drives the on-disk name via PathFor; store it before persisting.
	clip := domain.AudioClip{Headword: "run", Language: "en", Variant: "us", Filename: "run-en-us.ogg"}
	if err := store.SaveAudioClip(clip); err != nil {
		t.Fatal(err)
	}

	fetcher := &fakeAudioFetcher{downloads: map[string][]byte{"us": []byte("x")}}
	c := NewPronunciationCoordinator(fetcher, store, &RetrievalPolicy{Enabled: true}, dir)
	got, err := c.Pronunciations(context.Background(), "run", domain.EN)
	if err != nil {
		t.Fatalf("pronunciations: %v", err)
	}
	if fetcher.fetchCalls != 0 {
		t.Errorf("cached replay must touch zero network: %d calls", fetcher.fetchCalls)
	}
	if len(got) != 1 || got[0].LocalPath == nil || *got[0].LocalPath != path {
		t.Errorf("cached clip with local path wrong: %+v", got)
	}
	if !got[0].Cached {
		t.Error("replay clip must be marked cached so the process log can say so")
	}
}

func TestPronunciationsConsentGateBlocksEverything(t *testing.T) {
	dir := t.TempDir()
	store := &fakeAudioStore{variants: map[string][]string{}, clips: map[string]domain.AudioClip{}}
	fetcher := &fakeAudioFetcher{downloads: map[string][]byte{"us": []byte("x")}}
	c := NewPronunciationCoordinator(fetcher, store, &RetrievalPolicy{Enabled: false}, dir)
	got, err := c.Pronunciations(context.Background(), "run", domain.EN)
	if err != nil || len(got) != 0 {
		t.Errorf("disabled consent must yield honest empty: %v %+v", err, got)
	}
	if fetcher.fetchCalls != 0 {
		t.Error("disabled consent must not fetch")
	}
}

func TestPronunciationsDownloadsAndPersistsPerVariant(t *testing.T) {
	dir := t.TempDir()
	store := &fakeAudioStore{variants: map[string][]string{}, clips: map[string]domain.AudioClip{}}
	fetcher := &fakeAudioFetcher{
		clips: []domain.AudioClip{
			{Headword: "run", Language: "en", Variant: "us", Filename: "En-us-run.ogg"},
			{Headword: "run", Language: "en", Variant: "uk", Filename: "En-uk-run.ogg"}, // no bytes → skipped honestly
		},
		downloads: map[string][]byte{"us": []byte("ogg-bytes")},
	}
	c := NewPronunciationCoordinator(fetcher, store, &RetrievalPolicy{Enabled: true}, dir)
	got, err := c.Pronunciations(context.Background(), "run", domain.EN)
	if err != nil {
		t.Fatalf("pronunciations: %v", err)
	}
	if len(got) != 1 || got[0].Variant != "us" {
		t.Fatalf("only the downloadable variant may surface: %+v", got)
	}
	if len(store.saved) != 1 || store.saved[0].SHA256 == "" {
		t.Errorf("clip must be persisted with hash: %+v", store.saved)
	}
	if _, err := os.Stat(*got[0].LocalPath); err != nil {
		t.Errorf("audio file must exist on disk: %v", err)
	}
}

func TestPronunciationsUnavailableWithoutWiring(t *testing.T) {
	c := NewPronunciationCoordinator(nil, nil, &RetrievalPolicy{Enabled: true}, t.TempDir())
	got, err := c.Pronunciations(context.Background(), "run", domain.EN)
	if err != nil || len(got) != 0 {
		t.Errorf("unwired coordinator must be honest empty: %v %+v", err, got)
	}
}

func TestPronunciationsSecondCallUsesCache(t *testing.T) {
	// Regression: the fetcher returns clips without Headword/Language, so the
	// cache row was stored with empty keys and every call re-fetched.
	dir := t.TempDir()
	store := &fakeAudioStore{variants: map[string][]string{}, clips: map[string]domain.AudioClip{}}
	fetcher := &fakeAudioFetcher{
		clips:     []domain.AudioClip{{Variant: "us", Filename: "run-en-us.ogg"}},
		downloads: map[string][]byte{"us": []byte("ogg")},
	}
	c := NewPronunciationCoordinator(fetcher, store, &RetrievalPolicy{Enabled: true}, dir)
	first, err := c.Pronunciations(context.Background(), "run", domain.EN)
	if err != nil || len(first) != 1 {
		t.Fatalf("first call: %v %+v", err, first)
	}
	if fetcher.fetchCalls != 1 {
		t.Fatalf("first call must fetch once: %d", fetcher.fetchCalls)
	}
	second, err := c.Pronunciations(context.Background(), "run", domain.EN)
	if err != nil || len(second) != 1 {
		t.Fatalf("second call: %v %+v", err, second)
	}
	if fetcher.fetchCalls != 1 {
		t.Errorf("second call must replay from cache (no fetch): calls=%d", fetcher.fetchCalls)
	}
	if second[0].Headword != "run" || second[0].Language != "en" {
		t.Errorf("stored clip must carry headword+language: %+v", second[0])
	}
}
