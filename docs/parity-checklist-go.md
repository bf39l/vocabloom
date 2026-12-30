# Go rewrite — behavioural parity checklist (M-G4 exit deliverable)

Every Python behaviour below maps to a named Go counterpart and its verification.
Status values: **done** (ported + tested), **pending** (known gap, listed with reason).
Last updated 2026-12-30 after the Python↔Go parity audit (commit series after 4fae396).

## Dictionary lookup (§7/§8/§11)

| Behaviour | Python source | Go counterpart | Verification | Status |
|---|---|---|---|---|
| Lexical hit → immediate result, no engine latency | `application/lookup.py` | `app.LookupCoordinator.Lookup` | `internal/app/lookup_test.go` (byte-parity vectors) | done |
| Lemma fallback for inflected EN forms | same | `LookupLemmaFor` chain | lookup tests + lexicon repo tests | done |
| zh-Hant → zh-Hans variant resolution | same + repository split queries | `adapters/lexicon` fallback chain | `repository_test.go` traditional-input test | done |
| Model enrichment for unknown terms, honest NOT_FOUND | same | coordinator model path | lookup parity vectors | done |
| Grounded web synthesis (consent-gated, WEB origin precedence) | same + retrieval policy | `app/retrieval.go` + origins; fetcher: `adapters/retrieval/wiktionary.go` | coordinator tests + 6 httptest fetcher tests | done |
| Provenance labels incl. cached suffix | `ui/main_window.provenance_label` | `uiapp.ProvenanceLabel` | `uiapp/binding_test.go` table | done |
| Copy button, process log panel, cancel | Qt views | frontend views + bindings | Playwright flows (dictionary.spec) | done |

## Translation / Compose (§11 amendments 2026-12-27*)

| Behaviour | Python source | Go counterpart | Verification | Status |
|---|---|---|---|---|
| Translation with §12 cache + history toggle | `application/translation.py` | `app.TranslationCoordinator` | parity vectors | done |
| Compose instruction-aware prompt v2, namespace rotation | `application/rewrite.py` | `app.ComposeCoordinator` | compose parity vectors | done |
| Thinking ON for rewrites only (per-request override) | same + provider merge | `GenerationRequest.EnableThinking` | sidecar/client tests | done |
| Streaming thinking section in chat view | amendment 2026-12-27d | `compose-reasoning` events | compose.spec.ts E2E | done |
| Conversation seeds ONCE from persistent rewrite history | amendment 2026-12-27 (history entry) | `uiapp.ListRewrites` + frontend seed with liveKeys race guard | compose.spec seeding flow | done |
| Per-assistant-bubble copy, seeded-user Refine | same | copy present; Refine loads original+tone into composer | compose.spec seeding flow covers Refine | done |

## History / Favourites / Labels (§12, ADR-0003)

| Behaviour | Python source | Go counterpart | Verification | Status |
|---|---|---|---|---|
| Capped activity log, toggle gating, LIKE escaping | `storage/app_state.py` | `adapters/sqlite/appstate.go` | appstate tests (11) | done |
| Favourites + label tree with computed paths, subtree delete | same | store + bindings | favourites binding test | done |
| History/favourites/settings views | Qt views | frontend views.spec.ts | 3 E2E flows | done |

## Settings / backends / models (ADR-0001)

| Behaviour | Python source | Go counterpart | Verification | Status |
|---|---|---|---|---|
| Theme + history toggle persistence | settings UI | bindings + views.spec | E2E | done |
| Backend selection + owner-only keystore (0600/0700, atomic) | `secrets/keystore.py` | `adapters/secrets` | keystore tests (perms, corrupt, traversal) | done |
| OpenAI-compatible + Anthropic clients behind LLMProvider | `providers/*` | `adapters/providers` | httptest suites both providers | done |
| Factory honest degradation (no fabricated provider/key leak) | `providers/factory.py` | same name | degradation matrix test | done |
| Model status/verify/download with verify-before-activate | `runtime/{manifest,downloader}.py` | `adapters/runtime` + modelmgmt | manifest/downloader/modelmgmt tests | done |
| Settings UI sections (backend, bundle model) | Qt settings tab | frontend views.spec | 2 E2E flows | done |

## Audio (ADR-0007) / Bookmarks (2026-12-28)

| Behaviour | Python source | Go counterpart | Verification | Status |
|---|---|---|---|---|
| Cache-first pronunciation, zero-network replay, consent gate | `application/audio.py` | `app.PronunciationCoordinator` | audio tests (4) | done |
| Pronounce control + data-URI playback | Qt view | frontend + bindings | dictionary.spec pronounce flow | done |
| Anki notes export/import round trip (deck → label chain) | `application/bookmarks.py` | `app.Export*/ParseAnkiNotes/EnsureLabelChain` | bookmarks tests + binding round-trip test | done |
| Native dialog-driven file IO in UI | Qt dialogs | SaveDialog/OpenDialog bindings | views.spec anki flow | done |

## Security model (plan §4) & runtime (§10)

| Behaviour | Python source | Go counterpart | Verification | Status |
|---|---|---|---|---|
| UDS-only sidecar, no TCP port | `runtime/server_manager.py` | `adapters/sidecar` | client tests over unix sockets | done |
| 0700 socket dir + 0600 socket chmod after bind | plan §4 hardening | `DefaultSocketPath` + Start chmod | sidecar lifecycle test (key file mode) | done |
| Per-launch key in 0600 file, never argv; orphan recovery | same | BuildArgs + cleanup tests | sidecar tests | done |
| Pinned manifest: revisions/sizes/sha256 verbatim | `runtime/manifest.py` | `adapters/runtime/manifest.go` | pin-coverage test vs CI os labels | done |

## Packaging / release (M-G5)

| Behaviour | Python source | Go counterpart | Verification | Status |
|---|---|---|---|---|
| Universal macOS DMG build + verify | PyInstaller spec path | `scripts/package_release_go.sh` | local: hdiutil verify VALID, codesign OK | done (local) |
| Linux AppImage / Windows exe in CI | release.yml matrix | `.github/workflows/release-go.yml` | — | **pending**: first CI run not yet executed |
| MSI installer | PyInstaller + WiX path | deliberately absent | — | **pending**: needs Windows-runner verification; not fabricated |
| Version string v0.2.0 everywhere | — | `app.Version`, wails.json, window title | grep-level check in script | done |
| App launch smoke on target machine | manual | DMG-mounted app launched, alive after 6 s, clean terminate | executed 2026-12-30 with user approval | done |
| Local sidecar backend in packaged composition root | `bootstrap.py` + ServerManager | `sidecar.ManagedProvider` lazy start + settings-driven selection | seam-injected tests (single-start, honest degradation) | done |
| Runtime fetch step reusing pinned per-platform sha256 | release.yml fetch step | — | — | **pending**: needs first CI release run to verify; release is user-gated (hold decision 2026-12-30) |

## Parity-audit additions (2026-12-30)

| Behaviour | Python source | Go counterpart | Verification | Status |
|---|---|---|---|---|
| History always saved (no storage toggle in Go; legacy history_enabled setting ignored) | `ui/main_window._history_checkbox` (legacy) | `AppStateRepository.RecordHistory` always writes | Store test `TestSettingsRoundTripAndHistoryAlwaysSaved` | done (user decision 2026-12-30 supersedes Python checkbox) |
| Translation script guard both directions + Adjusted log | `resolve_direction`, `_submit_translation` | `resolveDirection` + runSearch logging | E2E direction auto-swap test | done |
| Translation Stop cancels the translation (not lookup) + Cancelled state | `_on_cancel_translation` | Stop dispatch `CancelTranslate` + search-sequence guard | E2E translation Stop test | done |
| Translation caveat, Note-before-translation order, Copy payload | `format_translation_result`, `_on_copy_result` | `renderTranslateInto` + copy lines | E2E auto-swap/note/caveat/copy test | done |
| Lookup/translation failure logged + status; Bookmark disabled on NOT_FOUND/translation | `_on_failed`, `_on_result` | `lookupHeadwordSink`/failure logs | E2E failed lookup / not_found test | done |
| Full Copy payload (IPA/Pinyin/senses/examples/caveat/background examples) | `format_lookup_result` + `_on_copy_result` | renderLookup copyLines + examples update | E2E copy/example tests | done |
| History rows render stored title, 400-row window | `HistoryPanel.set_items`/`_refresh_app_state` | `ListHistory(400)` + title||query | E2E history tests | done |
| Favourites multi-select (Cmd/Ctrl toggle, Shift range) for Move/Remove | `_fav_item_tree` ExtendedSelection | `selectedItems` map + handlers | E2E multi-select remove test | done |
| Favourite detail from lexical pack (lemma fallback), never model/web | `workers._load_favourite_detail` | `App.FavouriteDetail` binding + `renderDetail` | Go binding test + E2E lexical detail test | done |
| Favourite snapshot field `result_json` + provenance label | `_render_snapshot` | `renderDetail` uses `item.result_json` | E2E stored detail test | done |
| Bookmark pane refresh after add/remove/import/tab entry; import logs + no-deck detail | `_refresh_app_state`/bookmark_feedback | `bookmarkRefreshSink`, E2E stubs/logs | E2E import refresh test | done |
| Anki `.apkg` export/import (legacy writer, modern zstd reader, deck chains, plain notes) | `infrastructure/anki/apkg.py` | `internal/adapters/anki` + `ExportToFile`/`ImportFromFile` | Go apkg tests (legacy+zstd) + binding round trip + E2E extension pick | done |
| Compose vertical splitter drag; Cancel with late-result discard; Clear clears input; Refine status | `QSplitter`, `_on_cancel_rewrite`, `_load_into_composer` | `.compose-split/handle` + composeSeq guard | E2E splitter/cancel/clear/refine tests | done |
| Live online-lookup consent toggle (no restart) + Python policy defaults (7d/24h/15s) | `_on_retrieval_toggled`, `RetrievalPolicy` defaults | `SetRetrievalEnabled` binding + coordinator setter + DefaultRetrievalPolicy | Go coordinator test + E2E settings consent test | done |
| Settings retrieval explanation + key/model note wording | `_submit_translation` settings labels | settings overlay text | E2E text assertion | done |
| Disable macOS suggestions on all text inputs | — (Go field request) | `el()` sets autocomplete/spellcheck/autocorrect/autocapitalize | E2E all-inputs test | done |
| Minimum window size 720×540; sidecar closed on shutdown; fullscreen green button | Qt min size / closeEvent | Wails MinWidth/MinHeight, OnShutdown closer, `Mac: &mac.Options{}` | local app verification | done |
| Label delete warning includes subtree + bookmark counts | `_on_delete_label` | two-step Delete status warning with counts | E2E delete-label test | done |

## Known deliberate divergences

- Go sidecar socket lives in a per-user 0700 dir and is chmod 0600 after bind
  (plan §4 hardening); the Python original binds into the system tempdir.
- Remote providers ignore `enable_thinking` (mechanisms differ per provider) — same
  as Python.
- Reasoning from remote backends degrades to nil rather than guessing envelope shapes
  — same as Python.

## UI parity audit vs the Qt implementation (2026-12-30, M-G7 series)

Element-by-element comparison against `src/vocabloom/ui/main_window.py` plus
screenshot audits of both stacks. Done: tab order/labels; window title + version stamp;
product icon; explicit light/dark palettes (ADR-0002); merged smart-routed Lookup input
(route_input ported verbatim); result frame with internal scrolling; action row
(Copy / ☆ Bookmark / Cancel) with snapshot cloning at favourite time; status line;
History panel inside the Lookup tab only, saved by default, copyable rows; global
process log in a window footer (user decision supersedes per-tab panels); favourites
two-pane horizontal splitter 1:2 with draggable handle, inline label editor (no modals),
Move to…/Remove, expandable detail rows; Compose conversation card + Tone row +
Generate/Cancel/Clear history; settings dialog surface with ⌘, native menu action,
appearance + retrieval consent + AI backend + bundle model sections.

Known remaining gaps (honest list):
0. History has no "Save lookup history" checkbox in Go — history is always saved (user decision 2026-12-30; legacy `history_enabled=0` is ignored).
1. Settings is an overlay dialog, not a native second window (webview constraint).
2. Settings uses the user-requested staged Save/Cancel/Esc + cross-close flow with a
   toast/status indicator instead of Python's immediate auto-save controls.
3. Lookup has the user-requested Clear button and shared Stop label; history rows
   show local date+time and reopen on single click (Python reopens on double-click,
   HH:MM only).
4. Lookup/Translate result cards are the user-confirmed sectioned Definitions/中文
   layout with an Examples section, rather than Python's plain formatter text.
5. The settings section is named "Local model" (user request) and shows a ✕ close
   button; Python calls it "Bundle model" with a dialog close button.
6. Packaging items still pending: CI release first-run, MSI verification and release
   tag/push gate (user decision), plus runtime fetch pinning step.
