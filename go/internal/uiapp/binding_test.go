package uiapp

import (
	"context"
	"encoding/base64"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/bf39l/vocabloom/go/internal/adapters/runtime"
	"github.com/bf39l/vocabloom/go/internal/adapters/secrets"
	"github.com/bf39l/vocabloom/go/internal/adapters/sqlite"
	"github.com/bf39l/vocabloom/go/internal/app"
	"github.com/bf39l/vocabloom/go/internal/app/prompts"
	"github.com/bf39l/vocabloom/go/internal/domain"
	"github.com/bf39l/vocabloom/go/internal/testing/fakes"
)

func TestProvenanceLabelPrecedenceAndCachedSuffix(t *testing.T) {
	cases := []struct {
		name   string
		result domain.LookupResult
		want   string
	}{
		{"not found wins over everything", domain.LookupResult{Status: domain.StatusNotFound, Origins: []domain.Origin{{Kind: domain.KindLexicon}}}, "No result"},
		{"lexicon only", domain.LookupResult{Status: domain.StatusFound, Origins: []domain.Origin{{Kind: domain.KindLexicon}}}, "Verified local dictionary data"},
		{"web beats ai", domain.LookupResult{Status: domain.StatusFound, Origins: []domain.Origin{{Kind: domain.KindAIGenerated}, {Kind: domain.KindWeb}}}, "Web-sourced — AI explanation"},
		{"ai only", domain.LookupResult{Status: domain.StatusFound, Origins: []domain.Origin{{Kind: domain.KindAIGenerated}}}, "AI-generated — unverified"},
		{"cached suffix", domain.LookupResult{Status: domain.StatusFound, Cached: true, Origins: []domain.Origin{{Kind: domain.KindLexicon}}}, "Verified local dictionary data (cached)"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := ProvenanceLabel(&tc.result); got != tc.want {
				t.Errorf("ProvenanceLabel() = %q, want %q", got, tc.want)
			}
		})
	}
}

func TestTranslationProvenanceLabel(t *testing.T) {
	cases := []struct {
		result domain.TranslationResult
		want   string
	}{
		{domain.TranslationResult{EvidenceKind: domain.KindAIGenerated}, "AI-generated — unverified"},
		{domain.TranslationResult{EvidenceKind: domain.KindAIGenerated, Cached: true}, "AI-generated — unverified (cached)"},
		{domain.TranslationResult{EvidenceKind: domain.KindWeb}, "Web-sourced — AI explanation"},
		{domain.TranslationResult{Status: domain.StatusNotFound}, "No result"},
	}
	for _, tc := range cases {
		if got := TranslationProvenanceLabel(&tc.result); got != tc.want {
			t.Errorf("TranslationProvenanceLabel() = %q, want %q", got, tc.want)
		}
	}
}

func TestAppLookupAndTranslateThroughFakes(t *testing.T) {
	lex := &fakes.FakeLexiconRepository{
		Entries: map[string][]domain.LexicalEntry{
			"en/run": {{EntryID: "demo-en-3", Headword: "run", Language: domain.EN, SourceID: "demo-fixture"}},
		},
	}
	caches := fakes.NewInMemoryCaches()
	ctx := &app.CacheContext{ModelFingerprint: "test", PromptVersion: "v4", SchemaVersion: 1, DatasetVersion: "dev"}
	a := &App{
		LookupCoord: app.NewLookupCoordinator(lex, nil, nil, &fakes.RecordingHistoryStore{Enabled: true}, caches, ctx, nil, nil, nil),
	}
	view, err := a.Lookup("run", "", "")
	if err != nil {
		t.Fatalf("lookup: %v", err)
	}
	if view.ProvenanceLabel != "Verified local dictionary data" {
		t.Errorf("label wrong: %q", view.ProvenanceLabel)
	}

	a.TranslateCo = app.NewTranslationCoordinator(nil, nil, caches, &fakes.RecordingHistoryStore{Enabled: true}, ctx)
	_, err = a.Translate("   ", domain.EN, domain.ZH_HANS)
	if err == nil {
		t.Error("empty input must error honestly")
	}
}

func TestProcessLogEmitsLifecycleLines(t *testing.T) {
	lex := &fakes.FakeLexiconRepository{
		Entries: map[string][]domain.LexicalEntry{
			"en/run": {{EntryID: "demo-en-3", Headword: "run", Language: domain.EN, SourceID: "demo-fixture"}},
		},
	}
	ctx := &app.CacheContext{ModelFingerprint: "test", PromptVersion: "v4", SchemaVersion: 1, DatasetVersion: "dev"}
	a := &App{LookupCoord: app.NewLookupCoordinator(lex, nil, nil, &fakes.RecordingHistoryStore{Enabled: true}, fakes.NewInMemoryCaches(), ctx, nil, nil, nil)}

	var lines []string
	a.SetEmitter(func(line string) { lines = append(lines, line) })
	view, err := a.Lookup("run", "", "")
	if err != nil {
		t.Fatalf("lookup: %v", err)
	}
	wantFinish := "dictionary: " + string(view.Result.Status)
	if len(lines) != 2 || !strings.Contains(lines[0], "looking up run") || lines[1] != wantFinish {
		t.Errorf("process log lines wrong: %v (want finish %q)", lines, wantFinish)
	}
}

func TestCancelWithNothingActiveIsSafe(t *testing.T) {
	a := &App{}
	a.CancelLookup() // must not panic or block
	a.CancelTranslate()
}

func TestCancelledLookupSurfacesContextError(t *testing.T) {
	// A lexicon that blocks until its context is cancelled proves the binding's
	// cancel path reaches the coordinator call.
	blocking := &blockingLexicon{release: make(chan struct{})}
	ctx := &app.CacheContext{ModelFingerprint: "test", PromptVersion: "v4", SchemaVersion: 1, DatasetVersion: "dev"}
	a := &App{LookupCoord: app.NewLookupCoordinator(blocking, nil, nil, nil, fakes.NewInMemoryCaches(), ctx, nil, nil, nil)}

	done := make(chan error, 1)
	go func() {
		_, err := a.Lookup("run", "", "")
		done <- err
	}()
	time.Sleep(20 * time.Millisecond)
	a.CancelLookup()
	if err := <-done; err == nil {
		t.Error("cancelled lookup must surface an error, never a fabricated result")
	}
	close(blocking.release)
}

type blockingLexicon struct{ release chan struct{} }

func (b *blockingLexicon) LookupExact(ctx context.Context, _ string, _ domain.Language) ([]domain.LexicalEntry, error) {
	select {
	case <-ctx.Done():
		return nil, ctx.Err()
	case <-b.release:
		return nil, nil
	}
}

func (b *blockingLexicon) LookupLemmaFor(context.Context, string, domain.Language) (*string, error) {
	return nil, nil
}

// streamingProvider emits reasoning deltas through the request hook, mirroring the
// sidecar's SSE path so the binding's event wiring is exercised end to end.
type streamingProvider struct{ deltas []string }

func (p *streamingProvider) Generate(_ context.Context, _ domain.GenerationRequest, out any) error {
	return nil
}

func (p *streamingProvider) GenerateWithReasoning(_ context.Context, req domain.GenerationRequest, out any) (*string, error) {
	if req.OnReasoningDelta != nil {
		for _, d := range p.deltas {
			req.OnReasoningDelta(d)
		}
	}
	draft, ok := out.(*domain.ModelRewriteDraft)
	if !ok {
		return nil, errors.New("unexpected draft type")
	}
	draft.Rewritten = "rewritten text"
	joined := strings.Join(p.deltas, "")
	return &joined, nil
}

func (p *streamingProvider) Close() error { return nil }

func TestComposeStreamsReasoningEventsAndLabels(t *testing.T) {
	prov := &streamingProvider{deltas: []string{"think-1", "-2"}}
	caches := fakes.NewInMemoryCaches()
	ctx := &app.CacheContext{ModelFingerprint: "test", PromptVersion: "v4", SchemaVersion: 1, DatasetVersion: "dev"}
	a := &App{ComposeCoord: app.NewComposeCoordinator(prov, composePrompts{}, caches, &fakes.RecordingHistoryStore{Enabled: true}, ctx)}

	var events []string
	a.SetEventEmitter(func(name string, payload any) {
		if name == "compose-reasoning" {
			events = append(events, payload.(string))
		}
	})
	view, err := a.Compose("hello world", "friendly")
	if err != nil {
		t.Fatalf("compose: %v", err)
	}
	if len(events) != 2 || events[0] != "think-1" || events[1] != "-2" {
		t.Errorf("reasoning events wrong: %v", events)
	}
	if view.ProvenanceLabel != "AI-generated — unverified" {
		t.Errorf("label wrong: %q", view.ProvenanceLabel)
	}
	if view.Result.Rewritten == nil || *view.Result.Rewritten != "rewritten text" {
		t.Errorf("result lost: %+v", view.Result)
	}
}

type composePrompts struct{}

func (composePrompts) RenderRewrite(text, tone string, _ *bool, onDelta func(string)) (domain.GenerationRequest, error) {
	return domain.GenerationRequest{SystemPrompt: "s", UserPrompt: text + "|" + tone, MaxOutputTokens: 10, OnReasoningDelta: onDelta}, nil
}

func TestHistoryAndSettingsBindingsAgainstRealStore(t *testing.T) {
	dir := t.TempDir()
	store, err := sqlite.NewAppStateRepository(filepath.Join(dir, "app.sqlite"))
	if err != nil {
		t.Fatalf("open store: %v", err)
	}
	defer store.Close()

	a := &App{Store: store}
	ctx := context.Background()
	rec := domain.HistoryRecord{Query: "run", Title: "run", Kind: "lookup", Status: domain.StatusFound, ResultJSON: "{}"}
	if err := store.RecordHistory(ctx, rec); err != nil {
		t.Fatalf("record: %v", err)
	}
	items, err := a.ListHistory(10, nil, "")
	if err != nil || len(items) != 1 {
		t.Fatalf("list history: %v %+v", err, items)
	}
	if err := a.DeleteHistory(items[0].ID); err != nil {
		t.Fatalf("delete: %v", err)
	}
	items, _ = a.ListHistory(10, nil, "")
	if len(items) != 0 {
		t.Errorf("delete must remove the row: %+v", items)
	}

	if v, err := a.GetSetting("theme", "system"); err != nil || v != "system" {
		t.Errorf("default setting wrong: %q %v", v, err)
	}
	if err := a.SetSetting("backend", "remote-openai"); err != nil {
		t.Fatalf("set setting: %v", err)
	}
	if v, _ := a.GetSetting("backend", "local"); v != "remote-openai" {
		t.Errorf("setting round trip wrong: %q", v)
	}

	// Nil store degrades honestly instead of panicking.
	bare := &App{}
	if items, err := bare.ListHistory(10, nil, ""); err != nil || len(items) != 0 {
		t.Errorf("nil store must be honest empty: %v %+v", err, items)
	}
	if v, _ := bare.GetSetting("theme", "system"); v != "system" {
		t.Errorf("nil store default wrong: %q", v)
	}
}

func TestFavouritesBindingsAgainstRealStore(t *testing.T) {
	dir := t.TempDir()
	store, err := sqlite.NewAppStateRepository(filepath.Join(dir, "app.sqlite"))
	if err != nil {
		t.Fatalf("open store: %v", err)
	}
	defer store.Close()

	a := &App{Favs: store}
	labelID, err := a.CreateLabel("Games", nil)
	if err != nil || labelID == 0 {
		t.Fatalf("create label: %v id=%d", err, labelID)
	}
	snapshot := `{"query":"run"}`
	if err := a.AddFavourite("run", domain.EN, nil, strPtrLocal("a note"), &labelID, &snapshot); err != nil {
		t.Fatalf("add favourite: %v", err)
	}
	items, err := a.ListFavourites()
	if err != nil || len(items) != 1 {
		t.Fatalf("list favourites: %v %+v", err, items)
	}
	if len(items[0].LabelPath) != 1 || items[0].LabelPath[0] != "Games" {
		t.Errorf("label path wrong: %v", items[0].LabelPath)
	}
	if err := a.RemoveFavourite("run", domain.EN); err != nil {
		t.Fatalf("remove favourite: %v", err)
	}
	items, _ = a.ListFavourites()
	if len(items) != 0 {
		t.Errorf("remove must clear the row: %+v", items)
	}

	// Nil store degrades honestly.
	bare := &App{}
	if err := bare.AddFavourite("x", domain.EN, nil, nil, nil, nil); err != nil {
		t.Errorf("nil store add must be a no-op: %v", err)
	}
	if items, err := bare.ListFavourites(); err != nil || len(items) != 0 {
		t.Errorf("nil store list must be honest empty: %v %+v", err, items)
	}
}

func strPtrLocal(s string) *string { return &s }

func TestAudioBindingsDataURLAndHonestEmpty(t *testing.T) {
	dir := t.TempDir()
	clipPath := filepath.Join(dir, "run-en-us.ogg")
	if err := os.WriteFile(clipPath, []byte("ogg-bytes"), 0o644); err != nil {
		t.Fatal(err)
	}
	a := &App{}
	got, err := a.Pronunciations("run", domain.EN)
	if err != nil || len(got) != 0 {
		t.Errorf("unwired audio must be honest empty: %v %+v", err, got)
	}

	url, err := a.AudioDataURL(domain.AudioClip{Ext: ".ogg", LocalPath: &clipPath})
	if err != nil {
		t.Fatalf("data url: %v", err)
	}
	if !strings.HasPrefix(url, "data:audio/ogg;base64,") {
		t.Errorf("mime prefix wrong: %q", url[:30])
	}
	decoded, derr := base64.StdEncoding.DecodeString(strings.TrimPrefix(url, "data:audio/ogg;base64,"))
	if derr != nil || string(decoded) != "ogg-bytes" {
		t.Errorf("round trip wrong: %v", derr)
	}

	// Missing file degrades to an error the frontend can surface honestly.
	missing := filepath.Join(dir, "absent.ogg")
	if _, err := a.AudioDataURL(domain.AudioClip{Ext: ".ogg", LocalPath: &missing}); err == nil {
		t.Error("missing clip file must raise, never fabricate audio")
	}
}

func TestBackendSelectionBindingsRoundTrip(t *testing.T) {
	dir := t.TempDir()
	store, err := sqlite.NewAppStateRepository(filepath.Join(dir, "app.sqlite"))
	if err != nil {
		t.Fatalf("open store: %v", err)
	}
	defer store.Close()
	keys := secrets.NewFileKeyStore(filepath.Join(dir, "credentials.json"))

	a := &App{Store: store, Keys: keys}
	view, err := a.GetBackend()
	if err != nil || view.Backend != BackendLocal || view.ProviderType != "openai_compat" || view.HasKey {
		t.Fatalf("default backend wrong: %+v %v", view, err)
	}

	if err := a.SetBackend(BackendRemote); err != nil {
		t.Fatalf("set backend: %v", err)
	}
	if err := a.SaveRemoteConfig("anthropic", "", "claude-x"); err != nil {
		t.Fatalf("save remote config: %v", err)
	}
	if err := a.SaveRemoteKey("anthropic", "sk-ant-test"); err != nil {
		t.Fatalf("save key: %v", err)
	}
	view, _ = a.GetBackend()
	if view.Backend != BackendRemote || view.ProviderType != "anthropic" || view.Model != "claude-x" || !view.HasKey || !view.HasAnthropicKey || view.HasOpenAIKey {
		t.Errorf("backend round trip wrong: %+v", view)
	}

	if err := a.ForgetRemoteKey("anthropic"); err != nil {
		t.Fatalf("forget key: %v", err)
	}
	view, _ = a.GetBackend()
	if view.HasKey || view.HasAnthropicKey {
		t.Error("forgotten key must read as absent")
	}

	// Invalid backend values are ignored (Python's _AI_BACKENDS guard).
	if err := a.SetBackend("bogus"); err != nil {
		t.Fatalf("set bogus backend: %v", err)
	}
	view, _ = a.GetBackend()
	if view.Backend != BackendRemote {
		t.Errorf("bogus backend must be ignored: %+v", view)
	}

	// The secret lives only in the keystore file, never in settings rows.
	var count int
	err = store.DB().QueryRow("SELECT COUNT(*) FROM settings WHERE value LIKE '%sk-ant-test%'").Scan(&count)
	if err != nil || count != 0 {
		t.Errorf("API key must never reach settings: %v %d", err, count)
	}

	// Nil keystore degrades honestly.
	bare := &App{Store: store}
	v2, _ := bare.GetBackend()
	if v2.HasKey {
		t.Error("nil keystore must report no key")
	}
}

type fakeModelManager struct{ status runtime.ArtifactStatus }

func (f *fakeModelManager) Status(string) (runtime.ArtifactStatus, error) { return f.status, nil }
func (f *fakeModelManager) Verify(context.Context, string) (bool, error)  { return true, nil }
func (f *fakeModelManager) Download(_ context.Context, _ string, _ string, onProgress func(int64, int64), _ <-chan struct{}) (string, error) {
	if onProgress != nil {
		onProgress(1, 2) // mirror the real downloader's progress contract
	}
	return "/tmp/model", nil
}

func TestModelBindingsDegradeAndDelegate(t *testing.T) {
	bare := &App{}
	view, err := bare.ModelStatus("qwen3-4b-ud-q3kxl")
	if err != nil || view.State != "missing" {
		t.Errorf("unwired model status must be honest missing: %v %+v", err, view)
	}
	ok, err := bare.VerifyModel("qwen3-4b-ud-q3kxl")
	if err != nil || ok {
		t.Errorf("unwired verify must be honest false: %v %v", ok, err)
	}

	a := &App{Models: &fakeModelManager{status: runtime.ArtifactStatus{ProfileID: "p", State: runtime.StateVerified, ExpectedSize: 7}}, ModelDir: t.TempDir()}
	view, _ = a.ModelStatus("p")
	if view.State != "verified" || view.ExpectedSize != 7 {
		t.Errorf("delegation wrong: %+v", view)
	}
	var events []string
	a.SetEventEmitter(func(name string, payload any) { events = append(events, name) })
	if _, err := a.DownloadModel("p"); err != nil {
		t.Fatalf("download: %v", err)
	}
	if len(events) == 0 || events[0] != "model-progress" {
		t.Errorf("progress event expected: %v", events)
	}
}

func TestBookmarkExportImportRoundTripThroughBindings(t *testing.T) {
	dir := t.TempDir()
	store, err := sqlite.NewAppStateRepository(filepath.Join(dir, "app.sqlite"))
	if err != nil {
		t.Fatalf("open store: %v", err)
	}
	defer store.Close()

	a := &App{Favs: store}
	labelID, err := a.CreateLabel("English", nil)
	if err != nil || labelID == 0 {
		t.Fatalf("create label: %v", err)
	}
	childID, err := a.CreateLabel("Gaming", &labelID)
	if err != nil {
		t.Fatalf("create child: %v", err)
	}
	if err := a.AddFavourite("run", domain.EN, nil, strPtrLocal("a note"), &childID, nil); err != nil {
		t.Fatalf("add favourite: %v", err)
	}

	text, err := a.ExportBookmarks("text")
	if err != nil || !strings.Contains(text, "English::Gaming") {
		t.Fatalf("export text wrong: %q %v", text, err)
	}
	jsonOut, err := a.ExportBookmarks("json")
	if err != nil || !strings.Contains(jsonOut, `"label_path": "English/Gaming"`) {
		t.Errorf("export json wrong: %q", jsonOut[:80])
	}

	// Import into a fresh store round-trips the deck chain.
	store2, err := sqlite.NewAppStateRepository(filepath.Join(dir, "app2.sqlite"))
	if err != nil {
		t.Fatalf("open store2: %v", err)
	}
	defer store2.Close()
	b := &App{Favs: store2}
	result, err := b.ImportBookmarks(text)
	if err != nil || result.Imported != 1 {
		t.Fatalf("import: %v %+v", err, result)
	}
	items, _ := b.ListFavourites()
	if len(items) != 1 || items[0].Headword != "run" {
		t.Errorf("round trip lost the favourite: %+v", items)
	}
	if len(items[0].LabelPath) != 2 || items[0].LabelPath[1] != "Gaming" {
		t.Errorf("deck chain not rebuilt as label tree: %v", items[0].LabelPath)
	}

	// Zero data rows (directives only / empty) is the honest-error case; a line
	// with a first field IS a row per the notes format — same as Python.
	if _, err := b.ImportBookmarks("#separator:tab\n#html:true\n"); err == nil {
		t.Error("row-less import must raise, never guess")
	}
}

func TestBookmarkFileRoundTripThroughBindings(t *testing.T) {
	dir := t.TempDir()
	store, err := sqlite.NewAppStateRepository(filepath.Join(dir, "app.sqlite"))
	if err != nil {
		t.Fatalf("open store: %v", err)
	}
	defer store.Close()
	a := &App{Favs: store}
	if err := a.AddFavourite("run", domain.EN, nil, strPtrLocal("n"), nil, nil); err != nil {
		t.Fatalf("add favourite: %v", err)
	}

	outPath := filepath.Join(dir, "export.txt")
	if err := a.ExportToFile("text", outPath); err != nil {
		t.Fatalf("export to file: %v", err)
	}
	raw, _ := os.ReadFile(outPath) //nolint:gosec // test path
	if !strings.Contains(string(raw), "run") {
		t.Errorf("exported file missing the headword: %q", raw)
	}

	store2, err := sqlite.NewAppStateRepository(filepath.Join(dir, "app2.sqlite"))
	if err != nil {
		t.Fatalf("open store2: %v", err)
	}
	defer store2.Close()
	b := &App{Favs: store2}
	result, err := b.ImportFromFile(outPath)
	if err != nil || result.Imported != 1 {
		t.Fatalf("import from file: %v %+v", err, result)
	}

	if err := a.ExportToFile("text", ""); err == nil {
		t.Error("empty destination must raise")
	}
	if _, err := b.ImportFromFile(filepath.Join(dir, "absent.txt")); err == nil {
		t.Error("missing source must raise honestly")
	}
}

func TestAppExamplesReturnsGeneratedSentences(t *testing.T) {
	draft := domain.ModelExamplesDraft{Examples: []domain.ModelExampleDraft{
		{English: "He said hello at the door.", Chinese: "他在门口说了声你好。"},
	}}
	prov := &fakes.FakeLLMProvider{Responses: []any{draft}}
	ctx := &app.CacheContext{ModelFingerprint: "test", PromptVersion: "v4", SchemaVersion: 1, DatasetVersion: "dev"}
	a := &App{LookupCoord: app.NewLookupCoordinator(
		&fakes.FakeLexiconRepository{}, prov, prompts.Engine{}, nil, fakes.NewInMemoryCaches(), ctx, nil, nil, nil,
	)}
	got, err := a.Examples("hello")
	if err != nil {
		t.Fatalf("examples: %v", err)
	}
	if len(got) != 1 || got[0].English != "He said hello at the door." || !got[0].Generated {
		t.Fatalf("unexpected examples: %+v", got)
	}
	var unwired App
	if out, err := unwired.Examples("hello"); err != nil || len(out) != 0 {
		t.Fatalf("unwired app must return honest empty: %+v %v", out, err)
	}
}
