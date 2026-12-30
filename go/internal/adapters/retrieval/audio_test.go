package retrieval

import (
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

func TestNormalizeVariantAndDerived(t *testing.T) {
	cases := map[string]string{
		"US":                "us",
		"southern england":  "gb",
		"":                  "en",
		"yarn-ish-hint-16c": "en", // unmappable long hint degrades honestly
	}
	for in, want := range cases {
		if got := NormalizeVariant(in); got != want {
			t.Errorf("NormalizeVariant(%q) = %q, want %q", in, got, want)
		}
	}
	if got := DerivedVariant("En-us-world.ogg"); got != "us" {
		t.Errorf("derived variant wrong: %q", got)
	}
	if got := DerivedVariant("Canada-word.ogg"); got != "" {
		t.Errorf("substring false positive must not match: %q", got)
	}
}

func TestParseAudioTemplatesFirstPerVariantWins(t *testing.T) {
	wikitext := "{{audio|en|File:En-uk-hello.ogg|a=UK}} and {{audio|en|En-us-hello.ogg|a=GA}} plus {{audio|fr|Fichier:Fr-bonjour.ogg}}"
	got := ParseAudioTemplates(wikitext, domain.EN)
	if len(got) != 2 || got["uk"] != "En-uk-hello.ogg" || got["us"] != "En-us-hello.ogg" {
		t.Errorf("parse wrong: %+v", got)
	}
}

func TestFetchClipsEndToEndAndDownloadCap(t *testing.T) {
	wikitext := "{{audio|en|File:En-us-world.ogg}}"

	// TLS server: the fetcher only accepts https:// media URLs (§8 discipline),
	// and its client must trust this test cert.
	mediaSrv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte("ogg-bytes"))
	}))
	defer mediaSrv.Close()

	commonsSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !strings.Contains(r.URL.RawQuery, "imageinfo") {
			return
		}
		body := fmt.Sprintf(
			`{"query":{"pages":[{"imageinfo":[{"url":"%s/world.ogg","extmetadata":{"LicenseShortName":{"value":"<a href=\"x\">CC BY-SA 4.0</a>"},"Artist":{"value":"Jane Doe"}}}]}]}}`,
			mediaSrv.URL,
		)
		_, _ = fmt.Fprint(w, body)
	}))
	defer commonsSrv.Close()

	wiktionarySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		body := fmt.Sprintf(`{"query":{"pages":[{"revisions":[{"slots":{"main":{"content":%q}}}]}]}}`, wikitext)
		_, _ = fmt.Fprint(w, body)
	}))
	defer wiktionarySrv.Close()

	f := NewPronunciationAudioFetcher(mediaSrv.Client(),
		SourceEntry{APIBaseURL: wiktionarySrv.URL + "/w/api.php"},
		SourceEntry{APIBaseURL: commonsSrv.URL + "/w/api.php"},
		5*time.Second, 512*1024, MaxAudioBytes, 2, 0)

	clips, err := f.FetchClips("world", domain.EN)
	if err != nil || len(clips) != 1 {
		t.Fatalf("fetch clips: %v %+v", err, clips)
	}
	if clips[0].Variant != "us" || clips[0].LicenseShort != "CC BY-SA 4.0" {
		t.Errorf("clip metadata wrong: %+v", clips[0])
	}
	if clips[0].Artist == nil || *clips[0].Artist != "Jane Doe" {
		t.Errorf("artist tag-strip wrong: %v", clips[0].Artist)
	}

	bigSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write(make([]byte, MaxAudioBytes+10))
	}))
	defer bigSrv.Close()
	_, err = f.Download(domain.AudioClip{SourceURL: bigSrv.URL + "/big.ogg"})
	if !errors.Is(err, domain.ErrRetrievalUnavailable) {
		t.Fatalf("oversize audio must raise: %v", err)
	}
}

func TestFetchClipsNonEnglishHonestEmpty(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		t.Error("non-EN must not touch the network")
	}))
	defer srv.Close()
	f := NewPronunciationAudioFetcher(nil,
		SourceEntry{APIBaseURL: srv.URL}, SourceEntry{APIBaseURL: srv.URL},
		5*time.Second, 1024, MaxAudioBytes, 1, 0)
	clips, err := f.FetchClips("world", domain.ZH_HANS)
	if err != nil || len(clips) != 0 {
		t.Errorf("non-EN must be empty: %v %+v", err, clips)
	}
}
