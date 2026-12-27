# ADR-0003: Favourite label trees and per-tab searchable history

- **Status:** Accepted (2026-12-27, user decision)
- **Amends:** PLAN-V1 §11 (views); supersedes the combined "History & favourites"
  tab introduced with M1's Qt views
- **Does not change:** provenance labelling (§11/§12), cache design, worker
  bridge rules, rewrite history (already per-tab in the Compose conversation)

## Context

Field feedback after ADR-0002: the combined "History & favourites" tab conflates
two unrelated concerns — a disposable activity log and a curated collection.
Lookup history is only useful next to the Dictionary workflow; translation
history next to Translate. And flat favourites cannot express how users actually
organise vocabulary ("Games/Fire Emblem/…"): people collect words per domain,
per game, per study topic, with nesting.

User direction (2026-12-27): split history from favourites; dictionary history
lives in the Dictionary tab and translation history in the Translate tab, both
expandable and searchable; favourites gain user-created **nested labels** — a
favourited word or translation can sit under "Favourites" (unlabelled), `Games`,
`Games/Fire Emblem`, or any deeper path.

## Decision

1. **Per-tab history panels.** The Dictionary tab gains a collapsible lookup-
   history panel and the Translate tab a translation-history panel; each has a
   search box (substring filter over query/title), a clear button, and is
   collapsed by default so tabs stay compact. History rows remain reopenable
   into their tab's input. The combined tab is removed; the Favourites tab takes
   its slot (tab count stays five).

2. **History is expendable with a cap.** Each kind keeps at most 200 newest rows
   (pruned on insert); the clear button wipes one kind. History is an activity
   log, not a collection — collections live in favourites.

3. **Favourite label tree.** New `favourite_labels` table: `name`, nullable
   `parent_id`; names unique per parent (expression index over
   `COALESCE(parent_id, -1)`). Paths (`Games/Fire Emblem/…`) are computed from
   the parent chain at read time — never stored — so renames and re-parents
   cannot drift. `favourites.label_id` is nullable: NULL = the unlabelled root
   bucket ("Favourites"), matching "put under either favourite or Games/…".

4. **Assignment.** Favouriting from a result adds to the unlabelled root by
   default (zero friction). Moving is an armed two-pane gesture: select an item,
   press "Move to…", click the target label node — no modal dialogs anywhere in
   this feature (field-verified failure mode of blocking confirmations), and
   labels are created/renamed through inline editors under the tree.

5. **Deletion semantics.** Deleting a label re-parents its children and moves
   its items to the deleted label's parent (or root for top-level labels) —
   nothing is ever silently destroyed; done explicitly in one transaction
   rather than relying on FK cascade pragmas.

## Alternatives considered

- **Keep one tab with kind filters**: rejected by field feedback — it re-conflates
  the two concerns and buries each behind a filter.
- **Materialised path column** (`path TEXT`): rejected — rename/re-parent would
  require rewriting descendants; computed paths cannot drift.
- **Flat tag strings on favourites**: rejected — nesting is the requirement, and
  tags lose hierarchy ordering for tree browsing.

## Consequences

- Migration `005_favourite_labels.sql` in the app-state package (idempotent
  CREATE TABLE IF NOT EXISTS + ADD COLUMN pattern consistent with 002–004).
- `FavouriteItem` gains `label_id`; new read model `FavouriteLabel`.
- Worker bridge: label CRUD and favourite moves run on the worker loop under the
  app-state lock (bridge rule); favourites signal now carries labels + items.
- Existing single-favourite-per-(headword, language) uniqueness is unchanged;
  a word can exist in exactly one label at a time (moving replaces).

Related: PLAN-V1 §11 amendment 2026-12-27h, `.memory/decisions.md`, ADR-0002
(theme), m3-status checkpoint.
