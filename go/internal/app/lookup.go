package app

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"golang.org/x/text/unicode/norm"

	"github.com/bf39l/vocabloom/go/internal/domain"
	"github.com/bf39l/vocabloom/go/internal/ports"
)

// LocalModelSourceID is the provenance label for AI-generated content; an
// internal label, never a source claim (plan §6).
const LocalModelSourceID = "local-model"

// NormalizeQuery trims whitespace and applies Unicode NFC (plan §7); NFKC is
// deliberately not applied here.
func NormalizeQuery(raw string) string {
	return strings.TrimSpace(norm.NFC.String(raw))
}

// LookupRenderer is the slice of prompts.Engine this service needs.
type LookupRenderer interface {
	RenderLookup(term string, src, tgt domain.Language) (domain.GenerationRequest, error)
	RenderExamples(term string, tgt domain.Language) (domain.GenerationRequest, error)
	RenderGroundedLookup(term string, src, tgt domain.Language, evidence []domain.EvidenceRecord) (domain.GenerationRequest, error)
}

// LookupCoordinator coordinates lexical lookup and optional local-model
// enrichment / grounded retrieval; a small deterministic state machine (plan §8).
type LookupCoordinator struct {
	lexicon       ports.LexiconRepository
	provider      ports.LLMProvider
	prompts       LookupRenderer
	history       ports.HistoryStore
	lookupCache   ports.LookupCache
	cacheContext  *CacheContext
	fetcher       ports.EvidenceFetcher
	evidenceCache ports.EvidenceCacheStore
	policy        *RetrievalPolicy
}

func NewLookupCoordinator(
	lexicon ports.LexiconRepository,
	provider ports.LLMProvider,
	prompts LookupRenderer,
	history ports.HistoryStore,
	lookupCache ports.LookupCache,
	ctx *CacheContext,
	fetcher ports.EvidenceFetcher,
	evidenceCache ports.EvidenceCacheStore,
	policy *RetrievalPolicy,
) *LookupCoordinator {
	return &LookupCoordinator{
		lexicon: lexicon, provider: provider, prompts: prompts, history: history,
		lookupCache: lookupCache, cacheContext: ctx, fetcher: fetcher,
		evidenceCache: evidenceCache, policy: policy,
	}
}

// normalizeSuggestions keeps model-proposed spelling suggestions bounded, deduped,
// whitespace-normalized and never equal to the query (untrusted model output).
func normalizeSuggestions(raw []string, term string) []string {
	out := make([]string, 0, 5)
	seen := map[string]bool{}
	termKey := strings.ToLower(strings.Join(strings.Fields(term), " "))
	for _, candidate := range raw {
		text := strings.Join(strings.Fields(candidate), " ")
		if text == "" || len([]rune(text)) > 64 {
			continue
		}
		key := strings.ToLower(text)
		if key == termKey || seen[key] {
			continue
		}
		seen[key] = true
		out = append(out, text)
		if len(out) >= 5 {
			break
		}
	}
	return out
}

// SetRetrievalEnabled updates the live retrieval consent policy (Settings toggle
// applies immediately instead of only after restart).
func (c *LookupCoordinator) SetRetrievalEnabled(enabled bool) {
	if c.policy != nil {
		c.policy.Enabled = enabled
	}
}

// GenerateExamples is the background usage-example enrichment (ADR-0005): honest
// empty slice on every failure mode; never cached failures, never invented examples.
func (c *LookupCoordinator) GenerateExamples(ctx context.Context, headword string) ([]domain.Example, error) {
	if c.provider == nil {
		return nil, nil
	}
	normalized := strings.TrimSpace(headword)
	if normalized == "" {
		return nil, nil
	}

	var cacheKey string
	hasCache := c.lookupCache != nil && c.cacheContext != nil
	if hasCache {
		zh := domain.ZH_HANS
		var err error
		cacheKey, err = ComputeCacheKey("lookup_examples", strings.ToLower(normalized), *c.cacheContext, nil, &zh)
		if err != nil {
			return nil, err
		}
		cachedJSON, ok, cerr := c.lookupCache.GetCachedLookup(ctx, cacheKey)
		if cerr != nil {
			return nil, cerr
		}
		if ok {
			var draft domain.ModelExamplesDraft
			if uerr := json.Unmarshal([]byte(cachedJSON), &draft); uerr != nil {
				return nil, fmt.Errorf("cached examples corrupt: %w", uerr)
			}
			out := make([]domain.Example, 0, len(draft.Examples))
			for _, e := range draft.Examples {
				out = append(out, domain.Example{English: e.English, Chinese: e.Chinese, Generated: true})
			}
			return out, nil
		}
	}

	request, err := c.prompts.RenderExamples(normalized, domain.ZH_HANS)
	if err != nil {
		return nil, err
	}
	var draft domain.ModelExamplesDraft
	if gerr := c.provider.Generate(ctx, request, &draft); gerr != nil {
		if errors.Is(gerr, domain.ErrInvalidModelOutput) || errors.Is(gerr, domain.ErrProvider) {
			return nil, nil // honest empty on every failure mode
		}
		return nil, gerr
	}
	if len(draft.Examples) == 0 {
		return nil, nil
	}
	out := make([]domain.Example, 0, len(draft.Examples))
	for _, e := range draft.Examples {
		out = append(out, domain.Example{English: e.English, Chinese: e.Chinese, Generated: true})
	}
	if hasCache {
		b, merr := json.Marshal(draft)
		if merr != nil {
			return nil, merr
		}
		if cerr := c.lookupCache.CacheLookup(ctx, cacheKey, string(b), domain.CacheExamples); cerr != nil {
			return nil, cerr
		}
	}
	return out, nil
}

// Lookup runs one lookup and returns a consistency-checked typed result; model
// failures degrade honestly, never raise.
func (c *LookupCoordinator) Lookup(ctx context.Context, query string, src, tgt domain.Language) (*domain.LookupResult, error) {
	normalized := NormalizeQuery(query)
	if normalized == "" {
		return nil, fmt.Errorf("%w: query is empty after normalization", domain.ErrInvalidQuery)
	}

	entries, err := c.lexicon.LookupExact(ctx, normalized, src)
	if err != nil {
		return nil, err
	}
	if len(entries) == 0 && src == domain.EN {
		// Inflected-form fallback (plan §7): resolving "ran" → "run" is standard
		// dictionary behaviour; the headword shows the lemma, query keeps input.
		lemma, lerr := c.lexicon.LookupLemmaFor(ctx, normalized, src)
		if lerr != nil {
			return nil, lerr
		}
		if lemma != nil {
			entries, err = c.lexicon.LookupExact(ctx, *lemma, src)
			if err != nil {
				return nil, err
			}
		}
	}

	var retrievalNote string
	var evidence []domain.EvidenceRecord
	if len(entries) == 0 && c.policy != nil && c.policy.Enabled {
		rctx, cancel := context.WithTimeout(ctx, time.Duration(c.policy.WallClockBudgetSecs*float64(time.Second)))
		evidence, err = c.gatherEvidence(rctx, normalized, src)
		cancel()
		if err != nil {
			if errors.Is(err, context.DeadlineExceeded) {
				retrievalNote = "online evidence lookup timed out"
			} else if errors.Is(err, domain.ErrRetrievalUnavailable) {
				retrievalNote = fmt.Sprintf("online evidence unavailable (%s)", err.Error())
			} else {
				return nil, err
			}
		}
	}

	var result *domain.LookupResult
	switch {
	case len(entries) > 0:
		result = c.fromLexical(normalized, entries[0].Headword, entries, src, tgt)
	case len(evidence) > 0 && c.provider != nil:
		result, err = c.fromGroundedModel(ctx, normalized, src, tgt, evidence)
		if err != nil {
			return nil, err
		}
	case c.provider != nil:
		result, err = c.fromModel(ctx, normalized, src, tgt)
		if err != nil {
			return nil, err
		}
		if retrievalNote != "" && result.Caveat != nil {
			joined := fmt.Sprintf("%s %s", *result.Caveat, retrievalNote)
			result.Caveat = &joined
		}
	default:
		caveat := "No local dictionary entry is available for this term."
		if retrievalNote != "" {
			caveat = fmt.Sprintf("%s %s", caveat, retrievalNote)
		}
		result = c.notFound(normalized, normalized, src, tgt, caveat)
	}

	ensureSlices(result)
	if cerr := domain.CheckLookupResultConsistency(*result); cerr != nil {
		return nil, cerr
	}
	if c.history != nil && (result.Status == domain.StatusFound || result.Status == domain.StatusPartial) && !result.Cached {
		b, merr := json.Marshal(result)
		if merr != nil {
			return nil, merr
		}
		rec := domain.HistoryRecord{
			Query: result.Query, Title: result.Headword,
			SourceLanguage: src, TargetLanguage: tgt, Kind: "lookup",
			Status: result.Status, ResultJSON: string(b),
		}
		if herr := c.history.RecordHistory(ctx, rec); herr != nil {
			return nil, herr
		}
	}
	return result, nil
}

func (c *LookupCoordinator) fromLexical(query, headword string, entries []domain.LexicalEntry, src, tgt domain.Language) *domain.LookupResult {
	senses := make([]domain.Sense, 0, len(entries))
	origins := make([]domain.Origin, 0, len(entries))
	hasCore := false
	for _, entry := range entries {
		defEn, meaningZh := entry.DefinitionEn, entry.MeaningZh
		if meaningZh == nil {
			meaningZh = []string{} // Python empty tuple serializes as [], not null
		}
		if defEn != nil && *defEn != "" || len(meaningZh) > 0 {
			hasCore = true
		}
		senses = append(senses, domain.Sense{
			PartOfSpeech: entry.PartOfSpeech, DefinitionEn: defEn, MeaningZh: meaningZh,
			EvidenceIDs: []string{entry.EntryID},
		})
		eid := entry.EntryID
		origins = append(origins, domain.Origin{Kind: domain.KindLexicon, SourceID: entry.SourceID, EntryID: &eid})
	}
	status := domain.StatusPartial
	if hasCore {
		status = domain.StatusFound
	}
	return &domain.LookupResult{
		Query: query, Headword: headword, SourceLanguage: src, TargetLanguage: tgt,
		Status: status, Senses: senses, IPA: entries[0].IPA, Pinyin: entries[0].Pinyin, Origins: origins,
	}
}

func (c *LookupCoordinator) fromModel(ctx context.Context, term string, src, tgt domain.Language) (*domain.LookupResult, error) {
	var cacheKey string
	hasCache := c.lookupCache != nil && c.cacheContext != nil
	if hasCache {
		var err error
		cacheKey, err = ComputeCacheKey("lookup", term, *c.cacheContext, &src, &tgt)
		if err != nil {
			return nil, err
		}
		cachedJSON, ok, cerr := c.lookupCache.GetCachedLookup(ctx, cacheKey)
		if cerr != nil {
			return nil, cerr
		}
		if ok {
			var result domain.LookupResult
			if uerr := json.Unmarshal([]byte(cachedJSON), &result); uerr != nil {
				return nil, fmt.Errorf("cached lookup corrupt: %w", uerr)
			}
			result.Cached = true
			return &result, nil
		}
	}

	request, err := c.prompts.RenderLookup(term, src, tgt)
	if err != nil {
		return nil, err
	}
	var draft domain.ModelLookupDraft
	if gerr := c.provider.Generate(ctx, request, &draft); gerr != nil {
		if errors.Is(gerr, domain.ErrInvalidModelOutput) || errors.Is(gerr, domain.ErrProvider) {
			return c.notFound(term, term, src, tgt, "The local AI assistant was unavailable or returned an invalid response."), nil
		}
		return nil, gerr
	}
	suggestions := normalizeSuggestions(draft.Suggestions, term)
	if len(draft.Senses) == 0 {
		headword := term
		if draft.Headword != nil && *draft.Headword != "" {
			headword = *draft.Headword
		}
		result := c.notFound(term, headword, src, tgt, "No verified meaning found; the local model could not confirm this term.")
		if len(suggestions) > 0 {
			result.Suggestions = suggestions
		}
		return result, nil
	}

	senses := make([]domain.Sense, 0, len(draft.Senses))
	for _, s := range draft.Senses {
		senses = append(senses, domain.Sense{PartOfSpeech: s.PartOfSpeech, DefinitionEn: s.DefinitionEn, MeaningZh: s.MeaningZh, UsageNote: s.UsageNote})
	}
	examples := make([]domain.Example, 0, len(draft.Examples))
	for _, e := range draft.Examples {
		examples = append(examples, domain.Example{English: e.English, Chinese: e.Chinese, Generated: true})
	}
	headword := term
	if draft.Headword != nil && *draft.Headword != "" {
		headword = *draft.Headword
	}
	caveat := "AI-generated explanation without verified dictionary evidence."
	result := &domain.LookupResult{
		Query: term, Headword: headword, SourceLanguage: src, TargetLanguage: tgt,
		Status: domain.StatusPartial, Senses: senses, Examples: examples,
		Origins: []domain.Origin{{Kind: domain.KindAIGenerated, SourceID: LocalModelSourceID}},
		Caveat:  &caveat, Suggestions: suggestions,
	}
	if hasCache {
		ensureSlices(result)
		b, merr := json.Marshal(result)
		if merr != nil {
			return nil, merr
		}
		if cerr := c.lookupCache.CacheLookup(ctx, cacheKey, string(b), domain.CacheAIOOnly); cerr != nil {
			return nil, cerr
		}
	}
	return result, nil
}

func (c *LookupCoordinator) fromGroundedModel(ctx context.Context, term string, src, tgt domain.Language, evidence []domain.EvidenceRecord) (*domain.LookupResult, error) {
	var cacheKey string
	hasCache := c.lookupCache != nil && c.cacheContext != nil
	if hasCache {
		// Distinct §12 task key: grounded synthesis must never replay a plain
		// AI-only result for the same term/direction.
		var err error
		cacheKey, err = ComputeCacheKey("lookup_grounded", term, *c.cacheContext, &src, &tgt)
		if err != nil {
			return nil, err
		}
		cachedJSON, ok, cerr := c.lookupCache.GetCachedLookup(ctx, cacheKey)
		if cerr != nil {
			return nil, cerr
		}
		if ok {
			var result domain.LookupResult
			if uerr := json.Unmarshal([]byte(cachedJSON), &result); uerr != nil {
				return nil, fmt.Errorf("cached grounded lookup corrupt: %w", uerr)
			}
			result.Cached = true
			return &result, nil
		}
	}

	request, err := c.prompts.RenderGroundedLookup(term, src, tgt, evidence)
	if err != nil {
		return nil, err
	}
	var draft domain.ModelLookupDraft
	if gerr := c.provider.Generate(ctx, request, &draft); gerr != nil {
		if errors.Is(gerr, domain.ErrInvalidModelOutput) || errors.Is(gerr, domain.ErrProvider) {
			return c.notFound(term, term, src, tgt, "Web evidence was retrieved, but the local model could not produce a valid explanation."), nil
		}
		return nil, gerr
	}
	groundedSuggestions := normalizeSuggestions(draft.Suggestions, term)
	if len(draft.Senses) == 0 {
		headword := term
		if draft.Headword != nil && *draft.Headword != "" {
			headword = *draft.Headword
		}
		result := c.notFound(term, headword, src, tgt, "Retrieved web evidence did not yield a verifiable meaning.")
		if len(groundedSuggestions) > 0 {
			result.Suggestions = groundedSuggestions
		}
		return result, nil
	}

	senses := make([]domain.Sense, 0, len(draft.Senses))
	for _, s := range draft.Senses {
		senses = append(senses, domain.Sense{PartOfSpeech: s.PartOfSpeech, DefinitionEn: s.DefinitionEn, MeaningZh: s.MeaningZh, UsageNote: s.UsageNote})
	}
	examples := make([]domain.Example, 0, len(draft.Examples))
	for _, e := range draft.Examples {
		examples = append(examples, domain.Example{English: e.English, Chinese: e.Chinese, Generated: true})
	}
	origins := make([]domain.Origin, 0, len(evidence)+1)
	for _, rec := range evidence {
		eid := rec.EvidenceID
		origins = append(origins, domain.Origin{Kind: domain.KindWeb, SourceID: rec.SourceID, EntryID: &eid})
	}
	origins = append(origins, domain.Origin{Kind: domain.KindAIGenerated, SourceID: LocalModelSourceID})
	headword := term
	if draft.Headword != nil && *draft.Headword != "" {
		headword = *draft.Headword
	}
	caveat := "AI explanation synthesized from retrieved web evidence. " + attributionCaveat(evidence)
	result := &domain.LookupResult{
		Query: term, Headword: headword, SourceLanguage: src, TargetLanguage: tgt,
		Status: domain.StatusPartial, Senses: senses, Examples: examples, Origins: origins, Caveat: &caveat,
		Suggestions: groundedSuggestions,
	}
	if hasCache {
		ensureSlices(result)
		b, merr := json.Marshal(result)
		if merr != nil {
			return nil, merr
		}
		if cerr := c.lookupCache.CacheLookup(ctx, cacheKey, string(b), domain.CacheGrounded); cerr != nil {
			return nil, cerr
		}
	}
	return result, nil
}

// ensureSlices normalizes nil slices to empty ones so serialized results match
// Python's tuple() → [] output byte-for-byte (cache-row interchangeability).
func ensureSlices(r *domain.LookupResult) {
	if r.Senses == nil {
		r.Senses = []domain.Sense{}
	}
	if r.Examples == nil {
		r.Examples = []domain.Example{}
	}
	if r.Origins == nil {
		r.Origins = []domain.Origin{}
	}
	for i := range r.Senses {
		if r.Senses[i].MeaningZh == nil {
			r.Senses[i].MeaningZh = []string{}
		}
		if r.Senses[i].EvidenceIDs == nil {
			r.Senses[i].EvidenceIDs = []string{}
		}
	}
}

// attributionCaveat cites at most two sources (title, canonical link, retrieval
// date, license), bounded to leave headroom inside the 500-char caveat limit.
func attributionCaveat(evidence []domain.EvidenceRecord) string {
	cited := evidence
	if len(cited) > 2 {
		cited = cited[:2]
	}
	parts := make([]string, 0, len(cited))
	for _, rec := range cited {
		date := rec.RetrievedAtUTC
		if len(date) > 10 {
			date = date[:10]
		}
		parts = append(parts, fmt.Sprintf("%s (%s, retrieved %s, %s)", rec.EntryTitle, rec.SourceURL, date, rec.LicenseID))
	}
	out := "Source: " + strings.Join(parts, "; ")
	runes := []rune(out)
	if len(runes) > 480 {
		runes = runes[:480]
	}
	return string(runes)
}

func (c *LookupCoordinator) notFound(query, headword string, src, tgt domain.Language, caveat string) *domain.LookupResult {
	return &domain.LookupResult{
		Query: query, Headword: headword, SourceLanguage: src, TargetLanguage: tgt,
		Status: domain.StatusNotFound, Caveat: &caveat,
	}
}

// gatherEvidence is cache-first bounded retrieval (§8/§12): only completed
// successful fetches are cached; failures raise (nothing stored).
func (c *LookupCoordinator) gatherEvidence(ctx context.Context, term string, language domain.Language) ([]domain.EvidenceRecord, error) {
	cacheKey := ComputeEvidenceCacheKey(c.fetcher.SourceID(), language, term)
	if c.evidenceCache != nil {
		cached, ok, cerr := c.evidenceCache.GetCachedEvidence(ctx, cacheKey)
		if cerr != nil {
			return nil, cerr
		}
		if ok {
			if cached.Status == "found" && cached.EvidenceJSON != nil {
				var records []domain.EvidenceRecord
				if uerr := json.Unmarshal([]byte(*cached.EvidenceJSON), &records); uerr != nil {
					return nil, fmt.Errorf("cached evidence corrupt: %w", uerr)
				}
				return records, nil
			}
			return nil, nil // cached negative (short TTL) — skip the fetch (§12)
		}
	}

	records, ferr := c.fetcher.Fetch(ctx, domain.FetchDictionaryEvidenceRequest{Term: term, Language: language})
	if ferr != nil {
		return nil, ferr
	}
	if c.evidenceCache != nil && c.policy != nil {
		status := "missing"
		ttl := c.policy.NegativeTTLSeconds
		var payload *string
		if len(records) > 0 {
			status = "found"
			ttl = c.policy.PositiveTTLSeconds
			b, merr := json.Marshal(records)
			if merr != nil {
				return nil, merr
			}
			s := string(b)
			payload = &s
		}
		if perr := c.evidenceCache.PutCachedEvidence(ctx, cacheKey, c.fetcher.SourceID(), term, language, status, payload, ttl); perr != nil {
			return nil, perr
		}
	}
	return records, nil
}
