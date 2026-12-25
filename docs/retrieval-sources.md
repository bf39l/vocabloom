# Retrieval sources and obligations (plan §8)

## Registered source: English Wiktionary (V1)

- **Access**: MediaWiki action API `https://en.wiktionary.org/w/api.php` with
  `action=query&prop=extracts&explaintext=1&format=json&formatversion=2&redirects=1`.
  Plain-text extracts — no HTML parsing, scripts excluded by construction.
- **Live validation**: response shapes verified against the production API on
  2026-12-25 (positive case "enshittification": 1,413-char normalised extract;
  missing page: `missing: true` marker). Unit tests use httpx MockTransport —
  CI never touches the network.
- **User agent**: stable identifier per Wikimedia UA policy —
  `AI-Dictionary/0.1-dev (offline-first local dictionary; bounded lookup tool)`
  — enforced at request level regardless of client configuration.
- **License / attribution**: Wiktionary content is CC BY-SA 4.0. Every result
  synthesised from retrieved evidence carries attribution in its caveat: entry
  title, canonical URL (built from the registry template — never from response
  markup), retrieval date and license ID. Cached excerpts are only data that
  may be redistributed under CC BY-SA with attribution; the lexical pack stays
  a separate artifact (see docs/data-licenses.md).
- **Privacy (§8)**: online retrieval is DISABLED by default; explicit opt-in via
  the Sources & privacy tab persists as `retrieval_enabled` in app.sqlite. Only
  the searched term leaves the machine — never history, prompts or local files.
- **Budgets (§8/§14)**: at most two external fetches per lookup (V1 uses one),
  one grounded synthesis; bounded retries (max 2 attempts with backoff); 10 s
  request timeout; 512 KB response cap; 15 s wall-clock retrieval budget
  enforced by the coordinator; ≥1 s minimum interval between requests.
- **Security**: fixed HTTPS host from the registry; redirects rejected; only
  the URL-encoded term appears in query strings; retrieved strings are treated
  as untrusted data — normalised, length-capped and delimited inside prompts,
  never interpreted as instructions.

## Deferred / later

- A second licensed source: only after reliability and permissions testing (§8).
- Explicit per-lookup consent ("one-time consent for a particular lookup") and
  the user-selected web-lookup trigger: M3 polish.
- Wiktionary terms-of-use review before any redistribution beyond
  cache-with-attribution (tracked in docs/data-licenses.md).
