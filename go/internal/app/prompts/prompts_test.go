package prompts

import (
	"crypto/sha256"
	"encoding/hex"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

func sha(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

// Golden hashes for the Go prompt templates (prompt v5, the spelling-suggestions
// revision). The Python app is retired — Go templates are now the single source of
// truth; these hashes pin the rendered output so cache keys and model inputs never
// drift silently across edits.
func TestRenderedPromptsMatchPythonVectors(t *testing.T) {
	var e Engine
	cases := []struct {
		name     string
		userSHA  string
		tokens   int
		rendered func() (domain.GenerationRequest, error)
	}{
		{
			name:    "lookup en->zh",
			userSHA: "44d1432ee41320843f734fe52120e8b4f6e4bba5fe6386720d27291a8bce0e21",
			tokens:  LookupMaxOutputTokens,
			rendered: func() (domain.GenerationRequest, error) {
				return e.RenderLookup("world", domain.EN, domain.ZH_HANS)
			},
		},
		{
			name:    "lookup zh->en",
			userSHA: "ad9ff3adaf647bcacbca06225ca11496c4ad2a81812fb452bca1604841e04548",
			tokens:  LookupMaxOutputTokens,
			rendered: func() (domain.GenerationRequest, error) {
				return e.RenderLookup("世界", domain.ZH_HANS, domain.EN)
			},
		},
		{
			name:    "translation en->zh",
			userSHA: "3829ad080492352312526059639583aa12da05778ea8aac202de4bb72c169836",
			tokens:  TranslationMaxOutputTokens,
			rendered: func() (domain.GenerationRequest, error) {
				return e.RenderTranslation("hello world", domain.EN, domain.ZH_HANS)
			},
		},
		{
			name:    "rewrite v5",
			userSHA: "abb47c80aa483dd99958dd3893ea7794ed41720d2d99c83fb728040febb0e6fc",
			tokens:  RewriteMaxOutputTokens,
			rendered: func() (domain.GenerationRequest, error) {
				return e.RenderRewrite("need create an email reply: the parcel arrived damaged", "courteous", nil, nil)
			},
		},
		{
			name:    "examples",
			userSHA: "05b7197635fdeac85218903c875a1cf3833de5ebc8859621e0117b758a767f53",
			tokens:  ExamplesMaxOutputTokens,
			rendered: func() (domain.GenerationRequest, error) {
				return e.RenderExamples("world", domain.ZH_HANS)
			},
		},
		{
			name:    "grounded lookup with one evidence block",
			userSHA: "f0648190e00a32a5e288b83c6615d43164d8a37eafaba24d0eab7ae324a3d5a3",
			tokens:  LookupMaxOutputTokens,
			rendered: func() (domain.GenerationRequest, error) {
				ev := domain.EvidenceRecord{
					EvidenceID: "ev1", SourceID: "wiktionary-en", EntryTitle: "world",
					SourceURL: "https://en.wiktionary.org/wiki/world", RetrievedAtUTC: "2026-12-29T00:00:00Z",
					LicenseID: "cc-by-sa", DefinitionExcerpt: "the earth, together with all of its countries, peoples, and natural features.",
				}
				return e.RenderGroundedLookup("world", domain.EN, domain.ZH_HANS, []domain.EvidenceRecord{ev})
			},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			req, err := tc.rendered()
			if err != nil {
				t.Fatalf("render error: %v", err)
			}
			if got := sha(req.UserPrompt); got != tc.userSHA {
				t.Errorf("user prompt diverged from Python:\n got %s\nwant %s", got, tc.userSHA)
			}
			if req.MaxOutputTokens != tc.tokens {
				t.Errorf("token budget %d want %d", req.MaxOutputTokens, tc.tokens)
			}
		})
	}
}

func TestSystemPromptsMatchPythonVectors(t *testing.T) {
	cases := map[string]string{
		SystemPromptV1:            "3a7484af20af963b4eb37eccab996d4e424e4d3e9566f2d96be02766cff495a5",
		TranslationSystemPromptV1: "c67f881942047dd1367005e1b5a1c04ed0112c3becb708c231fdeb4ced6492ca",
		RewriteSystemPromptV5:     "cc9ce6db6800ee6c67a1138954b6181d74151a114a6129072bd2f550c03d1d65",
	}
	for prompt, want := range cases {
		if got := sha(prompt); got != want {
			t.Errorf("system prompt diverged:\n got %s\nwant %s", got, want)
		}
	}
}

func TestUnsupportedDirectionsError(t *testing.T) {
	var e Engine
	if _, err := e.RenderLookup("world", domain.ZH_HANS, domain.EN); err != nil {
		t.Fatalf("zh->en lookup should be supported: %v", err)
	}
	if _, err := e.RenderTranslation("hi", domain.EN, domain.EN); err == nil {
		t.Fatal("en->en translation must error")
	}
	if _, err := e.RenderGroundedLookup("world", domain.ZH_HANS, domain.EN, nil); err == nil {
		t.Fatal("grounded zh->en must error")
	}
}

func TestSubstituteEscapesAndUnknownPlaceholders(t *testing.T) {
	got, err := substitute("cost $$5 for $name and ${other}", map[string]string{"name": "n", "other": "o"})
	if err != nil || got != "cost $5 for n and o" {
		t.Fatalf("escape/placeholder handling wrong: %q %v", got, err)
	}
	if _, err := substitute("$missing", map[string]string{}); err == nil {
		t.Fatal("unknown placeholder must error (parity with KeyError)")
	}
}
