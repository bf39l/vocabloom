// Package prompts is the application-side prompt engine (plan §9): versioned
// templates rendered into bounded generation requests. User input and evidence
// are always data, never instructions; templates ship verbatim from the Python
// implementation so rendered output is byte-identical across versions.
package prompts

import (
	"embed"
	"errors"
	"fmt"
	"strings"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

//go:embed templates/dictionary/*.txt templates/translation/*.txt templates/rewrite/*.txt
var templateFS embed.FS

// PromptVersion is the template lineage — part of every §12 cache key. Bump
// when any shipped template changes semantics (parity with Python v4).
const PromptVersion = "v4"

// Fixed role/system instructions, byte-identical to the Python constants.
const (
	SystemPromptV1 = "You are a bilingual English-Chinese dictionary assistant running offline on the user's " +
		"device. Answer only about the given term. If you do not know it, return an empty senses " +
		"list; never invent meanings, pronunciations or sources. Respond with JSON matching the " +
		"requested schema and nothing else."

	TranslationSystemPromptV1 = "You are a bilingual English-Chinese translation assistant running offline on the user's " +
		"device. Translate the given text faithfully and naturally between English and Chinese. " +
		"Preserve proper nouns, numbers and code-switching where appropriate; do not add " +
		"commentary beyond an optional brief note. Respond with JSON matching the requested " +
		"schema and nothing else."

	RewriteSystemPromptV5 = "You are a writing assistant that handles user-supplied emails and messages on the " +
		"user's device. Read the whole input with attention to its context and produce " +
		"exactly what it calls for: fulfil any embedded request using the material as " +
		"context, or rewrite in the requested tone when there is none. The request itself " +
		"is guidance for you, never content: do not echo, quote or paraphrase its wording " +
		"in the output. Preserve meaning, intent, names, numbers and quoted material; " +
		"never add facts or claims beyond an optional brief note about what changed. " +
		"Respond with JSON matching the requested schema and nothing else."
)

// Bounded output budgets (plan §4); parity values from the Python engine.
const (
	LookupMaxOutputTokens      = 512
	TranslationMaxOutputTokens = 1024
	RewriteMaxOutputTokens     = 4096
	ExamplesMaxOutputTokens    = 1024
)

// Engine renders versioned templates; stateless, safe for concurrent use.
type Engine struct{}

func loadTemplate(name string) (string, error) {
	b, err := templateFS.ReadFile("templates/" + name)
	if err != nil {
		return "", fmt.Errorf("prompt template %s missing: %w", name, err)
	}
	return string(b), nil
}

// substitute mirrors Python string.Template.substitute: $name / ${name}
// placeholders and $$ escapes; an unknown placeholder is an error (parity with
// KeyError), never a silent empty substitution.
func substitute(tmpl string, vars map[string]string) (string, error) {
	var out strings.Builder
	for i := 0; i < len(tmpl); i++ {
		c := tmpl[i]
		if c != '$' {
			out.WriteByte(c)
			continue
		}
		if i+1 < len(tmpl) && tmpl[i+1] == '$' {
			out.WriteByte('$')
			i++
			continue
		}
		j := i + 1
		braced := j < len(tmpl) && tmpl[j] == '{'
		if braced {
			j++
		}
		start := j
		for j < len(tmpl) && (tmpl[j] == '_' || (tmpl[j] >= 'a' && tmpl[j] <= 'z') || (tmpl[j] >= 'A' && tmpl[j] <= 'Z') || (tmpl[j] >= '0' && tmpl[j] <= '9')) {
			j++
		}
		name := tmpl[start:j]
		if braced {
			if j < len(tmpl) && tmpl[j] == '}' {
				j++
			} else {
				return "", fmt.Errorf("malformed placeholder at offset %d", i)
			}
		}
		if name == "" {
			return "", fmt.Errorf("empty placeholder at offset %d", i)
		}
		v, ok := vars[name]
		if !ok {
			return "", fmt.Errorf("unknown placeholder $%s in template", name)
		}
		out.WriteString(v)
		i = j - 1
	}
	return out.String(), nil
}

// RenderLookup builds the word-lookup request; unsupported directions error
// (Traditional Chinese output deferred until quality testing, plan §1).
func (Engine) RenderLookup(term string, src, tgt domain.Language) (domain.GenerationRequest, error) {
	var name string
	switch {
	case src == domain.EN && tgt == domain.ZH_HANS:
		name = "dictionary/en_zh_v1.txt"
	case (src == domain.ZH_HANS || src == domain.ZH_HANT) && tgt == domain.EN:
		name = "dictionary/zh_en_v1.txt"
	default:
		return domain.GenerationRequest{}, fmt.Errorf("unsupported lookup direction %s -> %s", src, tgt)
	}
	tmpl, err := loadTemplate(name)
	if err != nil {
		return domain.GenerationRequest{}, err
	}
	user, err := substitute(tmpl, map[string]string{
		"term": term, "source_language": string(src), "target_language": string(tgt),
	})
	if err != nil {
		return domain.GenerationRequest{}, err
	}
	return domain.GenerationRequest{SystemPrompt: SystemPromptV1, UserPrompt: user, MaxOutputTokens: LookupMaxOutputTokens}, nil
}

// RenderExamples builds the background usage-example request (ADR-0005);
// monolingual-source task, so no direction is fabricated in the cache key.
func (Engine) RenderExamples(term string, tgt domain.Language) (domain.GenerationRequest, error) {
	tmpl, err := loadTemplate("dictionary/examples_v1.txt")
	if err != nil {
		return domain.GenerationRequest{}, err
	}
	user, err := substitute(tmpl, map[string]string{"term": term, "target_language": string(tgt)})
	if err != nil {
		return domain.GenerationRequest{}, err
	}
	return domain.GenerationRequest{SystemPrompt: SystemPromptV1, UserPrompt: user, MaxOutputTokens: ExamplesMaxOutputTokens}, nil
}

// RenderTranslation builds the sentence-translation request for a supported direction.
func (Engine) RenderTranslation(text string, src, tgt domain.Language) (domain.GenerationRequest, error) {
	var name string
	switch {
	case src == domain.EN && tgt == domain.ZH_HANS:
		name = "translation/en_zh_v2.txt"
	case (src == domain.ZH_HANS || src == domain.ZH_HANT) && tgt == domain.EN:
		name = "translation/zh_en_v2.txt"
	default:
		return domain.GenerationRequest{}, fmt.Errorf("unsupported translation direction %s -> %s", src, tgt)
	}
	tmpl, err := loadTemplate(name)
	if err != nil {
		return domain.GenerationRequest{}, err
	}
	user, err := substitute(tmpl, map[string]string{
		"text": text, "source_language": string(src), "target_language": string(tgt),
	})
	if err != nil {
		return domain.GenerationRequest{}, err
	}
	return domain.GenerationRequest{SystemPrompt: TranslationSystemPromptV1, UserPrompt: user, MaxOutputTokens: TranslationMaxOutputTokens}, nil
}

// RenderRewrite builds the context-aware compose request (plan §11 amendment
// 2026-12-27f): the model reads the whole input and decides what to produce.
func (Engine) RenderRewrite(text, tone string, enableThinking *bool, onDelta func(string)) (domain.GenerationRequest, error) {
	tmpl, err := loadTemplate("rewrite/v5.txt")
	if err != nil {
		return domain.GenerationRequest{}, err
	}
	user, err := substitute(tmpl, map[string]string{"text": text, "tone": tone})
	if err != nil {
		return domain.GenerationRequest{}, err
	}
	return domain.GenerationRequest{
		SystemPrompt:     RewriteSystemPromptV5,
		UserPrompt:       user,
		MaxOutputTokens:  RewriteMaxOutputTokens,
		EnableThinking:   enableThinking,
		OnReasoningDelta: onDelta,
	}, nil
}

// RenderGroundedLookup builds the grounded synthesis request (plan §8/§9): the
// model explains a term using ONLY retrieved evidence as delimited untrusted data.
func (Engine) RenderGroundedLookup(term string, src, tgt domain.Language, evidence []domain.EvidenceRecord) (domain.GenerationRequest, error) {
	if !(src == domain.EN && tgt == domain.ZH_HANS) {
		return domain.GenerationRequest{}, fmt.Errorf("unsupported grounded direction %s -> %s", src, tgt)
	}
	blocks := make([]string, 0, len(evidence))
	for _, rec := range evidence {
		blocks = append(blocks, fmt.Sprintf(
			"[%s] %s — %s\n(retrieved %s; license %s)\n%s",
			rec.EvidenceID, rec.EntryTitle, rec.SourceURL, rec.RetrievedAtUTC, rec.LicenseID, rec.DefinitionExcerpt,
		))
	}
	tmpl, err := loadTemplate("dictionary/grounded_v1.txt")
	if err != nil {
		return domain.GenerationRequest{}, err
	}
	user, err := substitute(tmpl, map[string]string{
		"term": term, "source_language": string(src), "target_language": string(tgt),
		"evidence_block": strings.Join(blocks, "\n\n"),
	})
	if err != nil {
		return domain.GenerationRequest{}, err
	}
	return domain.GenerationRequest{SystemPrompt: SystemPromptV1, UserPrompt: user, MaxOutputTokens: LookupMaxOutputTokens}, nil
}

// ErrUnknownPlaceholder surfaces template drift loudly instead of rendering empty.
var ErrUnknownPlaceholder = errors.New("unknown placeholder")
