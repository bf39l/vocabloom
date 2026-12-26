---
name: M3 status and next actions
description: Milestone M3 state — settings/manifest foundation done, bundle model wired; what remains
type: checkpoint
---

# M3 — Self-contained distribution (as of 2026-12-25)

## Checklist

- [x] **Bundle decision**: UD-Q3_K_XL community quant confirmed by user
      (see [[decisions]]); official-only policy withdrawn. Translation + lookup
      gates measured across the size curve; honest floor ~2.1 GB documented in
      docs/model-evaluation.md. Raw compliance alone is NOT sufficient gate
      evidence — negative controls caught IQ2_M's hallucination.
- [x] **Pinned manifest as single source of truth**
      (`infrastructure/runtime/manifest.py`): ModelProfile registry (6 pins:
      3 official + 3 community with verdicts), BUNDLE_PROFILE_ID, streaming
      sha256 verify(), size-keyed `.verified` marker for one-time first-run
      integrity. scripts/download_models.py is now a thin CLI over it; the
      evaluate harnesses import the same pins (q3kxl renamed from eval- prefix).
- [x] **Settings/paths module** (`application/settings.py`): AppPaths via
      platformdirs; resolution order CLI > user-data > dev checkout for lexicon
      and model files. __main__ rewired — no hardcoded repo paths left.
- [x] **Real dataset provenance**: lexicon migration 002 pack_metadata +
      build_lexicon stamping (dataset_version = date + source-checksum
      prefixes; verified on real rebuild: `20261225-cc73abb1a8-ecd1ecbdf9`);
      tolerant reader `read_dataset_version()` (pre-M3 packs → None → honest
      "unstamped-dev" cache-key fallback). The __main__ TODO placeholder is gone.
- [x] **Shipping profile switch**: default_profile() resolves the bundle
      manifest entry (qwen3-4b-ud-q3kxl, enable_thinking=False from manifest).
- [x] First-run integrity verified against the real 2.1 GB artifact: verify()
      True in 0.8 s (Apple Silicon SHA acceleration — no startup concern),
      marker lifecycle unit-tested incl. stale-marker rejection.
- [x] Tests: +13 (manifest verify/marker/pin regression guards, resolution
      order, pack reader, profile switch); migration-count assertions updated
      for lexicon 002; suite **175 green**, pyright strict + ruff clean.

- [x] **Download/repair UI** (plan §11 "Model setup/settings" + §13): fifth
      Settings tab — bundle-model status label (missing/unverified/corrupt/
      verified, fast stat+marker only), Verify integrity / Download-repair /
      Cancel buttons, throttled progress bar. New infrastructure:
      `runtime/downloader.py` (streaming from pinned revision URL only,
      verify-BEFORE-activate, atomic rename, .part cleanup on cancel/error —
      §10 semantics; HF resolve→CDN redirect required here, unlike retrieval),
      `runtime/model_management.py` facade (status/verify/download; blocking
      file work via to_thread). Worker bridge: model_status_updated /
      download_progress / model_operation_failed signals + loop-confined
      download state; cancel follows the _schedule(fn) thread-safe pattern.
      bootstrap carries ModelManagement through ApplicationServices; demo mode
      shows honest unavailability with disabled controls. +11 tests (downloader
      MockTransport: success/progress/cancel/verify-fail/network/HTTP-503,
      status states, facade verify; UI: unavailable-mode + MISSING-status
      wiring); suite **186 green**. Live check: ModelManagement.verify() True
      in 0.9 s on the real artifact; boot smoke clean both modes.

- [x] **Release packaging script** (`scripts/package_release.py`): archive
      mirrors a checkout root so today's settings resolution works unchanged
      (data/, models/<id>/, tools/); CC BY-SA pack stays separable in data/
      with vendored license text + generated NOTICE.md (§7 obligations: pins,
      transformation rules, ECDICT caveat). §14 gates enforced at packaging:
      model verified vs manifest pin, runtime tarball vs documented sha256
      (d144adfb…), lexicon must carry dataset_version stamp. Outputs:
      THIRD_PARTY_NOTICES.md (Apache-2.0 model + llama.cpp MIT + LGPL PySide6
      note + Wiktionary-not-bundled clarification), RELEASE-MANIFEST.json
      (git commit/dirty, platform, per-artifact hashes/sizes, all pins),
      INSTALL.txt (honest current state: uv sync + run; .app promised M4).
      App source = `git ls-files` minus `.memory/`; runtime copied whole
      (dylibs+LICENSE, symlinks); NO .verified marker shipped (per-install
      state). --tar produces plain tar (GGUF incompressible). Legal texts
      vendored: resources/licenses/{CC-BY-SA-4.0,APACHE-2.0}.txt.
      Verified end-to-end on real artifacts: 2.3 GB staged + tar, manifest
      correct (896,251 entries, runtime version from binary --version).
      +5 unit tests (notice obligations, notices coverage, install honesty,
      manifest schema/hashes); suite **191 green**.

- [x] **Low-memory failure behavior** (plan §13): integration-style suite
      (`tests/unit/test_low_memory_degradation.py`, +5 tests) wiring REAL
      ServerManager + ManagedProvider + LookupCoordinator with fake process
      seams simulating the OOM signature (sidecar dies during startup). Proves:
      verified lexicon hits NEVER start the sidecar (zero engine latency/failure
      surface — stronger than assumed, caught by my own wrong assertion);
      unknown words degrade to honest NOT_FOUND with explanation, never
      fabricated senses; ERROR latches without restart thrash (1 spawn across
      repeated lookups); retry() propagates failure while unhealthy and is the
      only recovery; §14 zero-unprompted-requests gate proven end-to-end
      (recording fetcher sees zero calls with consent off). Suite **196 green**
      ×3 consecutive runs.

## M3 status: functionally complete — exit criteria partially met, honestly

Plan §13 checklist: download/repair UI + verification + atomic storage +
lifecycle ✓; tested recommended model included (UD-Q3_K_XL bundle decision) +
lexical pack with notices ✓; pure-offline + low-memory failure behavior ✓.
The remaining item — "installer needs no external Python/LLM runtime" — is
installer tooling: launch still requires uv/Python 3.15 documented in
INSTALL.txt. **ADR-0001 (2026-12-26) changed the distribution form:** no Apple
signing/notarization (user won't post to Mac App Store), and release archives
no longer bundle the GGUF — model acquisition is user-initiated via the
Settings download button or a user-supplied remote provider. Follow-ups:
unbundle package_release.py; remote-provider milestone.

## Next actions (M4 handoff)

1. ~~Release packaging script~~ — DONE 2026-12-25.
2. ~~Low-memory failure behavior~~ — DONE 2026-12-25 (above).
3. Note for M4 unification: __main__ AI wiring uses default_profile() dev
   layout while model management resolves via settings — same file in dev,
   release roots must be unified when the installer lands.
4. M4 curation candidates: staged archive currently ships all tracked files
   minus .memory/ (includes plans/, AGENTS.md, docs/) — decide what a user-
   facing bundle needs. Signing/notarization REMOVED from scope per ADR-0001.
5. ADR-0001 follow-ups: (a) ~~package_release.py unbundling~~ DONE 2026-12-26
   (~2.3 GB → ~274 MB verified; manifest bundled=false guard; notices/INSTALL
   reworded). (b) Remote provider milestone — DONE 2026-12-26: clients
   (`infrastructure/providers/{openai_compat,anthropic}.py` behind LLMProvider,
   MockTransport tests), owner-only 0600 FileKeyStore (user decision — ADR
   amended), factory with honest degradation, Settings-tab AI-backend UI
   (none/local/remote + provider config + key save/forget via worker bridge),
   composition-root resolution in __main__ (backend from app settings; cache
   fingerprint `remote:<type>:<model>`). Backend/provider changes apply on NEXT
   LAUNCH (live swap = polish backlog: sidecar lifecycle across switches).
   Suite 229 green ×3; boot smoke clean both modes.

## Environment notes

- Dev pack rebuilt 2026-12-25 with stamping: data/lexicon.sqlite carries
  pack_metadata (896,251 entries, ~7 s build).
- models/qwen3-4b-ud-q3kxl/ holds the confirmed bundle artifact + .verified
  marker sidecar (gitignored dir; marker is per-install state).

Related: [[decisions]], [[m2-status]], docs/model-evaluation.md
