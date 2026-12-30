package retrieval

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

// UserAgent is the stable documented UA per Wikimedia policy — identifies the app
// and purpose; sent per request even when an injected client carries other headers.
const UserAgent = "Vocabloom/0.2-dev (offline-first local dictionary; bounded lookup tool)"

var redirectStatuses = map[int]bool{301: true, 302: true, 303: true, 307: true, 308: true}

// NormalizeExcerpt normalises an untrusted extract: strips control chars (except
// tab/newline), collapses blank runs to at most two, caps length with an ellipsis.
// Never interpreted as anything but reference data (§8).
func NormalizeExcerpt(raw string, maxLength int) string {
	var cleaned strings.Builder
	for _, ch := range raw {
		if ch == '\t' || ch == '\n' || (ch >= 0x20 && !(ch >= 0x7F && ch <= 0x9F)) {
			cleaned.WriteRune(ch)
		}
	}
	var collapsed []string
	blankRun := 0
	for _, line := range strings.Split(cleaned.String(), "\n") {
		line = strings.TrimRight(line, " \t\r")
		if strings.TrimSpace(line) != "" {
			blankRun = 0
			collapsed = append(collapsed, line)
		} else {
			blankRun++
			if blankRun <= 2 {
				collapsed = append(collapsed, "")
			}
		}
	}
	text := strings.TrimSpace(strings.Join(collapsed, "\n"))
	if len(text) > maxLength {
		text = strings.TrimRight(text[:maxLength-1], " \t\r") + "…"
	}
	return text
}

// WiktionaryFetcher is the ports.EvidenceFetcher implementation for English
// Wiktionary with bounded budgets (§8/§14): no unbounded retry, capped parser
// memory, throttled requests, redirects rejected.
type WiktionaryFetcher struct {
	source      SourceEntry
	client      *http.Client // injectable for tests (httptest); nil builds a default one
	maxBytes    int64
	maxAttempts int
	minInterval time.Duration

	mu        sync.Mutex
	lastFetch time.Time
	nowFn     func() time.Time
	sleepFn   func(time.Duration)
}

var _ interface {
	SourceID() string
	Fetch(ctx context.Context, req domain.FetchDictionaryEvidenceRequest) ([]domain.EvidenceRecord, error)
} = (*WiktionaryFetcher)(nil)

func NewWiktionaryFetcher(client *http.Client, source SourceEntry, timeout time.Duration, maxBytes int64, maxAttempts int, minInterval time.Duration) *WiktionaryFetcher {
	if client == nil {
		client = &http.Client{Timeout: timeout}
	}
	return &WiktionaryFetcher{
		source:      source,
		client:      client,
		maxBytes:    maxBytes,
		maxAttempts: max(1, maxAttempts),
		minInterval: minInterval,
		nowFn:       time.Now,
		sleepFn:     time.Sleep,
	}
}

func (f *WiktionaryFetcher) SourceID() string { return f.source.SourceID }

// Fetch returns bounded evidence for one term; empty slice when unverified or
// non-English (V1 covers English Wiktionary only — never guess).
func (f *WiktionaryFetcher) Fetch(ctx context.Context, req domain.FetchDictionaryEvidenceRequest) ([]domain.EvidenceRecord, error) {
	if req.Language != domain.EN {
		return nil, nil
	}
	payload, err := f.getBoundedJSON(ctx, f.buildURL(req.Term))
	if err != nil {
		return nil, err
	}

	query, ok := payload["query"].(map[string]any)
	if !ok {
		return nil, nil
	}
	pagesRaw, ok := query["pages"].([]any)
	if !ok || len(pagesRaw) == 0 {
		return nil, nil
	}
	page, ok := pagesRaw[0].(map[string]any)
	if !ok {
		return nil, nil
	}

	title, _ := page["title"].(string)
	if title == "" {
		title = req.Term
	}
	extract, isStr := page["extract"].(string)
	missing, _ := page["missing"].(bool)
	if missing || !isStr || extract == "" {
		return nil, nil // negative signal — caller caches with a short TTL (§12)
	}

	excerpt := NormalizeExcerpt(extract, 2000)
	if excerpt == "" {
		return nil, nil
	}

	sum := sha256.Sum256([]byte(f.source.SourceID + "\x00" + req.Term))
	evidenceID := hex.EncodeToString(sum[:])[:24]
	canonicalURL := strings.ReplaceAll(f.source.HomepageURLTemplate, "{title}", url.QueryEscape(title))

	return []domain.EvidenceRecord{{
		EvidenceID:        evidenceID,
		SourceID:          f.source.SourceID,
		EntryTitle:        truncateRunes(title, 256),
		SourceURL:         canonicalURL,
		RetrievedAtUTC:    time.Now().UTC().Format("2006-01-02T15:04:05Z"),
		LicenseID:         f.source.LicenseID,
		DefinitionExcerpt: excerpt,
	}}, nil
}

func truncateRunes(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n])
}

// buildURL derives the request URL from the fixed registry entry + encoded term only.
func (f *WiktionaryFetcher) buildURL(term string) string {
	params := url.Values{}
	params.Set("action", "query")
	params.Set("prop", "extracts")
	params.Set("explaintext", "1")
	params.Set("format", "json")
	params.Set("formatversion", "2")
	params.Set("redirects", "1")
	params.Set("exlimit", "1")
	params.Set("titles", term)
	u := f.source.APIBaseURL + "?" + params.Encode()
	if !strings.HasPrefix(u, f.source.APIBaseURL) { // defence in depth
		panic("URL outside registered source")
	}
	return u
}

// getBoundedJSON GETs with throttling, bounded retries/backoff and a size cap.
func (f *WiktionaryFetcher) getBoundedJSON(ctx context.Context, rawURL string) (map[string]any, error) {
	var lastErr error
	for attempt := 1; attempt <= f.maxAttempts; attempt++ {
		if attempt > 1 {
			backoff := time.Duration(float64(500*time.Millisecond) * float64(attempt-1)) // bounded backoff
			f.sleepFn(backoff)
		}
		payload, err := f.fetchOnce(ctx, rawURL)
		if err == nil {
			return payload, nil
		}
		lastErr = err
	}
	return nil, fmt.Errorf("evidence fetch failed after %d attempts: %w", f.maxAttempts, lastErr)
}

func (f *WiktionaryFetcher) fetchOnce(ctx context.Context, rawURL string) (map[string]any, error) {
	f.mu.Lock()
	wait := f.minInterval - f.nowFn().Sub(f.lastFetch)
	if wait > 0 {
		f.sleepFn(wait)
	}
	f.lastFetch = f.nowFn()
	f.mu.Unlock()

	req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
	if err != nil {
		return nil, fmt.Errorf("%w: network error: %v", domain.ErrRetrievalUnavailable, err)
	}
	req.Header.Set("User-Agent", UserAgent)

	resp, err := f.client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("%w: network error: %v", domain.ErrRetrievalUnavailable, err)
	}
	defer resp.Body.Close()

	if redirectStatuses[resp.StatusCode] {
		return nil, fmt.Errorf("%w: unexpected redirect (%d) rejected", domain.ErrRetrievalUnavailable, resp.StatusCode)
	}
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("%w: HTTP %d from source API", domain.ErrRetrievalUnavailable, resp.StatusCode)
	}

	// Size cap while streaming (bounded parser memory).
	limited := io.LimitReader(resp.Body, f.maxBytes+1)
	body, rerr := io.ReadAll(limited)
	if rerr != nil {
		return nil, fmt.Errorf("%w: network error: %v", domain.ErrRetrievalUnavailable, rerr)
	}
	if int64(len(body)) > f.maxBytes {
		return nil, fmt.Errorf("%w: response exceeds size cap (bounded parser memory)", domain.ErrRetrievalUnavailable)
	}

	var payload map[string]any
	if uerr := json.Unmarshal(body, &payload); uerr != nil {
		return nil, fmt.Errorf("%w: malformed JSON from source API", domain.ErrRetrievalUnavailable)
	}
	return payload, nil
}
