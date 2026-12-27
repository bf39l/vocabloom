# ADR-0004: App name is Vocabloom

**Date:** 2026-12-27
**Status:** Accepted (user decision)
**Supersedes:** the "Working title: AI Dictionary (name to be decided)" line in plans/PLAN-V1.md

## Decision

The application's product name is **Vocabloom**. Every user-visible surface uses it:
window title, README, release notices/install text, third-party User-Agent string,
package metadata description-facing strings, and the plan documents.

## Scope — what changes, what stays frozen

| Surface | Value after this ADR | Why |
|---|---|---|
| Window title, README, AGENTS.md, docs prose | Vocabloom | product identity |
| `scripts/package_release.py` notices/INSTALL text | Vocabloom | user-facing release artifacts |
| Wiktionary User-Agent (`Vocabloom/0.1-dev …`) | renamed with the app | identifies the tool to third parties; test + docs updated in lockstep |
| `pyproject.toml` distribution name | `vocabloom` | metadata only; nothing published yet |
| Python import package `ai_dictionary`, module paths, CI job names | **unchanged** | mechanical rename of every import/test path is high-churn, zero user value; can be revisited as a separate chore if ever wanted |
| `APP_NAME` / `APP_AUTHOR` in `application/settings.py` | **frozen at old values** | they key the platformdirs user-data location (`user_data_dir(APP_NAME, APP_AUTHOR)`); renaming them would silently orphan existing installs' settings, history and favourites. A display constant `APP_DISPLAY_NAME = "Vocabloom"` carries the product name instead. |

## Amendment (2026-12-27): user-facing launch entry point

A console script `vocabloom = ai_dictionary.__main__:main` was added to
pyproject so the documented launch command matches the product name
(`uv run vocabloom`). The import package and `-m ai_dictionary` remain valid as
a fallback; the full package rename stays deferred as recorded above.

## Consequences

- Existing user data keeps working untouched; no migration needed.
- Any future rename of storage keys must ship with a data-migration step — recorded here so it is not forgotten.
- Tests that assert the User-Agent or release text were updated in the same commit (no stale-name assertions left).

## Related

plans/PLAN-V1.md header, docs/retrieval-sources.md, scripts/package_release.py
