# ADR-0002: Modern flat GUI — Darcula dark, flat neutral light, Slack-style messages

- **Status:** Accepted (2026-12-27, user decision)
- **Amends:** PLAN-V1 §11 (view/appearance polish); supersedes the interim
  palette pair introduced with the Settings → Appearance theme switcher
- **Does not change:** worker bridge rules, provenance labelling (§11/§12),
  retrieval policy (§8), cache design, or any behaviour — presentation only

## Context

Field feedback across three sessions shaped the Compose view's look: framed
`QFrame` bubbles read as dated desktop chrome; the deliberation expander at the
bottom of an assistant bubble "read as an afterthought"; and messages carried no
time context at all. The interim theme (generic dark grey + system light) looked
native-platform-dependent and inconsistent between modes.

User direction (2026-12-27): make the GUI look modern and flat; dark theme =
**Darcula**; light theme = "anything suit[able]"; chat bubbles like **Slack
messages with human-readable timestamps**.

## Decision

1. **Flat chrome app-wide.** A single stylesheet (`_flat_stylesheet` in
   `ui/main_window.py`) applied at application level alongside the palette:
   hairline borders, 6 px radii, no gradients or 3D bevels; tabs are flat with a
   2 px accent underline on selection; group boxes lose their frames. Applied in
   `_apply_palette`, so System/Light/Dark switching (including live OS scheme
   changes) restyles everything including dialogs and popups.

2. **Dark = Darcula-derived palette.** IntelliJ's dark scheme as reference:
   slate panels `#3C3F41`, editor-black inputs `#2B2B2B`, button grey `#4C5052`,
   muted selection blue `#4B6EAF`, body text `#BBBBBB`.

3. **Light = flat neutral (GitHub-style).** Paper white window `#F6F8FA`, pure
   white inputs, cool-grey borders `#D0D7DE`, single accent `#0969DA`, body text
   `#1F2328`, muted meta `#656D76`. Chosen because it is the most widely
   recognised flat light scheme and keeps provenance labels legible at small
   sizes.

4. **Slack-style message rows.** Compose messages are chrome-less rows: bold
   sender + muted human-readable time on one meta line, body below, whitespace
   separation only (no per-message boxes). Timestamps: clock time for today
   (`16:59`), `Mon D, HH:MM` otherwise (`_format_timestamp`, injectable `now`
   for tests); seeded history rows show their recorded UTC time localised via
   `_humanize_utc`. Copy/Refine actions stay on the meta line (flat buttons).

5. **Deliberation panel placement.** The "Thinking process" expander is a
   standalone flat tinted panel (`objectName="thinkingPanel"`) inserted BETWEEN
   the user row and the assistant row — field feedback: bottom-of-assistant
   placement read as an afterthought. Collapsed by default; display-only.

## Alternatives considered

- **Keep native platform styling** (macOS Aqua etc.): rejected — inconsistent
  across platforms/versions, not flat, and the user explicitly asked for a
  chosen look.
- **Full custom widget set / QML rewrite**: overkill for V1; stylesheet +
  palette achieves the target with zero structural risk to tested behaviour.
- **Per-message card borders (current interim)**: rejected by field feedback —
  Slack's whitespace-separated rows scan faster and feel modern.

## Consequences

- Presentation-only change: no domain, worker, cache or provenance semantics
  move; all existing UI tests keep passing except bubble-count expectations
  updated for the standalone thinking panel (column order: hint, you, thinking,
  assistant, stretch).
- The stylesheet uses dynamic properties (`timeLabel`, `noteLabel`) and one
  objectName selector; new muted/meta labels must set those properties to pick
  up the theme colour.
- **Focus rings (user decision 2026-12-27):** the dark palette stays authentic
  Darcula slate — the perceived blue came from macOS-native focus rings, which
  are suppressed app-wide (`WA_MacShowFocusRect` off); keyboard focus is
  signalled by `:focus` accent borders in the stylesheet instead.
- **Explicit panel backgrounds (field feedback 2026-12-27):** lists,
  scroll areas and the compose card carry per-theme stylesheet rules
  (`QListWidget`, `QScrollArea`, `QWidget#composeHost`) so no panel can fall
  back to platform-native defaults that render light against a dark palette.
- **Known limitation — native window chrome:** on macOS the title bar and
  window frame follow the *system* appearance; Qt exposes no pure-Python API
  to override them (would need an Objective-C bridge / pyobjc, rejected under
  the zero-dependency policy). Users who want a fully dark window should set
  the OS appearance to Dark when using the app's Darcula theme.
- Verified by offscreen screenshots of both themes (2026-12-27) per the
  project's post-layout-change visual-check lesson.

Related: PLAN-V1 §11 amendment 2026-12-27g, `.memory/decisions.md` appearance
entries, ADR-0001 (unchanged by this).
