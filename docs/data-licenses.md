# Data licenses and provenance

Status: **CC-CEDICT rights verified (2026-12-25); ECDICT pending user decision;
no lexical data bundled or distributed yet.** This file tracks the verification
required before any dataset ships (plan §7, §16). Nothing here is a claim of
cleared rights beyond what is cited below.

| Source | Intended use | License / concern | Status |
|---|---|---|---|
| CC-CEDICT | Chinese headwords (simplified/traditional), pinyin, English senses | **CC BY-SA 4.0 — VERIFIED**; share-alike extends to derived dictionary/search files | ✅ verified; ingestion obligations defined below |
| ECDICT | Candidate English headwords, Chinese translations, phonetics, inflection metadata | Repo LICENSE is MIT (no data carve-out); field-level upstream provenance of compiled content NOT documented | ✅ **approved for inclusion with attribution + caveat (user, 2026-12-25)**; obligations below |
| Wiktionary / Wiktextract | Broader English vocabulary via retrieval (M2) | Review applicable data terms, attribution and source revision; scraper code license does not cover extracted content | Retrieval live 2026-12-25 with attribution obligations documented in docs/retrieval-sources.md; redistribution beyond cache-with-attribution still pending terms review |

## CC-CEDICT — verification evidence (2026-12-25)

- **License:** CC BY-SA 4.0 International. Official project wiki
  (<https://cc-cedict.org/wiki/>): "CC-CEDICT is licensed under a Creative
  Commons Attribution-Share Alike 4.0 License."
- **Provenance:** continuation of CEDICT (Paul Andrew Denisowski, 1997),
  community-maintained, published by MDBG; canonical download page
  <https://www.mdbg.net/chinese/dictionary?page=cc-cedict>.
- **Share-alike scope:** a third-party redistribution NOTICE for CC-CEDICT
  states "Dictionary text and derived dictionary/search files: Attribution-
  ShareAlike 4.0 International" — consistent with the license terms: our SQLite
  import is a derivative data work.

### Packaging obligations (binding for M1 ingestion)

1. The lexical pack ships as a **separate artifact** under CC BY-SA 4.0, with
   the full license text and attribution notice inside the pack; app code stays
   MIT (data license does not contaminate code — aggregate/separate-work
   pattern, same treatment as bundled GGUF models).
2. Pin at import time: exact source URL, retrieval date, SHA-256 of the source
   file, and record `source_id="cc-cedict"` on every imported record (plan §7).
3. Document transformation rules; count records; reject malformed ones;
   generate attribution notices automatically in the build script.

## ECDICT — verification evidence (2026-12-25)

- **Repo license:** MIT, "Copyright (c) 2025 Linwei" (skywind3000), single
  LICENSE at repo root; **no separate data-license notice** → default
  interpretation covers `ecdict.csv` under MIT.
- **Issue #134 "可以商用吗"** (can it be used commercially?), closed:
  - Community answer: "MIT 谢谢" (2025-01-08).
  - A detailed community compliance checklist (2026-10-19) explicitly warns
    that data assets may carry licensing separate from code and must be checked
    individually — i.e. the thread itself does not settle field-level rights.
  - Maintainer reply (skywind3000, 2026-11-11): "爱用不用。" ("use it if you
    want") — dismissive, but states no restriction beyond the repo license.
- **Data shape:** `ecdict.csv` ≈ 760k entries (README); fields: word, phonetic,
  definition, translation, pos, collins, oxford, tag, bnc, frq, exchange,
  detail, audio. README notes `pos` is corpus-scan generated; sample rows show
  compilation markers (`[网络]` web-scrape tags, bracketed domain labels) →
  content compiled from mixed upstream sources **without field-level rights
  documentation**.

### Risk assessment

Repo-level MIT is clear and the maintainer has imposed no data restriction.
Residual uncertainty: whether every compiled content field is freely
redistributable (low-to-moderate; short glosses plus a compilation published
under MIT). Product impact of exclusion: CC-CEDICT is Chinese-headword-centric,
so without ECDICT the V1 requirement "ordinary words must not require inference
to retrieve their core meanings" (plan §1) cannot be met for the EN→ZH
direction — ordinary English adjectives/nouns would fall through to model or
retrieval paths.

**Decision (user, 2026-12-25): include with attribution + documented caveat.**
Obligations:

1. Import under the repo's MIT license; preserve the copyright notice in pack
   attribution (`THIRD_PARTY_NOTICES` at packaging time).
2. Pin the exact CSV revision (commit SHA) and SHA-256 at import time;
   stamp `source_id="ecdict"` on imported records.
3. Record the residual field-provenance uncertainty in the pack notices so
   downstream users can assess it; keep the lexical pack swappable per dataset.

## Wiktionary / Wiktextract

Unchanged: M2 online retrieval only until data terms, attribution and source
revision are reviewed. Do not assume scraper-code license covers extracted
content (plan §7).

## Pinned source artifacts (retrieved and checksummed 2026-12-25)

Downloaded under gitignored `data/`; the ingestion build must re-verify these
hashes before importing (plan §7 reproducible-build rule).

| Dataset | Source URL | Revision / date | Size | SHA-256 |
|---|---|---|---:|---|
| CC-CEDICT (txt.gz) | `https://www.mdbg.net/chinese/export/cedict/cedict_1_0_ts_utf-8_mdbg.txt.gz` | MDBG canonical export, retrieved 2026-12-29 (rolling export republished; prior pin 0c4bfe13…) | 3.8 MB / 125,680 entries | `5a0248e6068f347aa9c74c9ca12f83b1b89dc32b1e4c23eca57d3c5aec69acdb` |
| CC-CEDICT (decompressed txt) | — | 125,709 lines (125,680 entries); file header states "Creative Commons Attribution-ShareAlike 4.0 International License" + CEDICT © 1997–1998 Paul Andrew Denisowski | 9.4 MB | `5c3a87bda29f9bfe7e8a271739df578e4f130b029b2ba1da9560ec74087466b8` |
| ECDICT CSV | `https://raw.githubusercontent.com/skywind3000/ECDICT/39cfb9672c0906b63569e0453c2e6abfb9ab182a/ecdict.csv` | commit `39cfb967…` (master, 2026-11-02), retrieved 2026-12-25 | 63.0 MB / 770,612 lines | `d1ecbdf9ee2b920afb6f430ca6b6bb9f559588cf0dff86e04bd255f9390843cc` |

ECDICT CSV header fields: `word,phonetic,definition,translation,pos,collins,
oxford,tag,bnc,frq,exchange,detail,audio`.

## General rules (unchanged)

- Reproducible builds pinning source URLs, revisions/dates and checksums.
- Count records, reject malformed ones, document transformation rules, generate
  attribution notices.
- If redistribution rights are uncertain, exclude the data from the distributed
  pack pending verification.
- Never scrape commercial dictionaries or copy bulk definitions from websites.
- Demo fixtures in `src/vocabloom/testing/fakes.py` use
  `source_id="demo-fixture"` and carry no licensing claims; they must never be
  presented as dictionary content.
