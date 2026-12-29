// Pronunciation-audio retrieval from Wiktionary wikitext + Commons metadata
// (ADR-0007). Wiktionary entries carry {{audio|lang|File.ogg|a=UK}} templates
// linking human recordings on Wikimedia Commons; this fetcher parses those
// templates, resolves each file's direct URL and per-file license/artist via the
// Commons imageinfo API, and downloads bytes under a bounded cap. Same §8
// discipline as evidence retrieval: fixed-registry URLs only, stable user agent,
// throttling, bounded retries, size caps, redirect rejection, honest empty results.
package retrieval

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

// MaxAudioBytes: recordings are short; anything larger is not a word pronunciation.
const MaxAudioBytes = 2 * 1024 * 1024

var audioTemplateRe = regexp.MustCompile(`\{\{audio\|([^{}]*?)\}\}`)
var tagStripRe = regexp.MustCompile(`<[^>]+>`)

// PreferredVariants are surfaced first when present (user decision 2026-12-27).
var PreferredVariants = []string{"uk", "us"}

// accentTokens: locale tokens recognized inside Commons filenames (En-us-word.ogg).
var accentTokens = map[string]bool{
	"us": true, "gb": true, "uk": true, "au": true, "ca": true, "nz": true,
	"ie": true, "za": true, "in": true,
}

// accentAliases: descriptive a= hints mapped to display codes; only unambiguous
// names. An unmappable hint degrades to "en" rather than failing validation.
var accentAliases = map[string]string{
	"southern england": "gb", "england": "gb", "britain": "gb", "united kingdom": "gb",
	"america": "us", "united states": "us",
}

// NormalizeVariant coerces any accent hint to a displayable code (≤8 chars, never
// empty): known tokens pass through, unambiguous aliases map, anything else becomes
// "en" — the clip still surfaces, labelled honestly as plain English.
func NormalizeVariant(raw string) string {
	low := strings.ToLower(strings.TrimSpace(raw))
	if accentTokens[low] {
		return low
	}
	if mapped, ok := accentAliases[low]; ok {
		return mapped
	}
	return "en"
}

// DerivedVariant reads the accent code from the filename's locale token (token-
// splitting avoids substring false positives: 'Canada-word' must not read as CA).
func DerivedVariant(filename string) string {
	stem := filename
	if i := strings.LastIndex(stem, "."); i >= 0 {
		stem = stem[:i]
	}
	for _, token := range regexp.MustCompile(`[-_.]`).Split(stem, -1) {
		low := strings.ToLower(token)
		if accentTokens[low] {
			return low
		}
	}
	return ""
}

// ParseAudioTemplates maps accent variant → first Commons filename for one
// language's entries. Malformed templates are skipped, never guessed at; the first
// file per variant wins (entries alternate speakers; first is conventional primary).
func ParseAudioTemplates(wikitext string, language domain.Language) map[string]string {
	found := map[string]string{}
	for _, match := range audioTemplateRe.FindAllStringSubmatch(wikitext, -1) {
		fields := strings.Split(match[1], "|")
		if len(fields) < 2 {
			continue
		}
		lang := strings.TrimSpace(fields[0])
		filename := strings.TrimSpace(fields[1])
		if !strings.EqualFold(lang, string(language)) || filename == "" {
			continue
		}
		hint := ""
		for _, f := range fields[2:] {
			f = strings.TrimSpace(f)
			if strings.HasPrefix(f, "a=") {
				hint = f[2:]
				break
			}
		}
		variant := NormalizeVariant(orEmpty(DerivedVariant(filename), hint))
		if _, exists := found[variant]; !exists {
			found[variant] = strings.TrimPrefix(filename, "File:")
		}
	}
	return found
}

func orEmpty(primary, fallback string) string {
	if primary != "" {
		return primary
	}
	return fallback
}

// PronunciationAudioFetcher is the bounded fetcher for pronunciation clips.
type PronunciationAudioFetcher struct {
	wiktionary SourceEntry
	commons    SourceEntry
	client     *http.Client // injectable for tests (httptest)

	maxResponseBytes int64
	maxAudioBytes    int64
	maxAttempts      int
	minInterval      time.Duration

	mu        sync.Mutex
	lastFetch time.Time
	nowFn     func() time.Time
	sleepFn   func(time.Duration)
}

var _ interface {
	FetchClips(headword string, language domain.Language) ([]domain.AudioClip, error)
	Download(clip domain.AudioClip) ([]byte, error)
} = (*PronunciationAudioFetcher)(nil)

func NewPronunciationAudioFetcher(client *http.Client, wiktionary, commons SourceEntry, timeout time.Duration, maxResponseBytes, maxAudioBytes int64, maxAttempts int, minInterval time.Duration) *PronunciationAudioFetcher {
	if client == nil {
		client = &http.Client{Timeout: timeout}
	}
	return &PronunciationAudioFetcher{
		wiktionary:       wiktionary,
		commons:          commons,
		client:           client,
		maxResponseBytes: maxResponseBytes,
		maxAudioBytes:    maxAudioBytes,
		maxAttempts:      max(1, maxAttempts),
		minInterval:      minInterval,
		nowFn:            time.Now,
		sleepFn:          time.Sleep,
	}
}

// FetchClips returns metadata-only clips in preferred order; empty when nothing is
// verifiable. Non-English languages yield honest empties (V1 scope).
func (f *PronunciationAudioFetcher) FetchClips(headword string, language domain.Language) ([]domain.AudioClip, error) {
	if language != domain.EN {
		return nil, nil
	}
	params := url.Values{}
	params.Set("action", "query")
	params.Set("titles", headword)
	params.Set("prop", "revisions")
	params.Set("rvprop", "content")
	params.Set("rvslots", "main")
	params.Set("formatversion", "2")
	params.Set("format", "json")

	payload, err := f.getBoundedJSON(context.Background(), f.wiktionary.APIBaseURL+"?"+params.Encode())
	if err != nil {
		return nil, err
	}
	wikitext := extractWikitext(payload)
	if wikitext == "" {
		return nil, nil
	}

	parsed := ParseAudioTemplates(wikitext, language)
	var ordered []string
	for _, v := range PreferredVariants {
		if _, ok := parsed[v]; ok {
			ordered = append(ordered, v)
		}
	}
	rest := make([]string, 0, len(parsed))
	for v := range parsed {
		if !containsStr(PreferredVariants, v) {
			rest = append(rest, v)
		}
	}
	sort.Strings(rest)
	ordered = append(ordered, rest...)

	var clips []domain.AudioClip
	for _, variant := range ordered {
		clip, err := f.resolveClip(context.Background(), variant, parsed[variant])
		if err != nil {
			return nil, err
		}
		if clip != nil {
			clips = append(clips, *clip)
		}
	}
	return clips, nil
}

func containsStr(list []string, s string) bool {
	for _, v := range list {
		if v == s {
			return true
		}
	}
	return false
}

// Download performs the bounded byte fetch for one resolved clip.
func (f *PronunciationAudioFetcher) Download(clip domain.AudioClip) ([]byte, error) {
	body, err := f.fetchOnce(context.Background(), clip.SourceURL, f.maxAudioBytes)
	if err != nil {
		return nil, err
	}
	b, ok := body.([]byte)
	if !ok {
		return nil, fmt.Errorf("%w: expected bytes from media URL", domain.ErrRetrievalUnavailable)
	}
	return b, nil
}

// resolveClip fetches Commons imageinfo metadata for one filename; nil on honest skip.
func (f *PronunciationAudioFetcher) resolveClip(ctx context.Context, variant, filename string) (*domain.AudioClip, error) {
	params := url.Values{}
	params.Set("action", "query")
	params.Set("titles", "File:"+filename)
	params.Set("prop", "imageinfo")
	params.Set("iiprop", "url|extmetadata")
	params.Set("formatversion", "2")
	params.Set("format", "json")

	u := f.commons.APIBaseURL + "?" + params.Encode()
	if !strings.HasPrefix(u, f.commons.APIBaseURL) { // defence in depth
		return nil, fmt.Errorf("%w: URL outside registered source", domain.ErrRetrievalUnavailable)
	}
	payload, err := f.getBoundedJSON(ctx, u)
	if err != nil {
		return nil, err
	}
	query, ok := payload["query"].(map[string]any)
	if !ok {
		return nil, nil
	}
	pages, ok := query["pages"].([]any)
	if !ok || len(pages) == 0 {
		return nil, nil
	}
	page, ok := pages[0].(map[string]any)
	if !ok {
		return nil, nil
	}
	infoList, ok := page["imageinfo"].([]any)
	if !ok || len(infoList) == 0 {
		return nil, nil // missing file — honest skip
	}
	info, ok := infoList[0].(map[string]any)
	if !ok {
		return nil, nil
	}
	mediaURL, _ := info["url"].(string)
	if !strings.HasPrefix(mediaURL, "https://") {
		return nil, nil
	}
	meta, _ := info["extmetadata"].(map[string]any)
	licenseShort := metaText(meta, "LicenseShortName")
	if licenseShort == "" {
		licenseShort = "unknown"
	}
	artist := metaText(meta, "Artist")

	clip := domain.AudioClip{
		Variant:      NormalizeVariant(variant),
		Filename:     truncateRunes(filename, 256),
		SourceURL:    truncateRunes(mediaURL, 512),
		LicenseShort: truncateRunes(licenseShort, 64),
	}
	if artist != "" {
		a := truncateRunes(artist, 256)
		clip.Artist = &a
	}
	return &clip, nil
}

func metaText(meta map[string]any, key string) string {
	entry, ok := meta[key].(map[string]any)
	if !ok {
		return ""
	}
	value, ok := entry["value"].(string)
	if !ok {
		return ""
	}
	// Commons metadata carries HTML fragments; strip tags for display safety.
	text := strings.TrimSpace(tagStripRe.ReplaceAllString(value, ""))
	return text
}

func extractWikitext(payload map[string]any) string {
	query, ok := payload["query"].(map[string]any)
	if !ok {
		return ""
	}
	pages, ok := query["pages"].([]any)
	if !ok || len(pages) == 0 {
		return ""
	}
	page, ok := pages[0].(map[string]any)
	if !ok {
		return ""
	}
	revisions, ok := page["revisions"].([]any)
	if !ok || len(revisions) == 0 {
		return ""
	}
	revision, ok := revisions[0].(map[string]any)
	if !ok {
		return ""
	}
	slots, ok := revision["slots"].(map[string]any)
	if !ok {
		return ""
	}
	main, ok := slots["main"].(map[string]any)
	if !ok {
		return ""
	}
	content, _ := main["content"].(string)
	return content
}

func (f *PronunciationAudioFetcher) getBoundedJSON(ctx context.Context, rawURL string) (map[string]any, error) {
	var lastErr error
	for attempt := 1; attempt <= f.maxAttempts; attempt++ {
		if attempt > 1 {
			f.sleepFn(time.Duration(float64(500*time.Millisecond) * float64(attempt-1)))
		}
		body, err := f.fetchOnce(ctx, rawURL, f.maxResponseBytes)
		if err != nil {
			lastErr = err
			continue
		}
		parsed, ok := body.(map[string]any)
		if !ok {
			return nil, fmt.Errorf("%w: source returned a non-object payload", domain.ErrRetrievalUnavailable)
		}
		return parsed, nil
	}
	return nil, fmt.Errorf("audio fetch failed after %d attempts: %w", f.maxAttempts, lastErr)
}

// fetchOnce performs one throttled, redirect-rejecting, size-capped GET; returns
// map[string]any for api.php URLs and raw bytes otherwise.
func (f *PronunciationAudioFetcher) fetchOnce(ctx context.Context, rawURL string, cap int64) (any, error) {
	isJSON := strings.Contains(rawURL, "api.php")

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

	body, rerr := io.ReadAll(io.LimitReader(resp.Body, cap+1))
	if rerr != nil {
		return nil, fmt.Errorf("%w: network error: %v", domain.ErrRetrievalUnavailable, rerr)
	}
	if int64(len(body)) > cap {
		return nil, fmt.Errorf("%w: response exceeds size cap (bounded memory)", domain.ErrRetrievalUnavailable)
	}

	if !isJSON {
		return body, nil
	}
	var payload map[string]any
	if uerr := json.Unmarshal(body, &payload); uerr != nil {
		return nil, fmt.Errorf("%w: invalid JSON from source", domain.ErrRetrievalUnavailable)
	}
	return payload, nil
}
