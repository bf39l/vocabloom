# Data licenses and provenance

Status: **no lexical data is bundled or distributed yet.** This file tracks the
verification required before any dataset ships (plan §7, §16). Nothing here is
a claim of cleared rights; each row must be verified at import time.

| Source | Intended use | License / concern | Status |
|---|---|---|---|
| CC-CEDICT | Chinese headwords, pinyin, English senses | CC BY-SA 4.0 — attribution + share-alike for adapted data | not yet verified/imported |
| ECDICT | Candidate English headwords, translations, phonetics | Repo shows MIT; dataset provenance and redistribution rights for imported fields must be verified separately (see upstream issue #134) | not yet verified/imported |
| Wiktionary / Wiktextract | Broader English vocabulary, definitions, usage | Review applicable data terms, attribution and source revision; scraper code license does not cover extracted content | M2 retrieval only until reviewed |

## Rules

- Reproducible builds pinning source URLs, revisions/dates and checksums.
- Count records, reject malformed ones, document transformation rules, generate
  attribution notices.
- If redistribution rights are uncertain, exclude the data from the distributed
  pack pending verification.
- Never scrape commercial dictionaries or copy bulk definitions from websites.
- Demo fixtures in `src/ai_dictionary/testing/fakes.py` use
  `source_id="demo-fixture"` and carry no licensing claims; they must never be
  presented as dictionary content.
