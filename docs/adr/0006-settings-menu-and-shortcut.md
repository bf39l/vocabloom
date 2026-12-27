# ADR-0006: Settings lives in a menu + window, opened by the platform shortcut

**Date:** 2026-12-27
**Status:** Accepted (user decision)
**Amends:** plans/PLAN-V1.md §11 view table (tab count 5 → 4)

## Decision

The Settings tab leaves the tab bar. A menu-bar entry **"Settings…"** opens a
dedicated settings window, and the platform-standard shortcut triggers it:

| Platform | Shortcut | Basis |
|---|---|---|
| macOS | **⌘ ,** (Cmd+comma) | Apple HIG: ⌘, is *the* system-wide app-preferences shortcut; every native Mac app follows it |
| Windows / Linux | **Ctrl ,** (Ctrl+comma) | No OS-level standard exists; the de-facto cross-app convention is Ctrl+, — Firefox (Edit → Preferences), VS Code (Settings), and most Qt/Electron tools use it. JetBrains' Ctrl+Alt+S was considered and rejected: one shortcut per platform keeps the menu hint honest everywhere |

Qt's `QKeySequence.StandardKey.Preferences` was evaluated and **rejected**: its
per-platform mapping is not verifiable in this environment (resolves empty under
the offscreen Qt platform) and differs across Qt versions. The code therefore uses
explicit literals — `"Cmd+,"` on darwin, `"Ctrl+,"` elsewhere — so behaviour is
deterministic and testable.

## Menu placement

A single menu titled with the product name (Vocabloom) carries "Settings…". On
macOS Qt promotes `QMenuBar` to the global menu bar automatically, so the item
appears under the app menu area as native users expect; on Windows/Linux it is a
normal top-level menu. The shortcut is shown in the menu label hint by Qt itself.

## Consequences

- Tab order becomes Lookup | Compose | Favourites (| Settings removed); tests that
  counted five tabs or iterated tab indices were updated in lockstep.
- The settings panel widget tree is built once at startup inside a hidden dialog;
  worker signals keep feeding it, so opening the window never rebuilds state and
  existing attribute-based tests only need the window shown first where they assert
  visibility.
- The process-log invariant extends: every tab *and* the settings window carries a
  log panel.

## Related

plans/PLAN-V1.md §11 amendment 2026-12-27j; ADR-0004 (product name used as menu title)
