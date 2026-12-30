package retrieval

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

func newFetcher(t *testing.T, handler http.HandlerFunc) (*WiktionaryFetcher, *httptest.Server) {
	t.Helper()
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)
	f := NewWiktionaryFetcher(srv.Client(), SourceEntry{
		SourceID:            "wiktionary-en",
		APIBaseURL:          srv.URL + "/w/api.php",
		LicenseID:           "CC BY-SA 4.0",
		HomepageURLTemplate: srv.URL + "/wiki/{title}",
	}, 5*time.Second, 512*1024, 2, 0) // minInterval 0 keeps tests fast; throttle logic covered separately
	return f, srv
}

func TestFetchParsesExtractAndBuildsCanonicalURL(t *testing.T) {
	var gotUA string
	f, _ := newFetcher(t, func(w http.ResponseWriter, r *http.Request) {
		gotUA = r.Header.Get("User-Agent")
		if !strings.Contains(r.URL.RawQuery, "titles=run") || !strings.Contains(r.URL.RawQuery, "explaintext=1") {
			t.Errorf("query params wrong: %s", r.URL.RawQuery)
		}
		fmt.Fprint(w, `{"query":{"pages":[{"title":"run","extract":"to move quickly\n\n\n\non foot"}]}}`)
	})
	recs, err := f.Fetch(context.Background(), domain.FetchDictionaryEvidenceRequest{Term: "run", Language: domain.EN})
	if err != nil || len(recs) != 1 {
		t.Fatalf("fetch: %v %+v", err, recs)
	}
	if gotUA != UserAgent {
		t.Errorf("stable UA must be sent per request: %q", gotUA)
	}
	// Python parity: blank runs collapse to AT MOST two blank lines (three newlines).
	if !strings.Contains(recs[0].DefinitionExcerpt, "to move quickly") || strings.Contains(recs[0].DefinitionExcerpt, "\n\n\n\n") {
		t.Errorf("excerpt normalization wrong: %q", recs[0].DefinitionExcerpt)
	}
	if !strings.HasPrefix(recs[0].SourceURL, "http") || len(recs[0].EvidenceID) != 24 {
		t.Errorf("canonical url/evidence id wrong: %+v", recs[0])
	}
	if recs[0].LicenseID != "CC BY-SA 4.0" {
		t.Errorf("license obligation must travel with content: %q", recs[0].LicenseID)
	}
}

func TestFetchNonEnglishIsHonestEmpty(t *testing.T) {
	f, _ := newFetcher(t, func(w http.ResponseWriter, _ *http.Request) {
		t.Error("non-EN must not touch the network")
	})
	recs, err := f.Fetch(context.Background(), domain.FetchDictionaryEvidenceRequest{Term: "run", Language: domain.ZH_HANS})
	if err != nil || len(recs) != 0 {
		t.Errorf("non-EN must be empty: %v %+v", err, recs)
	}
}

func TestFetchMissingPageIsHonestEmpty(t *testing.T) {
	f, _ := newFetcher(t, func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprint(w, `{"query":{"pages":[{"title":"zzz","missing":""}]}}`)
	})
	recs, err := f.Fetch(context.Background(), domain.FetchDictionaryEvidenceRequest{Term: "zzz", Language: domain.EN})
	if err != nil || len(recs) != 0 {
		t.Errorf("missing page must be empty (short-TTL negative cache): %v %+v", err, recs)
	}
}

func TestFetchRejectsRedirects(t *testing.T) {
	f, _ := newFetcher(t, func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, "/elsewhere", http.StatusFound)
	})
	_, err := f.Fetch(context.Background(), domain.FetchDictionaryEvidenceRequest{Term: "run", Language: domain.EN})
	if !errors.Is(err, domain.ErrRetrievalUnavailable) {
		t.Fatalf("redirect must raise ErrRetrievalUnavailable: %v", err)
	}
	if !strings.Contains(err.Error(), "redirect") {
		t.Errorf("message should name the redirect: %q", err.Error())
	}
}

func TestFetchEnforcesSizeCap(t *testing.T) {
	f, _ := newFetcher(t, func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprint(w, strings.Repeat("x", 600*1024)) // over the 512 KiB cap
	})
	_, err := f.Fetch(context.Background(), domain.FetchDictionaryEvidenceRequest{Term: "run", Language: domain.EN})
	if !errors.Is(err, domain.ErrRetrievalUnavailable) {
		t.Fatalf("oversize response must raise: %v", err)
	}
}

func TestNormalizeExcerptCapsAndStripsControls(t *testing.T) {
	raw := "a\x00b\x7fc\n\n\n\n\nd" + strings.Repeat("e", 100)
	got := NormalizeExcerpt(raw, 20)
	if len([]rune(got)) > 20 || !strings.HasSuffix(got, "…") {
		t.Errorf("cap+ellipsis wrong: %q", got)
	}
	if strings.ContainsAny(got, "\x00\x7f") {
		t.Error("control chars must be stripped")
	}
}
