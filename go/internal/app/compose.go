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

// RewriteTones is the supported tone set shared by UI combo and validation.
var RewriteTones = []string{"neutral", "professional", "friendly", "concise"}

// MaxRewriteInputChars mirrors the result model's field bound (§6).
const MaxRewriteInputChars = 4096

// NormalizeRewriteText is NFC + per-line trim; paragraph breaks survive because
// emails are multi-line. Deliberately NOT NormalizeSentence — collapsing
// whitespace would destroy the structure users expect preserved.
func NormalizeRewriteText(raw string) string {
	lines := strings.Split(norm.NFC.String(raw), "\n")
	for i, line := range lines {
		lines[i] = strings.TrimSpace(line)
	}
	return strings.TrimSpace(strings.Join(lines, "\n"))
}

// ComposeCoordinator rewrites user-supplied emails/messages; never raises for
// model failures. Mirrors TranslationCoordinator's discipline with deliberate
// differences: no direction languages and instruction-aware semantics.
type ComposeCoordinator struct {
	provider     ports.LLMProvider
	prompts      RewriteRenderer
	cache        ports.RewriteCache
	history      ports.RewriteHistoryRecorder
	cacheContext *CacheContext
}

// RewriteRenderer is the slice of prompts.Engine this service needs.
type RewriteRenderer interface {
	RenderRewrite(text, tone string, enableThinking *bool, onDelta func(string)) (domain.GenerationRequest, error)
}

func NewComposeCoordinator(
	provider ports.LLMProvider,
	prompts RewriteRenderer,
	cache ports.RewriteCache,
	history ports.RewriteHistoryRecorder,
	ctx *CacheContext,
) *ComposeCoordinator {
	return &ComposeCoordinator{provider: provider, prompts: prompts, cache: cache, history: history, cacheContext: ctx}
}

// Rewrite never returns an error for model failures; invalid input errors.
func (c *ComposeCoordinator) Rewrite(ctx context.Context, text, tone string, onDelta func(string)) (*domain.RewriteResult, error) {
	normalized := NormalizeRewriteText(text)
	if normalized == "" {
		return nil, fmt.Errorf("%w: rewrite input is empty after normalization", domain.ErrInvalidQuery)
	}
	if len([]rune(normalized)) > MaxRewriteInputChars {
		return nil, fmt.Errorf("%w: rewrite input exceeds %d characters — shorten it or split the message", domain.ErrInvalidQuery, MaxRewriteInputChars)
	}
	toneOK := false
	for _, t := range RewriteTones {
		if t == tone {
			toneOK = true
			break
		}
	}
	if !toneOK {
		return nil, fmt.Errorf("%w: unsupported rewrite tone %q", domain.ErrInvalidQuery, tone)
	}

	var cacheKey string
	hasCache := c.cache != nil && c.cacheContext != nil
	if hasCache {
		// Tone participates in the task key so cross-tone replay is impossible;
		// the "compose" namespace rotated from "rewrite" when instruction-aware
		// semantics landed (amendment 2026-12-27c).
		var err error
		cacheKey, err = ComputeCacheKey(fmt.Sprintf("compose:%s:think", tone), normalized, *c.cacheContext, nil, nil)
		if err != nil {
			return nil, err
		}
		cachedJSON, ok, cerr := c.cache.GetCachedRewrite(ctx, cacheKey)
		if cerr != nil {
			return nil, cerr
		}
		if ok {
			var result domain.RewriteResult
			if uerr := json.Unmarshal([]byte(cachedJSON), &result); uerr != nil {
				return nil, fmt.Errorf("cached rewrite corrupt: %w", uerr)
			}
			result.Cached = true
			return &result, nil
		}
	}

	if c.provider == nil {
		// Dictionary-only mode: honest unavailability, never invented text.
		caveat := "No local model is available for rewriting."
		return &domain.RewriteResult{
			OriginalText: normalized, Tone: tone, Status: domain.StatusNotFound,
			Caveat: &caveat, EvidenceKind: domain.KindAIGenerated,
		}, nil
	}

	// Thinking is ON for rewrites (amendment 2026-12-27); the task key carries
	// ":think" so pre-amendment cache entries never replay as thinking results.
	thinking := true
	request, err := c.prompts.RenderRewrite(normalized, tone, &thinking, onDelta)
	if err != nil {
		return nil, err
	}

	var draft *domain.ModelRewriteDraft
	var reasoning *string
	failure := ""
	fallbackUsed := false
	doubleTruncated := false

	var firstDraft domain.ModelRewriteDraft
	r, callErr := c.provider.GenerateWithReasoning(ctx, request, &firstDraft)
	if callErr == nil {
		draft = &firstDraft
		reasoning = r
	} else if errors.Is(callErr, domain.ErrInvalidModelOutput) && thinking {
		// Measured 2026-12-27: a thinking run can spend the whole budget on
		// deliberation; retry once, then degrade to fast mode — and say so.
		var secondDraft domain.ModelRewriteDraft
		r2, retryErr := c.provider.GenerateWithReasoning(ctx, request, &secondDraft)
		if retryErr == nil {
			draft = &secondDraft
			reasoning = r2
		} else if errors.Is(retryErr, domain.ErrProvider) {
			fastReq := request
			fastReq.EnableThinking = ptr(false)
			var fastDraft domain.ModelRewriteDraft
			r3, fastErr := c.provider.GenerateWithReasoning(ctx, fastReq, &fastDraft)
			if fastErr == nil {
				draft = &fastDraft
				reasoning = r3
				fallbackUsed = true
				doubleTruncated = true
			} else if errors.Is(fastErr, domain.ErrProvider) {
				failure = orStr(fastErr.Error(), retryErr.Error())
			} else {
				return nil, fastErr // non-provider failures propagate (parity)
			}
		} else {
			return nil, retryErr
		}
	} else if errors.Is(callErr, domain.ErrProvider) {
		failure = callErr.Error()
	} else {
		return nil, callErr
	}

	if draft == nil {
		caveat := fmt.Sprintf("Rewrite unavailable: %s", failure)
		return &domain.RewriteResult{
			OriginalText: normalized, Tone: tone, Status: domain.StatusNotFound,
			Caveat: &caveat, EvidenceKind: domain.KindAIGenerated,
		}, nil
	}

	note := draft.Note
	if fallbackUsed {
		marker := "Thinking run truncated for this input — rewritten in fast mode."
		if doubleTruncated {
			marker = "Deliberation truncated twice — fast mode may not fulfil an embedded request."
		}
		if note != nil && *note != "" {
			joined := fmt.Sprintf("%s · %s", *note, marker)
			note = &joined
		} else {
			note = &marker
		}
	}

	result := &domain.RewriteResult{
		OriginalText: normalized, Tone: tone, Status: domain.StatusFound,
		Rewritten: &draft.Rewritten, Note: note, EvidenceKind: domain.KindAIGenerated,
	}
	if reasoning != nil {
		runes := []rune(*reasoning)
		if len(runes) > 16384 {
			runes = runes[:16384]
		}
		trunc := string(runes)
		result.Reasoning = &trunc
	}

	if hasCache {
		b, merr := json.Marshal(result)
		if merr != nil {
			return nil, merr
		}
		if cerr := c.cache.CacheRewrite(ctx, cacheKey, string(b)); cerr != nil {
			return nil, cerr
		}
	}
	if c.history != nil {
		// Only fresh completions are recorded — replays returned above and
		// failures never reach here (§12).
		params := domain.RewriteRecordParams{OriginalText: normalized, Tone: tone, Rewritten: draft.Rewritten, Note: draft.Note, Cached: false}
		if herr := c.history.RecordRewrite(ctx, params); herr != nil {
			return nil, herr
		}
	}
	return result, nil
}

func ptr[T any](v T) *T { return &v }

func orStr(a, b string) string {
	if a != "" {
		return a
	}
	return b
}
