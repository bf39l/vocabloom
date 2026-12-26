# ADR-0001: AI backends are a user choice — opt-in local download or own remote provider

- **Status:** Accepted (2026-12-26, user decision)
- **Amends:** PLAN-V1 §10 (managed inference lifecycle), §11 (first-run flow),
  §13 M3 (model distribution form); supersedes the *shipping form* of the M3
  bundle decision (UD-Q3_K_XL stays the recommended profile, no longer a
  bundled artifact)
- **Does not change:** domain protocols (`LLMProvider`, `LexiconRepository`),
  worker bridge, retrieval policy (§8), cache/provenance design (§12), honesty
  gates and evaluation harnesses

## Context

V1 was originally designed around a locally bundled model: §4's release model
manifest, §10's "first-run downloader installs the recommended model (default
experience)", and M3 packaged the verified 2.1 GB UD-Q3_K_XL GGUF into the
release archive after an extensive evaluation campaign (M0–M3 evidence in
`docs/model-evaluation.md`).

Two user concerns motivated this change:

1. **No forced multi-GB download.** Nobody should pay for a model they did not
   choose — especially when the dictionary works fully offline without one and
   some users already have API access to standard providers.
2. **Users with existing provider access** (OpenAI, Anthropic, or their own
   endpoints) should be able to use them instead of running local inference.

Additionally: the project will not post to Apple's App Store, so code signing
and notarization are unnecessary overhead for its distribution channel.

## Decision

1. **Keep the managed llama.cpp sidecar exactly as built** — UNIX domain socket
   (no TCP port), pinned runtime + manifest pins, verify-before-activate
   downloader, `ServerManager` lifecycle with honest ERROR/retry semantics. It
   remains the in-app local backend; all M1–M3 infrastructure and its test
   seams stay valid.

2. **No bundled GGUF in release archives; no first-run or default model
   download.** Model acquisition is explicitly user-initiated: Settings →
   Bundle model offers a "Download / repair" button for profiles from the
   pinned manifest (the M3 UI becomes the primary path, not a fallback). The
   evaluated recommended profile (`qwen3-4b-ud-q3kxl`) remains the default
   *suggestion* in that UI — its evaluation evidence stands.

3. **Add user-supplied remote providers**: OpenAI, Anthropic, and other
   standard endpoints, implemented behind the existing `LLMProvider` protocol.
   An OpenAI-compatible base-URL override covers Ollama, LM Studio, vLLM and
   self-hosted llama.cpp servers — users who want local inference can run it
   themselves without the app bundling anything. API keys are user-provided,
   ~~stored in the OS keychain where available (documented fallback
   otherwise)~~ *Amended 2026-12-26 (user decision): stored in an owner-only
   0600 file under the platformdirs user-data directory — zero new
   dependencies, the same posture as the sidecar runtime credential; OS-keychain
   integration is an M4 revisit candidate behind the `KeyStore` seam* — never
   logged, and sent only to the configured provider.

4. **AI backend selection lives in settings**: dictionary-only (default) /
   local model (download required first) / remote provider. The verified
   dictionary remains fully offline and always available; every AI feature is
   opt-in — the §8 privacy posture extends to providers. Remote results keep
   the same `AI_GENERATED`-unverified provenance labelling, cache keys (§12)
   and honesty gates as local generation.

5. **Distribution without signing**: no Apple Developer ID, no notarization
   (no Mac App Store posting). The archive + uv-based install documented in
   INSTALL.txt is the supported path; §10's "sign distributed builds"
   requirement is waived for this project's channel and the unsigned-install
   caveat is documented instead.

## Consequences

- `scripts/package_release.py` stops copying the GGUF into the archive:
  ~2.3 GB → roughly the lexical pack + app (~250 MB). Packaging gates adjust —
  model verification becomes a download-time concern (the downloader already
  verifies size+SHA-256 before activation); `THIRD_PARTY_NOTICES.md` attributes
  downloadable model licenses instead of bundled artifacts;
  `RELEASE-MANIFEST.json` lists available profiles rather than shipped files.
- INSTALL.txt's ".app promised M4" wording is replaced by the unsigned
  archive-install reality (or a plain .app without notarization, if ever).
- New implementation work (follow-up milestone): remote provider clients +
  settings UI + key storage; archive unbundling (small); §11 first-run flow
  simplifies — no mandatory model step.
- Privacy/offline story improves: zero multi-GB downloads unless the user
  chooses one; a fresh install is dictionary-only and works offline out of the
  box.
- Evaluation evidence (M0–M3 benchmarks, translation gates, hybrid §14) remains
  valid and continues to inform which profiles the download UI recommends.

## Amendment 2026-12-26: acquisition-flow feedback clarity (field testing)

First manual testing under this ADR exposed a usability gap specific to
user-initiated acquisition: with no bundled model, the Settings flow is the
*only* way users learn whether AI will work — so every operation must end in an
explicit result. "Verify integrity" shows an unambiguous pass/fail message (not
merely an unchanged status line); "Download / repair" announces its start,
reports completion with verification state, and labels itself as a re-download
when the model is already verified. Field testers could not otherwise tell
whether a previous download had succeeded. Recorded here because ADR-0001 made
this UI the primary AI onboarding path; plan §11 carries the general
feedback-clarity requirements.

## Related

- `plans/PLAN-V1.md` §4, §8, §10, §11, §12, §13 (amended with dated notes)
- `.memory/decisions.md` — M3 bundle decision (amended), UDS sidecar decision
  (unchanged), official-models-only withdrawal (historical)
- `docs/model-evaluation.md`, `docs/hybrid-evaluation.md` — evidence base
