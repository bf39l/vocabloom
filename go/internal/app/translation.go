package app

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"

	"golang.org/x/text/unicode/norm"

	"github.com/bf39l/vocabloom/go/internal/domain"
	"github.com/bf39l/vocabloom/go/internal/ports"
)

// NormalizeSentence is the cache-stable display text: NFC + trim + collapse
// internal whitespace (parity with Python unicodedata.normalize("NFC") + split/join).
func NormalizeSentence(raw string) string {
	return strings.Join(strings.Fields(norm.NFC.String(raw)), " ")
}

// TranslationCoordinator translates sentences via the local model with §12
// caching and history; failures are honest and never cached.
type TranslationCoordinator struct {
	provider     ports.LLMProvider
	prompts      PromptRenderer
	cache        ports.TranslationCache
	history      ports.HistoryStore
	cacheContext *CacheContext
}

// PromptRenderer is the slice of prompts.Engine this service needs; keeping it
// an interface lets tests inject a stub without template I/O.
type PromptRenderer interface {
	RenderTranslation(text string, src, tgt domain.Language) (domain.GenerationRequest, error)
}

func NewTranslationCoordinator(
	provider ports.LLMProvider,
	prompts PromptRenderer,
	cache ports.TranslationCache,
	history ports.HistoryStore,
	ctx *CacheContext,
) *TranslationCoordinator {
	return &TranslationCoordinator{provider: provider, prompts: prompts, cache: cache, history: history, cacheContext: ctx}
}

// Translate never returns an error for model failures — those become NOT_FOUND
// results with a caveat; only invalid input and unsupported directions error.
func (c *TranslationCoordinator) Translate(ctx context.Context, text string, src, tgt domain.Language) (*domain.TranslationResult, error) {
	normalized := NormalizeSentence(text)
	if normalized == "" {
		return nil, fmt.Errorf("%w: translation input is empty after normalization", domain.ErrInvalidQuery)
	}

	// Render early so unsupported directions fail fast regardless of provider/cache state.
	request, err := c.prompts.RenderTranslation(normalized, src, tgt)
	if err != nil {
		return nil, err
	}

	var cacheKey string
	hasCache := c.cache != nil && c.cacheContext != nil
	if hasCache {
		cacheKey, err = ComputeCacheKey("translate_v2", normalized, *c.cacheContext, &src, &tgt)
		if err != nil {
			return nil, err
		}
		cachedJSON, ok, cerr := c.cache.GetCachedTranslation(ctx, cacheKey)
		if cerr != nil {
			return nil, cerr
		}
		if ok {
			var result domain.TranslationResult
			if uerr := json.Unmarshal([]byte(cachedJSON), &result); uerr != nil {
				return nil, fmt.Errorf("cached translation corrupt: %w", uerr)
			}
			result.Cached = true
			return &result, nil
		}
	}

	if c.provider == nil {
		// Dictionary-only mode: honest unavailability, never invented text.
		caveat := "No local model is available for translation."
		return &domain.TranslationResult{
			SourceText: normalized, SourceLanguage: src, TargetLanguage: tgt,
			Status: domain.StatusNotFound, Caveat: &caveat, EvidenceKind: domain.KindAIGenerated,
		}, nil
	}

	var draft domain.TranslationDraft
	if err := c.provider.Generate(ctx, request, &draft); err != nil {
		var perr *domain.ProviderError
		if errors.As(err, &perr) {
			caveat := fmt.Sprintf("Translation unavailable: %s", perr.Msg)
			return &domain.TranslationResult{
				SourceText: normalized, SourceLanguage: src, TargetLanguage: tgt,
				Status: domain.StatusNotFound, Caveat: &caveat, EvidenceKind: domain.KindAIGenerated,
			}, nil
		}
		return nil, err
	}

	if strings.EqualFold(strings.TrimSpace(draft.Translation), normalized) {
		// §12 honesty: a model that echoes its input has NOT translated it.
		caveat := "The model returned the input unchanged — no translation available."
		return &domain.TranslationResult{
			SourceText: normalized, SourceLanguage: src, TargetLanguage: tgt,
			Status: domain.StatusNotFound, Caveat: &caveat, EvidenceKind: domain.KindAIGenerated,
		}, nil
	}

	var noteParts []string
	if draft.SourceCorrected != nil {
		corrected := strings.TrimSpace(*draft.SourceCorrected)
		if !strings.EqualFold(corrected, normalized) {
			noteParts = append(noteParts, fmt.Sprintf("The input may contain a typo; the model translated it as %q. Note:", corrected))
		}
	}
	if draft.Note != nil && *draft.Note != "" {
		noteParts = append(noteParts, *draft.Note)
	}

	result := &domain.TranslationResult{
		SourceText: normalized, SourceLanguage: src, TargetLanguage: tgt,
		Status: domain.StatusFound, Translation: &draft.Translation,
		EvidenceKind: domain.KindAIGenerated,
	}
	if len(noteParts) > 0 {
		joined := strings.Join(noteParts, " ")
		result.Note = &joined
	}

	if hasCache {
		b, merr := json.Marshal(result)
		if merr != nil {
			return nil, merr
		}
		if cerr := c.cache.CacheTranslation(ctx, cacheKey, string(b)); cerr != nil {
			return nil, cerr
		}
	}
	if c.history != nil {
		b, _ := json.Marshal(result)
		rec := domain.HistoryRecord{
			Query: normalized, Title: truncateRunes(normalized, 256),
			SourceLanguage: src, TargetLanguage: tgt, Kind: "translation",
			Status: result.Status, ResultJSON: string(b),
		}
		if herr := c.history.RecordHistory(ctx, rec); herr != nil {
			return nil, herr
		}
	}
	return result, nil
}

func truncateRunes(s string, max int) string {
	r := []rune(s)
	if len(r) <= max {
		return s
	}
	return string(r[:max])
}
