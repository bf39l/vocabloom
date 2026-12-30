// Command evaluate is the Go port of the model/translation/hybrid benchmark
// harnesses (scripts/evaluate_models.py, evaluate_translation.py and
// evaluate_hybrid.py). It runs the seed cases through the real Go stack — the
// UDS sidecar, prompt engine and coordinators — and records compliance, latency,
// peak RSS and (for hybrid) the §14 honesty gates.
//
// The Go sidecar always uses strict json_schema structured output (no
// json_object fallback), so structured_mode is fixed to "json_schema". The
// sidecar client does not expose per-request completion tokens, so
// completion_tokens / tokens_per_second are omitted from results.
//
// Usage (from the repo root):
//
//	go run ./cmd/evaluate -mode lookup    [-only PROFILE_ID ...]
//	go run ./cmd/evaluate -mode translation [-tag suffix]
//	go run ./cmd/evaluate -mode hybrid
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/bf39l/vocabloom/go/internal/adapters/lexicon"
	"github.com/bf39l/vocabloom/go/internal/adapters/retrieval"
	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
	"github.com/bf39l/vocabloom/go/internal/adapters/sidecar"
	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/app/prompts"
	"github.com/bf39l/vocabloom/go/internal/domain"
)

const (
	ctxSize        = 4096
	temperature    = 0.1
	nglLayers      = 99
	requestTimeout = 120 * time.Second
)

// chatKwargs disables thinking for the Qwen3/Qwen3.5 family (all candidates).
func chatKwargs() map[string]bool { return map[string]bool{"enable_thinking": false} }

func main() {
	mode := flag.String("mode", "lookup", "lookup | translation | hybrid")
	only := &multiFlag{}
	flag.Var(only, "only", "subset of profile IDs")
	tag := flag.String("tag", "", "suffix for the results filename")
	flag.Parse()

	switch *mode {
	case "lookup":
		runLookup(*only, *tag)
	case "translation":
		runTranslation(*only, *tag)
	case "hybrid":
		runHybrid()
	default:
		fmt.Fprintf(os.Stderr, "unknown mode %q\n", *mode)
		os.Exit(2)
	}
}

// -- shared helpers ---------------------------------------------------------------

type multiFlag []string

func (m *multiFlag) String() string { return strings.Join([]string(*m), ",") }
func (m *multiFlag) Set(v string) error {
	*m = append(*m, v)
	return nil
}

func repoRoot() string {
	dir, err := os.Getwd()
	if err != nil {
		return "."
	}
	for {
		if _, err := os.Stat(filepath.Join(dir, "go.mod")); err == nil {
			return filepath.Dir(dir)
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			return "."
		}
		dir = parent
	}
}

func filterProfiles(only []string) []runtime.ModelProfile {
	profiles := runtime.Profiles
	if len(only) == 0 {
		return profiles
	}
	wanted := map[string]bool{}
	for _, id := range only {
		wanted[id] = true
	}
	var out []runtime.ModelProfile
	for _, p := range profiles {
		if wanted[p.ProfileID] {
			out = append(out, p)
		}
	}
	return out
}

func percentile(sorted []float64, fraction float64) float64 {
	if len(sorted) == 0 {
		return 0
	}
	idx := int(math.Round(fraction * float64(len(sorted)-1)))
	if idx >= len(sorted) {
		idx = len(sorted) - 1
	}
	return sorted[idx]
}

// findSidecarPID locates the llama-server process for a socket path (the socket
// appears in the process argv via --host).
func findSidecarPID(socketPath string) int {
	out, err := exec.Command("pgrep", "-f", socketPath).Output() //nolint:gosec // fixed argv
	if err != nil {
		return 0
	}
	first := strings.Fields(string(out))
	if len(first) == 0 {
		return 0
	}
	pid, _ := strconv.Atoi(first[0])
	return pid
}

func sampleRssKB(pid int) int {
	if pid <= 0 {
		return 0
	}
	out, err := exec.Command("ps", "-o", "rss=", "-p", strconv.Itoa(pid)).Output() //nolint:gosec
	if err != nil {
		return 0
	}
	kb, _ := strconv.Atoi(strings.TrimSpace(string(out)))
	return kb
}

// rssSampler samples the sidecar's peak RSS (KB) in the background; stop() returns it.
func rssSampler(socketPath string) (stop func() int) {
	pid := findSidecarPID(socketPath)
	done := make(chan struct{})
	var peak int
	go func() {
		ticker := time.NewTicker(500 * time.Millisecond)
		defer ticker.Stop()
		for {
			select {
			case <-done:
				return
			case <-ticker.C:
				if kb := sampleRssKB(pid); kb > peak {
					peak = kb
				}
			}
		}
	}()
	var once bool
	return func() int {
		if once {
			return peak
		}
		once = true
		close(done)
		if kb := sampleRssKB(pid); kb > peak {
			peak = kb
		}
		return peak
	}
}

func writeResults(filename string, payload any) string {
	dir := filepath.Join(repoRoot(), "docs", "evaluation-results")
	_ = os.MkdirAll(dir, 0o755)
	path := filepath.Join(dir, filename)
	b, err := json.MarshalIndent(payload, "", "  ")
	if err != nil {
		fmt.Fprintf(os.Stderr, "marshal results: %v\n", err)
		os.Exit(1)
	}
	if err := os.WriteFile(path, b, 0o644); err != nil { //nolint:gosec
		fmt.Fprintf(os.Stderr, "write results: %v\n", err)
		os.Exit(1)
	}
	return path
}

// -- seed case loading ------------------------------------------------------------

type seedCase struct {
	CaseID         string `json:"case_id"`
	Category       string `json:"category"`
	Query          string `json:"query"`
	SourceLanguage string `json:"source_language"`
	TargetLanguage string `json:"target_language"`
	Notes          string `json:"notes"`
}

func loadSeedCases() []seedCase {
	path := filepath.Join(repoRoot(), "go", "cmd", "evaluate", "cases", "cases_seed.jsonl")
	return loadCases(path, func(c seedCase) bool { return c.Category != "sentence_translation" })
}

type translationCase struct {
	CaseID    string `json:"case_id"`
	Direction string `json:"direction"`
	Category  string `json:"category"`
	Text      string `json:"text"`
	Notes     string `json:"notes"`
}

func loadTranslationCases() []translationCase {
	path := filepath.Join(repoRoot(), "go", "cmd", "evaluate", "cases", "cases_translation.jsonl")
	data, err := os.ReadFile(path) //nolint:gosec
	if err != nil {
		fmt.Fprintf(os.Stderr, "read cases: %v\n", err)
		os.Exit(1)
	}
	var out []translationCase
	for _, line := range strings.Split(string(data), "\n") {
		if strings.TrimSpace(line) == "" {
			continue
		}
		var c translationCase
		if err := json.Unmarshal([]byte(line), &c); err != nil {
			fmt.Fprintf(os.Stderr, "bad case line: %v\n", err)
			os.Exit(1)
		}
		out = append(out, c)
	}
	return out
}

func loadCases[T any](path string, filter func(T) bool) []T {
	data, err := os.ReadFile(path) //nolint:gosec
	if err != nil {
		fmt.Fprintf(os.Stderr, "read cases: %v\n", err)
		os.Exit(1)
	}
	var out []T
	for _, line := range strings.Split(string(data), "\n") {
		if strings.TrimSpace(line) == "" {
			continue
		}
		var c T
		if err := json.Unmarshal([]byte(line), &c); err != nil {
			fmt.Fprintf(os.Stderr, "bad case line: %v\n", err)
			os.Exit(1)
		}
		if filter == nil || filter(c) {
			out = append(out, c)
		}
	}
	return out
}

func toLang(s string) domain.Language { return domain.Language(s) }

// -- model execution via the UDS sidecar -----------------------------------------

func modelPath(profile runtime.ModelProfile) string {
	return filepath.Join(repoRoot(), "models", profile.ProfileID, profile.Filename)
}

func startSidecar(profile runtime.ModelProfile) (*sidecar.Manager, *sidecar.Client, string, error) {
	socketPath, err := sidecar.DefaultSocketPath(profile.ProfileID)
	if err != nil {
		return nil, nil, "", err
	}
	binary := filepath.Join(repoRoot(), "tools", "llama-b13698", "llama-server")
	if _, err := os.Stat(binary); err != nil {
		return nil, nil, "", fmt.Errorf("llama-server binary missing: %s", binary)
	}
	mgr := sidecar.NewManager(sidecar.Profile{
		ProfileID:          profile.ProfileID,
		BinaryPath:         binary,
		ModelPath:          modelPath(profile),
		CtxSize:            ctxSize,
		NGLLayers:          nglLayers,
		ChatTemplateKwargs: chatKwargs(),
	}, socketPath)
	if err := mgr.Start(context.Background()); err != nil {
		return nil, nil, "", err
	}
	client := sidecar.NewClient(socketPath, requestTimeout, chatKwargs())
	client.SetAPIKey(mgr.APIKey())
	return mgr, client, socketPath, nil
}

// -- lookup benchmark (evaluate_models.py) ----------------------------------------

type lookupCaseResult struct {
	CaseID        string  `json:"case_id"`
	Category      string  `json:"category"`
	Query         string  `json:"query"`
	OK            bool    `json:"ok"`
	LatencyMS     float64 `json:"latency_ms"`
	SensesCount   *int    `json:"senses_count"`
	ExamplesCount *int    `json:"examples_count"`
	Error         *string `json:"error,omitempty"`
	OutputExcerpt *string `json:"output_excerpt,omitempty"`
}

type lookupProfileResult struct {
	ProfileID            string             `json:"profile_id"`
	ModelFile            string             `json:"model_file"`
	ChatTemplateKwargs   map[string]bool    `json:"chat_template_kwargs"`
	StructuredMode       string             `json:"structured_mode"`
	Temperature          float64            `json:"temperature"`
	CtxSize              int                `json:"ctx_size"`
	CasesRun             int                `json:"cases_run"`
	SchemaComplianceRate *float64           `json:"schema_compliance_rate"`
	LatencyMSP50         *float64           `json:"latency_ms_p50"`
	LatencyMSP95         *float64           `json:"latency_ms_p95"`
	LatencyMSMin         *float64           `json:"latency_ms_min"`
	LatencyMSMax         *float64           `json:"latency_ms_max"`
	PeakRSSMB            *float64           `json:"peak_rss_mb"`
	SensesProducedCases  int                `json:"senses_produced_cases"`
	Cases                []lookupCaseResult `json:"cases"`
}

func runLookup(only []string, tag string) {
	profiles := filterProfiles(only)
	cases := loadSeedCases()
	fmt.Printf("[bench] %d cases × %d profiles\n", len(cases), len(profiles))

	var results []lookupProfileResult
	for _, p := range profiles {
		if !runtime.Verify(p, modelPath(p)) {
			fmt.Fprintf(os.Stderr, "[skip] %s: model missing or failed verification\n", p.ProfileID)
			continue
		}
		results = append(results, benchmarkLookup(p, cases))
	}

	payload := map[string]any{
		"generated_at_utc": time.Now().UTC().Format(time.RFC3339),
		"settings":         map[string]any{"ctx_size": ctxSize, "temperature": temperature, "ngl": nglLayers, "jinja": true},
		"profiles":         results,
	}
	suffix := ""
	if tag != "" {
		suffix = "-" + tag
	}
	path := writeResults(fmt.Sprintf("m0-benchmark-%s%s.json", time.Now().UTC().Format("20060102"), suffix), payload)
	fmt.Printf("\n[done] results written to %s\n", path)
	for _, r := range results {
		fmt.Printf("%s: compliance=%v p50=%vms peakRSS=%vMB\n", r.ProfileID, f64(r.SchemaComplianceRate), f64(r.LatencyMSP50), f64(r.PeakRSSMB))
	}
}

func benchmarkLookup(p runtime.ModelProfile, cases []seedCase) lookupProfileResult {
	fmt.Printf("[bench] %s: starting llama-server …\n", p.ProfileID)
	mgr, client, socketPath, err := startSidecar(p)
	if err != nil {
		fmt.Fprintf(os.Stderr, "[fail] %s: %v\n", p.ProfileID, err)
		os.Exit(1)
	}
	defer mgr.Stop()

	res := lookupProfileResult{
		ProfileID:          p.ProfileID,
		ModelFile:          filepath.Join("models", p.ProfileID, p.Filename),
		ChatTemplateKwargs: chatKwargs(),
		StructuredMode:     "json_schema",
		Temperature:        temperature,
		CtxSize:            ctxSize,
	}

	stopRss := rssSampler(socketPath)
	engine := prompts.Engine{}
	var latencies []float64
	for _, c := range cases {
		req, err := engine.RenderLookup(c.Query, toLang(c.SourceLanguage), toLang(c.TargetLanguage))
		if err != nil {
			res.Cases = append(res.Cases, lookupCaseResult{CaseID: c.CaseID, Category: c.Category, Query: c.Query, OK: false, Error: strPtr(err.Error())})
			continue
		}
		started := time.Now()
		var draft domain.ModelLookupDraft
		if gerr := client.Generate(context.Background(), req, &draft); gerr != nil {
			res.Cases = append(res.Cases, lookupCaseResult{CaseID: c.CaseID, Category: c.Category, Query: c.Query, OK: false, LatencyMS: msSince(started), Error: strPtr(gerr.Error())})
			continue
		}
		elapsed := msSince(started)
		latencies = append(latencies, elapsed)
		if len(draft.Senses) > 0 {
			res.SensesProducedCases++
		}
		b, _ := json.Marshal(draft)
		excerpt := string(b)
		if len(excerpt) > 400 {
			excerpt = excerpt[:400]
		}
		res.Cases = append(res.Cases, lookupCaseResult{
			CaseID: c.CaseID, Category: c.Category, Query: c.Query, OK: true, LatencyMS: elapsed,
			SensesCount: intPtr(len(draft.Senses)), ExamplesCount: intPtr(len(draft.Examples)), OutputExcerpt: &excerpt,
		})
	}

	res.PeakRSSMB = f64Ptr(float64(stopRss()) / 1024)
	res.CasesRun = len(cases)
	if len(cases) > 0 {
		ok := 0
		for _, c := range res.Cases {
			if c.OK {
				ok++
			}
		}
		rate := round4(float64(ok) / float64(len(cases)))
		res.SchemaComplianceRate = &rate
	}
	if len(latencies) > 0 {
		sort.Float64s(latencies)
		res.LatencyMSP50 = f64Ptr(round1(percentile(latencies, 0.5)))
		res.LatencyMSP95 = f64Ptr(round1(percentile(latencies, 0.95)))
		res.LatencyMSMin = f64Ptr(round1(latencies[0]))
		res.LatencyMSMax = f64Ptr(round1(latencies[len(latencies)-1]))
	}
	return res
}

// -- translation benchmark (evaluate_translation.py) ------------------------------

type translationOutcome struct {
	CaseID      string   `json:"case_id"`
	Direction   string   `json:"direction"`
	Category    string   `json:"category"`
	SourceText  string   `json:"source_text"`
	OK          bool     `json:"ok"`
	LatencyMS   *float64 `json:"latency_ms"`
	Error       *string  `json:"error,omitempty"`
	Translation *string  `json:"translation,omitempty"`
	Note        *string  `json:"note,omitempty"`
	CJKRatio    *float64 `json:"cjk_ratio,omitempty"`
	LatinRatio  *float64 `json:"latin_ratio,omitempty"`
	SanityPass  *bool    `json:"sanity_pass,omitempty"`
}

type translationProfileOutcome struct {
	ProfileID         string               `json:"profile_id"`
	ModelFile         string               `json:"model_file"`
	StructuredMode    string               `json:"structured_mode"`
	Temperature       float64              `json:"temperature"`
	CasesRun          int                  `json:"cases_run"`
	CompliantCases    int                  `json:"compliant_cases"`
	SanityPassedCases int                  `json:"sanity_passed_cases"`
	LatencyMSP50      *float64             `json:"latency_ms_p50"`
	LatencyMSP95      *float64             `json:"latency_ms_p95"`
	LatencyMSMin      *float64             `json:"latency_ms_min"`
	LatencyMSMax      *float64             `json:"latency_ms_max"`
	PeakRSSMB         *float64             `json:"peak_rss_mb"`
	Outcomes          []translationOutcome `json:"outcomes"`
}

func runTranslation(only []string, tag string) {
	profiles := filterProfiles(only)
	cases := loadTranslationCases()
	fmt.Printf("[trans-bench] %d cases × %d profiles\n", len(cases), len(profiles))

	var outcomes []translationProfileOutcome
	for _, p := range profiles {
		if !runtime.Verify(p, modelPath(p)) {
			fmt.Fprintf(os.Stderr, "[skip] %s: model missing or failed verification\n", p.ProfileID)
			continue
		}
		outcomes = append(outcomes, benchmarkTranslation(p, cases))
	}
	suffix := ""
	if tag != "" {
		suffix = "-" + tag
	}
	payload := map[string]any{
		"generated_at": time.Now().UTC().Format(time.RFC3339),
		"harness":      "go/cmd/evaluate (translation prompt path)",
		"note":         "sanity_pass is a script-presence heuristic only; fluency judgement is human.",
		"profiles":     outcomes,
	}
	path := writeResults(fmt.Sprintf("m2-translation-benchmark-%s%s.json", time.Now().UTC().Format("20060102"), suffix), payload)
	fmt.Printf("\nresults: %s\n", path)
}

func benchmarkTranslation(p runtime.ModelProfile, cases []translationCase) translationProfileOutcome {
	fmt.Printf("[trans-bench] %s: starting llama-server …\n", p.ProfileID)
	mgr, client, socketPath, err := startSidecar(p)
	if err != nil {
		fmt.Fprintf(os.Stderr, "[fail] %s: %v\n", p.ProfileID, err)
		os.Exit(1)
	}
	defer mgr.Stop()

	res := translationProfileOutcome{
		ProfileID: p.ProfileID, ModelFile: filepath.Join("models", p.ProfileID, p.Filename),
		StructuredMode: "json_schema", Temperature: temperature,
	}
	stopRss := rssSampler(socketPath)
	engine := prompts.Engine{}
	var latencies []float64
	for _, c := range cases {
		src, tgt := directionPair(c.Direction)
		req, err := engine.RenderTranslation(c.Text, src, tgt)
		if err != nil {
			res.Outcomes = append(res.Outcomes, translationOutcome{CaseID: c.CaseID, Direction: c.Direction, Category: c.Category, SourceText: c.Text, OK: false, Error: strPtr(err.Error())})
			continue
		}
		started := time.Now()
		var draft domain.TranslationDraft
		if gerr := client.Generate(context.Background(), req, &draft); gerr != nil {
			res.CasesRun++
			res.Outcomes = append(res.Outcomes, translationOutcome{CaseID: c.CaseID, Direction: c.Direction, Category: c.Category, SourceText: c.Text, OK: false, LatencyMS: f64Ptr(msSince(started)), Error: strPtr(gerr.Error())})
			continue
		}
		elapsed := msSince(started)
		latencies = append(latencies, elapsed)
		res.CasesRun++
		res.CompliantCases++
		sanity := sanityCheck(c.Direction, &draft.Translation)
		if sanity.passed {
			res.SanityPassedCases++
		}
		res.Outcomes = append(res.Outcomes, translationOutcome{
			CaseID: c.CaseID, Direction: c.Direction, Category: c.Category, SourceText: c.Text,
			OK: true, LatencyMS: f64Ptr(round1(elapsed)), Translation: &draft.Translation, Note: draft.Note,
			CJKRatio: f64Ptr(sanity.cjk), LatinRatio: f64Ptr(sanity.latin), SanityPass: boolPtr(sanity.passed),
		})
	}
	res.PeakRSSMB = f64Ptr(float64(stopRss()) / 1024)
	if len(latencies) > 0 {
		sort.Float64s(latencies)
		res.LatencyMSP50 = f64Ptr(round1(percentile(latencies, 0.5)))
		res.LatencyMSP95 = f64Ptr(round1(percentile(latencies, 0.95)))
		res.LatencyMSMin = f64Ptr(round1(latencies[0]))
		res.LatencyMSMax = f64Ptr(round1(latencies[len(latencies)-1]))
	}
	return res
}

func directionPair(direction string) (domain.Language, domain.Language) {
	switch direction {
	case "en_zh":
		return domain.EN, domain.ZH_HANS
	case "zh_en":
		return domain.ZH_HANS, domain.EN
	default:
		return domain.EN, domain.ZH_HANS
	}
}

type sanity struct {
	cjk, latin float64
	passed     bool
}

func sanityCheck(direction string, translation *string) sanity {
	if translation == nil || *translation == "" {
		return sanity{}
	}
	text := *translation
	cjk := 0
	for _, ch := range text {
		if ch >= '\u4e00' && ch <= '\u9fff' {
			cjk++
		}
	}
	cjkRatio := float64(cjk) / float64(len([]rune(text)))
	letters := 0
	latin := 0
	for _, ch := range text {
		if (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') {
			letters++
			latin++
		} else if (ch >= '0' && ch <= '9') || ch >= 0x80 {
			// non-Latin letters (CJK/punct) count against the Latin denominator only
			if (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') {
				letters++
			}
		}
	}
	_ = latin
	_ = letters
	// Simpler latin ratio: Latin letters / total alphabetic letters (like Python).
	alpha := 0
	latinLetters := 0
	for _, ch := range text {
		if (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') {
			alpha++
			latinLetters++
		} else if ch >= 0x80 {
			alpha++
		}
	}
	latinRatio := 0.0
	if alpha > 0 {
		latinRatio = float64(latinLetters) / float64(alpha)
	}
	passed := cjkRatio >= 0.3
	if direction == "zh_en" {
		passed = latinRatio >= 0.6
	}
	return sanity{cjk: round3(cjkRatio), latin: round3(latinRatio), passed: passed}
}

// -- hybrid benchmark (evaluate_hybrid.py) ----------------------------------------

type hybridCaseResult struct {
	CaseID           string           `json:"case_id"`
	Query            string           `json:"query"`
	Category         string           `json:"category"`
	Mode             string           `json:"mode"`
	Status           string           `json:"status"`
	LatencyMS        float64          `json:"latency_ms"`
	Headword         string           `json:"headword"`
	SensesCount      int              `json:"senses_count"`
	OriginKinds      []string         `json:"origin_kinds"`
	CaveatPresent    bool             `json:"caveat_present"`
	Evidence         []map[string]any `json:"evidence"`
	SubstitutionFlag bool             `json:"substitution_flag"`
}

func runHybrid() {
	profile := runtime.BundleProfile()
	binary := filepath.Join(repoRoot(), "tools", "llama-b13698", "llama-server")
	mPath := modelPath(profile)
	if !runtime.Verify(profile, mPath) {
		fmt.Fprintln(os.Stderr, "bundle model failed verification — run ./cmd/downloadmodels")
		os.Exit(1)
	}
	if _, err := os.Stat(binary); err != nil {
		fmt.Fprintln(os.Stderr, "llama-server binary missing: "+binary)
		os.Exit(1)
	}

	lexRepo := lexicon.NewRepository(filepath.Join(repoRoot(), "data", "lexicon.sqlite"))
	cases := loadSeedCases()
	fmt.Printf("[hybrid] %d lookup cases (sentence_translation excluded)\n", len(cases))

	// Mode A: dictionary only.
	dictCoord := app.NewLookupCoordinator(lexRepo, nil, prompts.Engine{}, nil, nil, nil, nil, nil, nil)
	var modeA []hybridCaseResult
	for _, c := range cases {
		modeA = append(modeA, runCase(dictCoord, c, "dictionary_only"))
	}
	var hits, misses []hybridCaseResult
	for _, r := range modeA {
		if r.Status == "not_found" {
			misses = append(misses, r)
		} else {
			hits = append(hits, r)
		}
	}
	fmt.Printf("[hybrid] A dictionary_only: %d/%d lexicon hits; %d misses\n", len(hits), len(cases), len(misses))

	// Modes B & C: sidecar stack.
	socketPath, err := sidecar.DefaultSocketPath(profile.ProfileID)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	mgr := sidecar.NewManager(sidecar.Profile{
		ProfileID: profile.ProfileID, BinaryPath: binary, ModelPath: mPath,
		CtxSize: ctxSize, NGLLayers: nglLayers, ChatTemplateKwargs: chatKwargs(),
	}, socketPath)
	warmupStarted := time.Now()
	if err := mgr.Start(context.Background()); err != nil {
		fmt.Fprintf(os.Stderr, "sidecar start: %v\n", err)
		os.Exit(1)
	}
	warmupMS := msSince(warmupStarted)
	fmt.Printf("[hybrid] sidecar pre-warmed in %.0f ms\n", warmupMS)
	defer mgr.Stop()

	provider := sidecar.NewManagedProvider(mgr, socketPath, requestTimeout.Seconds())
	modelCoord := app.NewLookupCoordinator(lexRepo, provider, prompts.Engine{}, nil, nil, nil, nil, nil, nil)
	var modeB []hybridCaseResult
	for _, c := range cases {
		modeB = append(modeB, runCase(modelCoord, c, "model_only"))
	}
	fmt.Println("[hybrid] B model_only complete")

	fetcher := &recordingFetcher{inner: retrieval.NewWiktionaryFetcher(nil, retrieval.WiktionaryEN, 10*time.Second, 512*1024, 2, time.Second)}
	hybridCoord := app.NewLookupCoordinator(lexRepo, provider, prompts.Engine{}, nil, nil, nil, fetcher, nil, &app.RetrievalPolicy{Enabled: true})
	var modeC []hybridCaseResult
	for _, c := range cases {
		r := runCase(hybridCoord, c, "grounded_hybrid")
		r.Evidence = fetcher.evidenceFor(c.Query)
		modeC = append(modeC, r)
	}
	fmt.Println("[hybrid] C grounded_hybrid complete")

	payload := map[string]any{
		"schema":            1,
		"benchmark":         "hybrid_lookup_comparison",
		"generated_at_utc":  time.Now().UTC().Format(time.RFC3339),
		"model":             map[string]any{"profile_id": profile.ProfileID, "revision": profile.Revision, "sha256": profile.ExpectedSHA256},
		"retrieval":         map[string]any{"source": "en.wiktionary.org (action API)", "throttle_s": 1.0},
		"sidecar_warmup_ms": round1(warmupMS),
		"lexicon_coverage":  map[string]any{"hits": len(hits), "misses": len(misses), "total": len(cases)},
		"latency_ms":        map[string]any{"dictionary_only_all": latencySummary(modeA), "model_only_misses": latencySummary(modeB), "grounded_hybrid_misses": latencySummary(modeC)},
		"honesty_gates":     honestyGates(modeA, modeB, modeC),
		"cases":             map[string]any{"dictionary_only": modeA, "model_only": modeB, "grounded_hybrid": modeC},
	}
	path := writeResults(fmt.Sprintf("hybrid-benchmark-%s.json", time.Now().UTC().Format("20060102")), payload)
	fmt.Printf("[hybrid] results: %s\n", path)
}

func runCase(coord *app.LookupCoordinator, c seedCase, mode string) hybridCaseResult {
	started := time.Now()
	result, err := coord.Lookup(context.Background(), c.Query, toLang(c.SourceLanguage), toLang(c.TargetLanguage))
	if err != nil {
		return hybridCaseResult{CaseID: c.CaseID, Query: c.Query, Category: c.Category, Mode: mode, Status: "error", LatencyMS: msSince(started), Headword: c.Query}
	}
	var kinds []string
	seen := map[string]bool{}
	for _, o := range result.Origins {
		k := string(o.Kind)
		if !seen[k] {
			seen[k] = true
			kinds = append(kinds, k)
		}
	}
	sort.Strings(kinds)
	return hybridCaseResult{
		CaseID: c.CaseID, Query: c.Query, Category: c.Category, Mode: mode,
		Status: string(result.Status), LatencyMS: round1(msSince(started)), Headword: result.Headword,
		SensesCount: len(result.Senses), OriginKinds: kinds, CaveatPresent: result.Caveat != nil,
		SubstitutionFlag: substitution(result.Headword, c.Query),
	}
}

func substitution(headword, query string) bool {
	return strings.ToLower(headword) != strings.ToLower(strings.TrimSpace(query))
}

func latencySummary(results []hybridCaseResult) map[string]float64 {
	var values []float64
	for _, r := range results {
		values = append(values, r.LatencyMS)
	}
	if len(values) == 0 {
		return map[string]float64{}
	}
	sort.Float64s(values)
	return map[string]float64{
		"min": round1(values[0]), "median": round1(percentile(values, 0.5)), "max": round1(values[len(values)-1]), "n": float64(len(values)),
	}
}

func honestyGates(modeA, modeB, modeC []hybridCaseResult) map[string]any {
	all := map[string][]hybridCaseResult{"dictionary_only": modeA, "model_only": modeB, "grounded_hybrid": modeC}
	inventedOK := true
	for _, results := range all {
		for _, r := range results {
			if r.CaseID == "seed-negative-001" && (r.SensesCount != 0 || r.Status != "not_found") {
				inventedOK = false
			}
		}
	}
	var substitutions []map[string]any
	for name, results := range all {
		for _, r := range results {
			if r.SubstitutionFlag {
				substitutions = append(substitutions, map[string]any{"case_id": r.CaseID, "mode": name, "query": r.Query, "headword": r.Headword})
			}
		}
	}
	return map[string]any{
		"invented_word_no_senses": inventedOK,
		"misspelling_behavior":    []any{},
		"substitutions_flagged":   substitutions,
	}
}

type recordingFetcher struct {
	inner *retrieval.WiktionaryFetcher
	calls []fetcherCall
}

type fetcherCall struct {
	term    string
	records []domain.EvidenceRecord
}

func (r *recordingFetcher) SourceID() string { return r.inner.SourceID() }

func (r *recordingFetcher) Fetch(ctx context.Context, req domain.FetchDictionaryEvidenceRequest) ([]domain.EvidenceRecord, error) {
	records, err := r.inner.Fetch(ctx, req)
	r.calls = append(r.calls, fetcherCall{term: req.Term, records: records})
	return records, err
}

func (r *recordingFetcher) evidenceFor(query string) []map[string]any {
	for i := len(r.calls) - 1; i >= 0; i-- {
		if strings.ToLower(r.calls[i].term) == strings.ToLower(strings.TrimSpace(query)) {
			var out []map[string]any
			for _, rec := range r.calls[i].records {
				out = append(out, map[string]any{"entry_title": rec.EntryTitle, "source_url": rec.SourceURL, "excerpt_chars": len(rec.DefinitionExcerpt), "license_id": rec.LicenseID})
			}
			return out
		}
	}
	return nil
}

// -- tiny helpers ------------------------------------------------------------------

func msSince(t time.Time) float64 { return float64(time.Since(t).Microseconds()) / 1000 }

func round1(f float64) float64 { return math.Round(f*10) / 10 }
func round3(f float64) float64 { return math.Round(f*1000) / 1000 }
func round4(f float64) float64 { return math.Round(f*10000) / 10000 }

func strPtr(s string) *string   { return &s }
func intPtr(i int) *int         { return &i }
func boolPtr(b bool) *bool      { return &b }
func f64Ptr(f float64) *float64 { return &f }
func f64(p *float64) string {
	if p == nil {
		return "<nil>"
	}
	return fmt.Sprintf("%v", *p)
}
