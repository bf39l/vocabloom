"""Main window: Dictionary | Translate | History tabs (plan §11).

The presentation tier consumes the typed service bundle and talks to the worker
bridge exclusively — Qt widgets are never touched from background threads,
superseded requests are cancelled, and stale results are discarded by request
ID. Provenance is displayed explicitly (§11/§12): verified local lexical data,
AI-generated/unverified, or no result; cached replays are marked as such and a
fetched/AI result is never presented as verified dictionary data.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Literal, cast

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QKeySequence,
    QPalette,
    QTextCursor,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vocabloom import __version__
from vocabloom.application.rewrite import REWRITE_TONES
from vocabloom.application.settings import APP_DISPLAY_NAME
from vocabloom.bootstrap import ApplicationServices
from vocabloom.domain.enums import EvidenceKind, Language, LookupStatus
from vocabloom.domain.models import (
    AudioClip,
    Example,
    FavouriteItem,
    FavouriteLabel,
    FavouritesState,
    HistoryItem,
    LexicalEntry,
    LookupResult,
    RewriteHistoryItem,
    RewriteResult,
    TranslationResult,
)
from vocabloom.infrastructure.providers.factory import OPENAI_COMPAT
from vocabloom.infrastructure.runtime.manifest import ArtifactState, ArtifactStatus
from vocabloom.ui.history_panel import HistoryPanel
from vocabloom.ui.process_log import ProcessLogPanel, log_line
from vocabloom.ui.workers import (
    LookupRequest,
    LookupWorker,
    RemoteBackendState,
    RewriteRequest,
    TranslateRequest,
)


def app_version_stamp() -> str:
    """Product version for window titles (user report 2026-12-28).

    Packaged installs have no git, so the old stamp-only title read "dev" in
    every release. The package constant is the source of truth; dev checkouts
    append their git hash so field reports still identify the exact code.
    """
    stamp = build_stamp()
    return __version__ if stamp == "dev" else f"{__version__}+{stamp}"


def build_stamp() -> str:
    """Short git hash of the checkout this process runs from (field debugging).

    Packaged installs have no git; 'dev' is the honest fallback.
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parents[3],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return "dev"
    return result.stdout.strip() or "dev"


#: Direction options shared by the Dictionary and Translate views. The data
#: payload is a (source, target) Language tuple; Traditional Chinese output is
#: deferred until quality testing (plan §1).
def _build_palette(dark: bool) -> QPalette:
    """Explicit light/dark palettes (§11 theme requirement).

    macOS follows the OS appearance by default, so BOTH selections must force
    their own colors — otherwise choosing "Light" on a dark-OS machine would
    silently keep the system palette.
    """
    if dark:
        # Darcula-derived (ADR-0002): IntelliJ's dark scheme as reference —
        # slate panels, editor-black inputs, muted blue selection.
        colors = {
            QPalette.ColorRole.Window: QColor(60, 63, 65),  # #3C3F41
            QPalette.ColorRole.WindowText: QColor(187, 187, 187),
            QPalette.ColorRole.Base: QColor(43, 43, 43),  # #2B2B2B inputs
            QPalette.ColorRole.AlternateBase: QColor(50, 53, 55),
            QPalette.ColorRole.Text: QColor(187, 187, 187),
            QPalette.ColorRole.Button: QColor(76, 80, 82),  # #4C5052
            QPalette.ColorRole.ButtonText: QColor(187, 187, 187),
            QPalette.ColorRole.Highlight: QColor(75, 110, 175),  # #4B6EAF
            QPalette.ColorRole.HighlightedText: QColor(255, 255, 255),
            QPalette.ColorRole.PlaceholderText: QColor(125, 130, 135),
            QPalette.ColorRole.ToolTipBase: QColor(43, 43, 43),
            QPalette.ColorRole.ToolTipText: QColor(187, 187, 187),
        }
    else:
        # Flat neutral light (ADR-0002): GitHub-style paper white, cool greys,
        # single blue accent.
        colors = {
            QPalette.ColorRole.Window: QColor(246, 248, 250),  # #F6F8FA
            QPalette.ColorRole.WindowText: QColor(31, 35, 40),  # #1F2328
            QPalette.ColorRole.Base: QColor(255, 255, 255),
            QPalette.ColorRole.AlternateBase: QColor(246, 248, 250),
            QPalette.ColorRole.Text: QColor(31, 35, 40),
            QPalette.ColorRole.Button: QColor(241, 244, 247),
            QPalette.ColorRole.ButtonText: QColor(31, 35, 40),
            QPalette.ColorRole.Highlight: QColor(9, 105, 218),  # #0969DA
            QPalette.ColorRole.HighlightedText: QColor(255, 255, 255),
            QPalette.ColorRole.PlaceholderText: QColor(101, 109, 118),  # #656D76
            QPalette.ColorRole.ToolTipBase: QColor(255, 255, 255),
            QPalette.ColorRole.ToolTipText: QColor(31, 35, 40),
        }
    palette = QPalette()
    for role, color in colors.items():
        palette.setColor(role, color)
    return palette


def _flat_stylesheet(dark: bool) -> str:
    """Modern flat chrome (ADR-0002): no 3D borders or native gradients —
    hairline borders, soft radii, one accent. Applied app-wide alongside the
    palette so dialogs and popups follow."""
    if dark:
        button_bg, text_fg = "#4C5052", "#BBBBBB"
        border, hover, press = "#565A5D", "#565A5D", "#404446"
        muted, accent, base_bg = "#8B9196", "#4B6EAF", "#2B2B2B"
        divider = "#71767A"  # one step brighter than borders: field feedback
        # asked for an OBVIOUS divide between compose messages.
        card_bg = "#323537"  # AlternateBase: panel cards read as Darcula panels
    else:
        button_bg, text_fg = "#F6F8FA", "#1F2328"
        border, hover, press = "#D0D7DE", "#EBEFF3", "#DDE2E7"
        muted, accent, base_bg = "#656D76", "#0969DA", "#FFFFFF"
        divider = "#B9C0C8"
        card_bg = "#FFFFFF"
    return f"""
QPushButton {{
    background: {button_bg};
    color: {text_fg};
    border: 1px solid {border};
    border-radius: 6px;
    padding: 4px 10px;
}}
QPushButton:hover {{ background: {hover}; }}
QPushButton:pressed {{ background: {press}; }}
/* Keyboard focus is signalled by an accent border, not the macOS native
   blue focus ring (suppressed app-wide; user decision 2026-12-27). */
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
    border-color: {accent};
}}
QPushButton:focus {{ border-color: {accent}; }}
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox {{
    background: {base_bg};
    color: {text_fg};
    border: 1px solid {border};
    border-radius: 6px;
    selection-background-color: {accent};
    selection-color: #FFFFFF;
}}
QComboBox QAbstractItemView {{
    background: {base_bg};
    color: {text_fg};
    border: 1px solid {border};
    selection-background-color: {accent};
    selection-color: #FFFFFF;
}}
QTabBar::tab {{
    background: transparent;
    color: {muted};
    padding: 6px 12px;
    border: none;
}}
QTabBar::tab:selected {{
    color: {text_fg};
    border-bottom: 2px solid {accent};
}}
/* Flat group boxes still need a reserved title strip: without the native
   frame, content slides up under the muted title (field feedback
   2026-12-27: "AI backend" overlapped its first row). */
QGroupBox {{ border: none; margin-top: 8px; padding-top: 22px; }}
QGroupBox::title {{ subcontrol-position: top left; color: {muted}; padding-left: 0px; }}
QLabel[timeLabel="true"], QLabel[noteLabel="true"] {{ color: {muted}; }}
QFrame[objectName="messageDivider"] {{
    background: {divider};
    border: none;
    max-height: 1px;
}}
/* Panel backgrounds are EXPLICIT per theme (field feedback 2026-12-27): lists,
   scroll areas and the compose card must never fall back to platform-native
   defaults that can render light against a dark palette. */
QListWidget {{
    background: {base_bg};
    color: {text_fg};
    border: 1px solid {border};
    border-radius: 6px;
}}
QListWidget::item:selected {{ background: {accent}; color: #FFFFFF; }}
QScrollArea {{ border: none; background: transparent; }}
QWidget#composeHost {{
    background: {card_bg};
    border-radius: 6px;
}}
QFrame[objectName="thinkingPanel"] {{
    background: {"#33373A" if dark else "#F0F3F6"};
    border-radius: 6px;
}}
"""


_HAN_RANGES = ((0x4E00, 0x9FFF), (0x3400, 0x4DBF))


def resolve_direction(text: str, pair: tuple[Language, Language]) -> tuple[Language, Language]:
    """Script-aware direction guard (user report 2026-12-27).

    A Han-dominant input against an EN-source pair runs ZH→EN and vice versa,
    so a stale combo selection can never make the model echo its input back.
    Pure function; unit-tested without Qt.
    """
    source, target = pair
    han_dominant = any(start <= ord(ch) <= end for ch in text for start, end in _HAN_RANGES)
    detected = Language.ZH_HANS if han_dominant else Language.EN
    if detected != source and detected == target:
        return (target, source)
    return pair


def route_input(text: str) -> Literal["lookup", "translate"]:
    """Smart-hybrid routing for the merged Lookup tab (ADR-0005).

    Short non-CJK input is word-shaped → dictionary-first; sentence-like or
    Han-containing input goes to the translation path. Pure function so the
    heuristic is testable without Qt.
    """
    stripped = text.strip()
    if not stripped:
        return "lookup"
    for start, end in _HAN_RANGES:
        if any(start <= ord(ch) <= end for ch in stripped):
            return "translate"
    # Sentence punctuation, newlines or length all mean "not a headword".
    if any(ch in stripped for ch in ".,!?;:") or "\n" in stripped:
        return "translate"
    if len(stripped.split()) > 3:
        return "translate"
    return "lookup"


def _fit_combo_to_items(combo: QComboBox) -> None:
    """Size a combo so its dropdown popup renders every item fully.

    The popup inherits the combo's width; without this the longest label gets
    ellipsized (field feedback 2026-12-27: tone showed "Profe…ional", and the
    backend list carries even longer strings). Margin covers the arrow, cell
    padding and selection inset.
    """
    if combo.count() == 0:
        return
    metrics = combo.fontMetrics()
    widest = max(metrics.horizontalAdvance(combo.itemText(i)) for i in range(combo.count()))
    combo.setMinimumWidth(widest + 56)


def _format_timestamp(moment: datetime, *, now: datetime | None = None) -> str:
    """Human-readable message time (ADR-0002): clock time for today, month-day
    plus clock time otherwise — the Slack-style meta line."""
    reference = now if now is not None else datetime.now()
    if moment.date() == reference.date():
        return moment.strftime("%H:%M")
    if moment.year == reference.year:
        return f"{moment.strftime('%b')} {moment.day}, {moment.strftime('%H:%M')}"
    return f"{moment.strftime('%b')} {moment.day}, {moment.year} {moment.strftime('%H:%M')}"


def _humanize_utc(iso: str) -> str | None:
    """Local-time meta line for a stored UTC timestamp; None when unparseable."""
    try:
        moment = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None
    return _format_timestamp(moment)


_DIRECTIONS: tuple[tuple[str, tuple[Language, Language]], ...] = (
    ("EN → 中文", (Language.EN, Language.ZH_HANS)),
    ("中文 → EN", (Language.ZH_HANS, Language.EN)),
)


def provenance_label(result: LookupResult) -> str:
    """§11 status display derived from evidence — never self-reported by the model."""
    if result.status is LookupStatus.NOT_FOUND:
        return "No result"
    kinds = {origin.kind for origin in result.origins}
    if kinds == {EvidenceKind.LEXICON}:
        label = "Verified local dictionary data"
    elif EvidenceKind.WEB in kinds:
        # §8 grounded synthesis: web evidence + AI explanation — the WEB class
        # takes precedence so retrieved content is never labelled plain AI-only.
        label = "Web-sourced — AI explanation"
    elif EvidenceKind.AI_GENERATED in kinds:
        label = "AI-generated — unverified"
    else:
        label = f"Status: {result.status}"
    if result.cached:
        label += " (cached)"
    return label


def format_lookup_result(result: LookupResult) -> str:
    """Render a typed result as plain text; retrieved content stays escaped/plain."""
    lines: list[str] = [
        f"{result.headword}  [{result.status}]",
        f"Provenance: {provenance_label(result)}",
    ]

    if result.ipa:
        lines.append(f"IPA: {result.ipa}")
    if result.pinyin:
        lines.append(f"Pinyin: {result.pinyin}")

    for index, sense in enumerate(result.senses, start=1):
        parts: list[str] = []
        if sense.part_of_speech:
            parts.append(sense.part_of_speech)
        if sense.definition_en:
            parts.append(sense.definition_en)
        if sense.meaning_zh:
            parts.append("；".join(sense.meaning_zh))
        lines.append(f"{index}. " + " — ".join(parts))

    for example in result.examples:
        marker = " (AI)" if example.generated else ""
        lines.append(f"例{marker}: {example.english} → {example.chinese}")

    if result.caveat:
        lines.append(f"Note: {result.caveat}")
    return "\n".join(lines)


def format_translation_result(result: TranslationResult) -> str:
    """Render a translation result with its §12 provenance always visible."""
    label = (
        "AI-generated — unverified"
        if result.evidence_kind is EvidenceKind.AI_GENERATED
        else str(result.evidence_kind)
    )
    if result.cached:
        label += " (cached)"
    lines: list[str] = [f"[{result.status}]  Provenance: {label}"]

    # Disclosure first (user decision 2026-12-27): a typo correction must be
    # read BEFORE the translation it produced, not after.
    if result.note:
        lines.append(f"Note: {result.note}")
    if result.translation:
        lines.append(result.translation)
    if result.caveat:
        lines.append(f"Caveat: {result.caveat}")
    return "\n".join(lines)


class MainWindow(QMainWindow):
    """Tabbed window wired to the coordinators through the worker bridge."""

    def __init__(
        self,
        services: ApplicationServices,
        *,
        on_close: Callable[[], Awaitable[None]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        # Build stamp in the title: field reports of stale-process bugs are
        # undiagnosable without knowing which code a window is running.
        self.setWindowTitle(f"{APP_DISPLAY_NAME} - {app_version_stamp()}")
        # Field feedback 2026-12-26: the old 640×520 default hid Settings-tab
        # content; larger default + a real minimum keep everything reachable.
        # 720 default: the expandable process log (+~130 px) must not squeeze
        # the conversation at rest (field feedback, 2026-12-27).
        self.resize(880, 720)
        self.setMinimumSize(720, 540)

        self._services = services
        self._worker = LookupWorker(
            services.coordinator,
            translation=services.translation,
            rewrite=services.rewrite,
            app_state=services.app_state,
            audio=services.audio,
            lexicon=services.lexicon,
            retrieval_policy=services.retrieval_policy,
            model_management=services.model_management,
            keystore=services.keystore,
            on_close=on_close,
        )
        #: Which path produced the current result (favourites/examples gating).
        self._last_result_kind: str | None = None
        # One request-ID space shared by lookups and translations (plan §11).
        self._next_request_id = 0
        self._current_request_id = -1
        self._current_translation_request_id = -1
        self._current_rewrite_request_id = -1
        # Chat view seeds once from persistent history; live results append
        # (plan §11 amendment 2026-12-27b). Live keys prevent the seed/live race:
        # a rewrite recorded before the first emission must not be seeded twice.
        self._compose_seeded = False
        self._compose_message_count = 0
        self._clear_armed = False
        self._clear_timer: QTimer | None = None
        # ADR-0002: suppress macOS native focus rings (blue); keyboard focus is
        # signalled by the stylesheet's :focus accent borders instead.
        for widget in self.findChildren(QWidget):
            widget.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self._compose_live_keys: set[tuple[str, str]] = set()
        # Live streaming thinking section (amendment 2026-12-27d): one frame per
        # in-flight generation; removed when the result or cancellation lands.
        self._live_thinking_frame: QFrame | None = None
        self._live_thinking_view: QTextEdit | None = None
        self._last_result: LookupResult | None = None
        #: Cached original labels for transient copy confirmations.
        self._copy_button_originals: dict[QPushButton, str] = {}
        # ADR-0003 favourites state (atomic snapshot from the worker).
        self._favourite_state = FavouritesState()
        self._fav_items_shown: list[FavouriteItem] = []
        self._label_edit_mode = "create"
        self._label_edit_parent: int | None = None
        self._label_edit_target: int | None = None

        # -- Dictionary tab ----------------------------------------------------
        self._search_edit = QLineEdit(self)
        self._search_edit.setPlaceholderText("Look up a word…")
        self._direction_box = QComboBox(self)
        for label, pair in _DIRECTIONS:
            self._direction_box.addItem(label, pair)
        _fit_combo_to_items(self._direction_box)
        self._search_button = QPushButton("Search", self)

        top_row = QHBoxLayout()
        top_row.addWidget(self._search_edit)
        top_row.addWidget(self._direction_box)
        top_row.addWidget(self._search_button)

        self._result_view = QTextEdit(self)
        self._result_view.setReadOnly(True)

        self._copy_button = QPushButton("Copy", self)
        self._favourite_button = QPushButton("☆ Bookmark", self)
        # Label picker popups (field feedback 2026-12-27: a silent add-to-root
        # gave no way to choose where the favourite lands; "Move to…" uses the
        # same picker instead of the old armed two-pane gesture).
        self._favourite_menu = QMenu(self)
        self._move_menu = QMenu(self)
        self._favourite_button.setEnabled(False)
        self._cancel_translate_button = QPushButton("Cancel", self)
        # ADR-0007: pronunciation playback buttons (UK/US) live here; hidden
        # until clips arrive for the current headword.
        self._audio_row = QHBoxLayout()
        # Eager construction: the FFmpeg backend initialises at startup, so the
        # first click is not racing player creation (user report: silent first
        # play). Errors/state land in the Dictionary process log for diagnosis.
        self._audio_player = QMediaPlayer(self)
        # Cached output sink + the device id it was bound to (see _play_audio).
        self._audio_output: QAudioOutput | None = None
        self._audio_output_device_id: str = ""
        action_row = QHBoxLayout()
        action_row.addWidget(self._copy_button)
        action_row.addWidget(self._favourite_button)
        action_row.addWidget(self._cancel_translate_button)
        action_row.addLayout(self._audio_row)
        action_row.addStretch(1)

        self._status_label = QLabel("", self)
        # ADR-0003: lookup history lives in its own tab now — collapsible,
        # searchable panel here; the storage toggle travels with it.
        self._history_checkbox = QCheckBox("Save lookup history", self)
        # User decision 2026-12-27: lookup and translation history share ONE
        # panel; rows carry a kind tag and Clear wipes both streams.
        self._history_panel = HistoryPanel("History", self)
        self._dictionary_log = ProcessLogPanel(self)

        # ADR-0005: the merged Lookup tab keeps translation history as its own
        # collapsible panel; the separate Translate tab's input/output/status/
        # log widgets are gone — one input, one result area, one status line.

        dictionary_tab = QWidget(self)
        dict_layout = QVBoxLayout(dictionary_tab)
        dict_layout.addLayout(top_row)
        dict_layout.addWidget(self._result_view)
        dict_layout.addLayout(action_row)
        dict_layout.addWidget(self._status_label)
        dict_layout.addWidget(self._history_checkbox)
        dict_layout.addWidget(self._history_panel)
        dict_layout.addWidget(self._dictionary_log)

        # -- Compose tab (§11 amendment 2026-12-27b: chat-style rewrite view) -------
        self._compose_input = QTextEdit(self)
        self._compose_input.setPlaceholderText(
            'Paste or type the email/message — plus what you need, e.g. "write a reply"…'
        )
        # Plain-text only (amendment 2026-12-27b): pasting keeps characters and
        # URLs but never carries source styling into prompts or cache keys.
        self._compose_input.setAcceptRichText(False)
        # Height is user-resizable via the vertical splitter (field feedback
        # 2026-12-27); only a floor keeps it usable when dragged small.
        self._compose_input.setMinimumHeight(72)

        self._tone_box = QComboBox(self)
        _TONE_LABELS = {
            "neutral": "Neutral",
            "professional": "Professional",
            "friendly": "Friendly",
            "concise": "Concise",
        }
        for tone in REWRITE_TONES:
            self._tone_box.addItem(_TONE_LABELS.get(tone, tone.title()), tone)
        _fit_combo_to_items(self._tone_box)
        self._rewrite_button = QPushButton("Generate", self)
        self._cancel_rewrite_button = QPushButton("Cancel", self)
        self._clear_rewrites_button = QPushButton("Clear history", self)

        # Conversation view: bubbles seed once from persistent history, then
        # append live (amendment 2026-12-27b).
        self._compose_scroll = QScrollArea(self)
        self._compose_scroll.setWidgetResizable(True)
        self._compose_host = QWidget()
        self._compose_host.setObjectName("composeHost")
        self._compose_column = QVBoxLayout(self._compose_host)
        self._compose_column.setContentsMargins(4, 4, 4, 4)
        self._compose_hint = QLabel(
            'Paste an email or message — with a request if you have one (e.g. "write a\n'
            'reply about the payment") — pick a tone, and Generate. The model reads the\n'
            "whole input and responds accordingly. Past results load here from history.",
            self._compose_host,
        )
        self._compose_hint.setWordWrap(True)
        self._compose_column.addWidget(self._compose_hint)
        self._compose_column.addStretch(1)
        self._compose_scroll.setWidget(self._compose_host)

        composer_row = QHBoxLayout()
        composer_row.addWidget(QLabel("Tone:", self))
        composer_row.addWidget(self._tone_box)
        composer_row.addWidget(self._rewrite_button)
        composer_row.addWidget(self._cancel_rewrite_button)
        composer_row.addStretch(1)
        composer_row.addWidget(self._clear_rewrites_button)

        self._compose_status = QLabel("", self)
        self._compose_log = ProcessLogPanel(self)

        compose_tab = QWidget(self)
        cw_layout = QVBoxLayout(compose_tab)
        # Vertical splitter: drag the handle to give long emails room — the
        # composer input is height-resizable (field feedback 2026-12-27).
        # The input MUST stay inside this widget tree — an orphaned widget
        # floats over the window instead of docking (caught by screenshot audit).
        self._compose_split = QSplitter(Qt.Orientation.Vertical, compose_tab)
        self._compose_split.addWidget(self._compose_scroll)
        composer_box = QWidget(compose_tab)
        cb_layout = QVBoxLayout(composer_box)
        cb_layout.setContentsMargins(0, 4, 0, 0)
        cb_layout.addWidget(self._compose_input)
        cb_layout.addLayout(composer_row)
        self._compose_split.addWidget(composer_box)
        self._compose_split.setStretchFactor(0, 3)
        self._compose_split.setStretchFactor(1, 1)
        self._compose_split.setChildrenCollapsible(False)
        self._compose_split.setSizes([420, 150])
        cw_layout.addWidget(self._compose_split, stretch=1)
        cw_layout.addWidget(self._compose_status)
        cw_layout.addWidget(self._compose_log)

        # -- Favourites tab (ADR-0003): nested user labels + items ------------------
        self._fav_tree = QTreeWidget(self)
        self._fav_tree.setHeaderHidden(True)
        self._fav_tree.itemSelectionChanged.connect(self._on_fav_node_selected)

        label_buttons_row = QHBoxLayout()
        self._new_label_button = QPushButton("New label…", self)
        self._rename_label_button = QPushButton("Rename", self)
        self._delete_label_button = QPushButton("Delete", self)
        # Bookmark interchange (user request 2026-12-28): Anki-compatible text,
        # JSON and CSV out; Anki notes-in-plain-text back in.
        self._export_bookmarks_button = QPushButton("Export", self)
        self._export_bookmarks_button.setToolTip(
            "Save bookmarks as Anki-compatible plain text (tab-separated headword, "
            "note and deck path with :: separators — re-importable via Import), or "
            "JSON / CSV. The file extension picks the format."
        )
        self._import_bookmarks_button = QPushButton("Import", self)
        self._import_bookmarks_button.setToolTip(
            "Import Anki 'Notes in Plain Text' files (#separator/#html directives, "
            "tab-separated headword / note / deck columns). The deck column carries "
            "label paths (:: separated); files without deck info land at the top level."
        )
        for button in (
            self._new_label_button,
            self._rename_label_button,
            self._delete_label_button,
        ):
            label_buttons_row.addWidget(button)
        # Second row keeps the left pane's minimum width small enough for the
        # splitter handle to drag freely (user report 2026-12-28).
        interchange_row = QHBoxLayout()
        for button in (
            self._export_bookmarks_button,
            self._import_bookmarks_button,
        ):
            interchange_row.addWidget(button)

        # Inline label editor — no modal dialogs anywhere (field-verified failure
        # mode of blocking confirmations).
        # The whole editor row (field + buttons) toggles together — an always-
        # visible OK/Cancel pair read as dead controls in the screenshot audit.
        self._label_editor_box = QWidget(self)
        self._label_editor_box.setVisible(False)
        self._label_editor = QLineEdit(self._label_editor_box)
        self._label_ok_button = QPushButton("OK", self._label_editor_box)
        self._label_cancel_button = QPushButton("Cancel", self._label_editor_box)
        editor_row = QHBoxLayout()
        editor_row.setContentsMargins(0, 0, 0, 0)
        editor_row.addWidget(self._label_editor, stretch=1)
        editor_row.addWidget(self._label_ok_button)
        editor_row.addWidget(self._label_cancel_button)
        self._label_editor_box.setLayout(editor_row)

        # Expandable rows: each favourite can reveal its lexical detail inline
        # (field feedback 2026-12-27 — a bare word list was not enough).
        self._fav_item_tree = QTreeWidget(self)
        self._fav_item_tree.setHeaderHidden(True)
        # Single column: expanded detail owns the full panel width (user
        # request 2026-12-27 — the per-row Translate button was removed in
        # favour of cloning the result at favourite time).
        # Multi-select so several favourites can move/remove together.
        self._fav_item_tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._fav_item_tree.itemExpanded.connect(self._on_fav_item_expanded)
        self._fav_item_tree.itemDoubleClicked.connect(self._on_fav_double_clicked)
        move_remove_row = QHBoxLayout()
        self._fav_move_button = QPushButton("Move to…", self)
        self._remove_favourite_button = QPushButton("Remove", self)
        move_remove_row.addWidget(self._fav_move_button)
        move_remove_row.addWidget(self._remove_favourite_button)
        move_remove_row.addStretch(1)

        self._fav_status = QLabel("", self)
        self._fav_log = ProcessLogPanel(self)

        favourites_tab = QWidget(self)
        fav_layout = QVBoxLayout(favourites_tab)
        fav_split = QSplitter(Qt.Orientation.Horizontal, favourites_tab)
        left_pane = QWidget(fav_split)
        left_pane.setMinimumWidth(0)  # let the handle drag freely (user report)
        left_box = QVBoxLayout(left_pane)
        left_box.setContentsMargins(0, 0, 4, 0)
        left_box.addWidget(self._fav_tree, stretch=1)
        left_box.addLayout(label_buttons_row)
        left_box.addLayout(interchange_row)
        left_box.addWidget(self._label_editor_box)
        right_pane = QWidget(fav_split)
        right_pane.setMinimumWidth(0)
        right_box = QVBoxLayout(right_pane)
        right_box.setContentsMargins(4, 0, 0, 0)
        right_box.addWidget(self._fav_item_tree, stretch=1)
        right_box.addLayout(move_remove_row)
        fav_split.addWidget(left_pane)
        fav_split.addWidget(right_pane)
        # 1/3 labels : 2/3 items, preserved across resizes (user request).
        fav_split.setStretchFactor(0, 1)
        fav_split.setStretchFactor(1, 2)
        # setSizes takes PIXELS (relative values mis-distribute): seed with the
        # default window width so the label pane starts at ~1/3.
        fav_split.setSizes([290, 580])
        # No tooltip here: QSplitter.setToolTip covers the WHOLE widget, so it
        # fired on every hover over both panes (user report 2026-12-28). Qt has
        # no per-handle tooltip; the 6 px handle is affordance enough.
        fav_split.setHandleWidth(6)
        fav_layout.addWidget(fav_split, stretch=1)
        fav_layout.addWidget(self._fav_status)
        fav_layout.addWidget(self._fav_log)

        # -- Sources & privacy section (§8/§11; merged into Settings per
        # amendment 2026-12-27b — retrieval stays opt-in) --------------------------
        self._retrieval_checkbox = QCheckBox("Allow online dictionary lookups", self)
        retrieval_explanation = QLabel(
            "When enabled, a term missing from the local dictionary is sent to "
            "en.wiktionary.org (MediaWiki API) to retrieve its definition. Only "
            "the searched word leaves the machine — never history or prompts. "
            "Definitions © Wiktionary contributors, CC BY-SA 4.0.",
            self,
        )
        retrieval_explanation.setWordWrap(True)

        privacy_group = QGroupBox("Sources && privacy")  # escaped: literal '&'
        pg_layout = QVBoxLayout(privacy_group)
        pg_layout.addWidget(self._retrieval_checkbox)
        pg_layout.addWidget(retrieval_explanation)

        self._settings_log = ProcessLogPanel(self)

        # -- Settings tab (plan §11 "Model setup/settings") -------------------------
        # Scrollable content: the Settings tab grew (appearance + AI backend +
        # bundle model) and must stay fully reachable at any window size.
        settings_inner = QWidget()
        set_layout = QVBoxLayout(settings_inner)

        # Appearance (§11 dark/light theme): explicit palettes; "system" follows
        # the OS color scheme and updates live via styleHints().colorSchemeChanged.
        self._theme_mode = "system"
        appearance_row = QHBoxLayout()
        appearance_row.addWidget(QLabel("Appearance:", self))
        self._theme_combo = QComboBox(self)
        self._theme_combo.addItem("System", "system")
        self._theme_combo.addItem("Light", "light")
        self._theme_combo.addItem("Dark", "dark")
        _fit_combo_to_items(self._theme_combo)
        appearance_row.addWidget(self._theme_combo)
        appearance_row.addStretch(1)

        # AI backend selection (ADR-0001): dictionary-only, local model, or the
        # user's own remote provider. Backend/provider changes persist now and
        # apply on next launch; API keys store immediately in the owner-only file.
        self._backend_settings_available = False
        self._remote_state: RemoteBackendState | None = None

        backend_group = QGroupBox("AI backend")
        bg_layout = QVBoxLayout(backend_group)
        bg_layout.addWidget(QLabel("AI features use:", self))
        self._backend_combo = QComboBox(self)
        self._backend_combo.addItem("Dictionary only", "none")
        self._backend_combo.addItem("Local model (download required)", "local")
        self._backend_combo.addItem("Remote provider (own API key)", "remote")
        _fit_combo_to_items(self._backend_combo)
        bg_layout.addWidget(self._backend_combo)

        provider_row = QHBoxLayout()
        provider_row.addWidget(QLabel("Provider:", self))
        self._provider_type_combo = QComboBox(self)
        self._provider_type_combo.addItem("OpenAI-compatible", OPENAI_COMPAT)
        self._provider_type_combo.addItem("Anthropic", "anthropic")
        _fit_combo_to_items(self._provider_type_combo)
        provider_row.addWidget(self._provider_type_combo, stretch=1)
        bg_layout.addLayout(provider_row)

        self._base_url_edit = QLineEdit(self)
        self._base_url_edit.setPlaceholderText("Base URL (default: the provider endpoint)")
        bg_layout.addWidget(self._base_url_edit)
        self._model_edit = QLineEdit(self)
        self._model_edit.setPlaceholderText("Model name, e.g. gpt-4o-mini")
        bg_layout.addWidget(self._model_edit)

        key_row = QHBoxLayout()
        self._api_key_edit = QLineEdit(self)
        self._api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._api_key_edit.setPlaceholderText("API key")
        self._save_key_button = QPushButton("Save key")
        self._forget_key_button = QPushButton("Forget key")
        key_row.addWidget(self._api_key_edit, stretch=1)
        key_row.addWidget(self._save_key_button)
        key_row.addWidget(self._forget_key_button)
        bg_layout.addLayout(key_row)

        self._key_status_label = QLabel("")
        self._key_status_label.setWordWrap(True)
        bg_layout.addWidget(self._key_status_label)

        self._save_remote_button = QPushButton("Save provider settings")
        bg_layout.addWidget(self._save_remote_button)

        backend_note = QLabel(
            "Backend and provider changes apply on the next launch. The API key is "
            "stored in an owner-only file under your user-data directory, never "
            "logged, and sent only to the configured provider (ADR-0001)."
        )
        backend_note.setWordWrap(True)
        bg_layout.addWidget(backend_note)

        # Controls start disabled until persisted state arrives (no dead-widget flash).
        self._update_backend_widgets()

        model_group = QGroupBox("Bundle model")
        mg_layout = QVBoxLayout(model_group)
        self._model_status_label = QLabel("")
        self._model_status_label.setWordWrap(True)
        self._model_progress = QProgressBar()
        self._model_progress.setVisible(False)
        self._model_verify_button = QPushButton("Verify integrity")
        self._model_download_button = QPushButton("Download / repair")
        self._model_cancel_button = QPushButton("Cancel download")
        self._model_cancel_button.setVisible(False)
        mg_layout.addWidget(self._model_status_label)
        mg_layout.addWidget(self._model_progress)
        model_buttons = QHBoxLayout()
        model_buttons.addWidget(self._model_verify_button)
        model_buttons.addWidget(self._model_download_button)
        model_buttons.addWidget(self._model_cancel_button)
        model_buttons.addStretch(1)
        mg_layout.addLayout(model_buttons)

        model_note = QLabel(
            "The dictionary works fully offline without a model. AI enrichment and "
            "translation use the pinned bundle model above; downloads are verified "
            "against its published checksum before activation (plan §10)."
        )
        model_note.setWordWrap(True)

        set_layout.addLayout(appearance_row)
        set_layout.addWidget(backend_group)
        set_layout.addWidget(model_group)
        set_layout.addWidget(model_note)
        set_layout.addWidget(privacy_group)
        set_layout.addWidget(self._settings_log)
        set_layout.addStretch(1)

        if services.model_management is None:
            # Demo / dictionary-only mode: honest unavailability, no dead controls.
            self._model_status_label.setText(
                "Model management unavailable in this mode (demo or dictionary-only)."
            )
            self._model_verify_button.setEnabled(False)
            self._model_download_button.setEnabled(False)

        # -- Tabs + wiring -----------------------------------------------------------
        self._tabs = QTabWidget(self)
        # Tab labels must never elide (field feedback 2026-12-27: the history
        # tab's full text was unreadable at startup width). At cramped widths
        # the bar scrolls with arrows instead of truncating; the escaped
        # ampersand renders literally without a mnemonic underline.
        self._tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self._tabs.setUsesScrollButtons(True)
        # ADR-0005: Dictionary and Translate merged into one smart-routed tab.
        self._tabs.addTab(dictionary_tab, "Lookup")
        # User decision 2026-12-27: order Lookup | Bookmark | Compose; the
        # favourites collection is user-facing named "Bookmark" everywhere.
        self._tabs.addTab(favourites_tab, "Bookmark")
        self._tabs.addTab(compose_tab, "Compose")
        # ADR-0006: Settings leaves the tab bar for a dedicated window opened
        # from the product menu (⌘, on macOS / Ctrl+, elsewhere). Built once at
        # startup so worker signals keep feeding it without rebuilds.
        settings_scroll = QScrollArea(self)
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setWidget(settings_inner)
        self._settings_window = QDialog(self)
        self._settings_window.setWindowTitle(f"{APP_DISPLAY_NAME} — Settings")
        self._settings_window.resize(760, 680)
        dialog_layout = QVBoxLayout(self._settings_window)
        dialog_layout.setContentsMargins(0, 0, 0, 0)
        dialog_layout.addWidget(settings_scroll)

        menubar = self.menuBar()
        app_menu = menubar.addMenu(APP_DISPLAY_NAME)
        self._settings_action = QAction("Settings…", self)
        # Explicit per-platform literals: Qt's StandardKey.Preferences is not
        # deterministic across platforms/versions (ADR-0006).
        if sys.platform == "darwin":
            self._settings_action.setShortcut(QKeySequence("Cmd+,"))
        else:
            self._settings_action.setShortcut(QKeySequence("Ctrl+,"))
        self._settings_action.triggered.connect(self._open_settings_window)
        app_menu.addAction(self._settings_action)

        self.setCentralWidget(self._tabs)

        self._search_edit.returnPressed.connect(self._on_search)
        self._search_button.clicked.connect(self._on_search)
        self._copy_button.clicked.connect(self._on_copy_result)
        self._favourite_button.clicked.connect(self._open_favourite_menu)

        self._cancel_translate_button.clicked.connect(self._on_cancel_translation)
        self._worker.examples_ready.connect(self._on_examples)
        self._worker.pronunciation_ready.connect(self._on_pronunciations)
        self._worker.audio_feedback.connect(self._dictionary_log.append)
        self._audio_player.errorOccurred.connect(self._on_audio_error)
        self._audio_player.playbackStateChanged.connect(self._on_audio_state)

        self._history_checkbox.toggled.connect(self._on_history_toggled)
        self._retrieval_checkbox.toggled.connect(self._on_retrieval_toggled)
        self._history_panel.item_activated.connect(self._on_history_activate)
        self._history_panel.item_delete_requested.connect(self._on_delete_history_row)
        self._history_panel.clear_requested.connect(self._on_clear_all_history)

        self._new_label_button.clicked.connect(self._on_new_label)
        self._export_bookmarks_button.clicked.connect(self._on_export_bookmarks)
        self._import_bookmarks_button.clicked.connect(self._on_import_bookmarks)
        self._worker.bookmark_feedback.connect(self._fav_log.append)
        self._rename_label_button.clicked.connect(self._on_rename_label)
        self._delete_label_button.clicked.connect(self._on_delete_label)
        self._label_ok_button.clicked.connect(self._on_label_editor_ok)
        self._label_cancel_button.clicked.connect(self._hide_label_editor)
        self._fav_move_button.clicked.connect(self._on_move_to_clicked)
        self._remove_favourite_button.clicked.connect(self._on_remove_favourite)

        self._worker.result_ready.connect(self._on_result)
        self._worker.failed.connect(self._on_failed)
        self._worker.translation_ready.connect(self._on_translation_result)

        self._rewrite_button.clicked.connect(self._on_rewrite)
        self._cancel_rewrite_button.clicked.connect(self._on_cancel_rewrite)
        self._worker.rewrite_ready.connect(self._on_rewrite_result)

        self._worker.rewrite_history_updated.connect(self._on_rewrite_history)
        self._worker.reasoning_delta.connect(self._on_reasoning_delta)
        self._clear_rewrites_button.clicked.connect(self._on_clear_rewrites)
        self._worker.history_updated.connect(self._on_histories_updated)
        self._worker.favourites_updated.connect(self._on_favourites_updated)
        self._worker.favourites_error.connect(self._on_favourites_error)
        self._worker.favourite_details_ready.connect(self._on_fav_details)
        self._worker.settings_updated.connect(self._apply_history_setting)
        self._worker.retrieval_updated.connect(self._apply_retrieval_setting)
        self._worker.model_status_updated.connect(self._apply_model_status)

        self._backend_combo.currentIndexChanged.connect(self._on_backend_changed)
        self._provider_type_combo.currentIndexChanged.connect(self._on_provider_type_changed)
        self._save_remote_button.clicked.connect(self._on_save_remote_config)
        self._save_key_button.clicked.connect(self._on_save_api_key)
        self._forget_key_button.clicked.connect(self._on_forget_api_key)
        self._worker.remote_settings_updated.connect(self._apply_remote_settings)

        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        self._worker.theme_updated.connect(self._apply_theme_setting)
        QApplication.styleHints().colorSchemeChanged.connect(self._on_color_scheme_changed)

        self._worker.model_operation_result.connect(self._apply_model_operation_result)
        self._worker.download_progress.connect(self._apply_download_progress)
        self._worker.model_operation_failed.connect(self._on_model_operation_failed)
        self._model_verify_button.clicked.connect(self._on_verify_model)
        self._model_download_button.clicked.connect(self._on_download_model)
        self._model_cancel_button.clicked.connect(self._worker.cancel_download)

        # Initial state load (history/favourites/toggle) on the worker loop.
        self._worker.refresh_app_state()
        # Bundle-model integrity state on startup (fast stat+marker check, §13).
        self._worker.refresh_model_status()

    # -- Dictionary slots -----------------------------------------------------------

    def _on_search(self) -> None:
        query = self._search_edit.text().strip()
        if not query:
            return
        # ADR-0005 smart hybrid: word-shaped input → dictionary-first; anything
        # sentence-like or Han-containing → the translation path.
        if route_input(query) == "translate":
            self._submit_translation(query)
            return
        self._next_request_id += 1
        self._current_request_id = self._next_request_id
        source_language, target_language = cast(
            "tuple[Language, Language]", self._direction_box.currentData()
        )
        self._status_label.setText("Looking up…")
        self._worker.submit(
            LookupRequest(
                request_id=self._current_request_id,
                query=query,
                source_language=source_language,
                target_language=target_language,
            )
        )
        self._dictionary_log.append(log_line("Submitted", f"lookup '{query}'"))

    def _on_result(self, request_id: int, payload: object) -> None:
        if request_id != self._current_request_id:
            return  # stale result from a superseded request (plan §11)
        result = cast(LookupResult, payload)
        self._last_result = result
        self._last_result_kind = "lookup"
        self._result_view.setPlainText(format_lookup_result(result))
        self._status_label.setText(provenance_label(result))
        if result.status is LookupStatus.FOUND:
            self._dictionary_log.append(
                log_line("Found", f"'{result.headword}'", provenance_label(result))
            )
        else:
            self._dictionary_log.append(
                log_line("No-result", f"lookup '{result.query}'", provenance_label(result))
            )
        self._favourite_button.setEnabled(result.status is not LookupStatus.NOT_FOUND)
        # Verified dictionary hits may gain background usage examples
        # (ADR-0005); the coordinator degrades honestly without a backend.
        if result.status is LookupStatus.FOUND and any(
            origin.kind == EvidenceKind.LEXICON for origin in result.origins
        ):
            self._worker.request_examples(result.headword)
            # ADR-0007: speaker button first; the network fetch (and its
            # one-time consent prompt) happens on click, never automatically.
            self._render_pronounce_button(result.headword, result.source_language.value)
        # History/favourites panels refresh themselves after every completed
        # operation — a startup-only refresh left them stale (user report).
        self._worker.refresh_app_state()
        self._refresh_favourite_feedback()

    def _on_failed(self, request_id: int, message: str) -> None:
        # One shared ID space routes failures to the right view unambiguously.
        if request_id == self._current_request_id:
            self._status_label.setText(f"Lookup failed: {message}")
            self._dictionary_log.append(log_line("Failed", "lookup", message))
        elif request_id == self._current_translation_request_id:
            self._status_label.setText(f"Translation failed: {message}")
            self._dictionary_log.append(log_line("Failed", "translation", message))

    def _flash_copied(self, button: QPushButton) -> None:
        """Transient on-button confirmation (§11 amendment 2026-12-26).

        The original label is cached per button so repeat clicks within the
        flash window never lose it.
        """
        if button not in self._copy_button_originals:
            self._copy_button_originals[button] = button.text()
        button.setText("Copied ✓")
        original = self._copy_button_originals[button]
        # The timer is a CHILD of the button: when the C++ widget is destroyed
        # (test teardown), the timer dies with it — a bare singleShot lambda
        # would fire on a deleted object and poison whatever test runs next.
        timer = QTimer(button)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: button.setText(original))
        timer.start(1500)

    def _on_copy_result(self) -> None:
        QApplication.clipboard().setText(self._result_view.toPlainText())
        self._flash_copied(self._copy_button)

    # -- Favourite button: label picker + state feedback (field feedback 2026-12-27) ----

    def _populate_label_menu(self, menu: QMenu, on_pick: Callable[[int | None], None]) -> None:
        """Fill a popup with the label tree (root action + nested submenus)."""
        menu.clear()
        root_action = menu.addAction("Bookmark (no label)")
        root_action.triggered.connect(lambda _checked=False: on_pick(None))

        by_parent: dict[int | None, list[FavouriteLabel]] = {}
        for label in self._favourite_state.labels:
            by_parent.setdefault(label.parent_id, []).append(label)

        def add_level(parent_menu: QMenu, parent_id: int | None) -> None:
            children = sorted(by_parent.get(parent_id, ()), key=lambda lbl: lbl.name.casefold())
            for label in children:
                submenu = parent_menu.addMenu(label.name)
                action = submenu.addAction("Here")
                action.triggered.connect(lambda _checked=False, lid=label.id: on_pick(lid))
                add_level(submenu, label.id)

        add_level(menu, None)

    def _open_favourite_menu(self) -> None:
        result = self._last_result
        if result is None or result.status is LookupStatus.NOT_FOUND:
            return
        menu = self._favourite_menu
        self._populate_label_menu(menu, self._on_pick_favourite_label)
        menu.popup(self._favourite_button.mapToGlobal(self._favourite_button.rect().bottomLeft()))

    def _on_pick_favourite_label(self, label_id: int | None) -> None:
        result = self._last_result
        if result is None or result.status is LookupStatus.NOT_FOUND:
            return
        existing = next(
            (
                i
                for i in self._favourite_state.items
                if i.headword == result.headword and i.language == result.source_language.value
            ),
            None,
        )
        path = self._label_path(label_id)
        if existing is not None:
            # One row per word: picking another label moves it (no duplicates).
            if existing.label_id != label_id:
                self._worker.set_favourite_label(existing.id, label_id)
                self._fav_log.append(log_line("Moved", f"bookmark '{result.headword}'", path))
            return
        self._worker.add_favourite(
            result.headword,
            result.source_language,
            label_id=label_id,
            # Clone the displayed result (verified dictionary OR AI/web) so the
            # favourite row can show its detail offline forever after.
            result_json=result.model_dump_json(),
        )
        self._fav_log.append(log_line("Added", f"bookmark '{result.headword}'", f"under {path}"))

    def _label_path(self, label_id: int | None) -> str:
        if label_id is None:
            return "Bookmark"
        by_id = {label.id: label for label in self._favourite_state.labels}
        names: list[str] = []
        seen: set[int] = set()
        current = by_id.get(label_id)
        while current is not None and current.id not in seen:
            seen.add(current.id)
            names.append(current.name)
            current = by_id.get(current.parent_id) if current.parent_id is not None else None
        return "/".join(reversed(names)) or "Bookmark"

    def _refresh_favourite_feedback(self) -> None:
        result = self._last_result
        item = None
        if result is not None and result.status is not LookupStatus.NOT_FOUND:
            item = next(
                (
                    i
                    for i in self._favourite_state.items
                    if i.headword == result.headword and i.language == result.source_language.value
                ),
                None,
            )
        if item is None:
            self._favourite_button.setText("☆ Bookmark")
            self._favourite_button.setStyleSheet("")
        else:
            # Lit star = already favourited; the status line names its label.
            self._favourite_button.setText("★ Bookmarked")
            self._favourite_button.setStyleSheet("color: #d4a017; font-weight: bold;")
        if result is not None and result.status is not LookupStatus.NOT_FOUND:
            base = provenance_label(result)
            if item is not None:
                base += f" · ★ {self._label_path(item.label_id)}"
            self._status_label.setText(base)

    # -- Translate slots -----------------------------------------------------------------

    def _submit_translation(self, text: str) -> None:
        """Translation path of the merged Lookup tab (ADR-0005).

        Script auto-swap: Han-dominant input against an EN-source pair runs
        ZH→EN instead, so a CJK paste never mistranslates a stale direction.
        """
        if not text:
            return
        self._next_request_id += 1
        self._current_translation_request_id = self._next_request_id
        pair = cast("tuple[Language, Language]", self._direction_box.currentData())
        resolved = resolve_direction(text, pair)
        if resolved != pair:
            self._dictionary_log.append(
                log_line(
                    "Adjusted",
                    "translation direction",
                    f"{pair[0]}→{pair[1]} becomes {resolved[0]}→{resolved[1]}",
                )
            )
        source_language, target_language = resolved
        self._status_label.setText("Translating…")
        self._dictionary_log.append(log_line("Submitted", "translation", f"{len(text)} chars"))
        self._worker.submit_translation(
            TranslateRequest(
                request_id=self._current_translation_request_id,
                text=text,
                source_language=source_language,
                target_language=target_language,
            )
        )

    def _on_cancel_translation(self) -> None:
        self._worker.cancel_translation()
        self._current_translation_request_id = -1  # discard any late result
        self._status_label.setText("Cancelled")
        self._dictionary_log.append(log_line("Cancelled", "translation"))

    def _on_translation_result(self, request_id: int, payload: object) -> None:
        if request_id != self._current_translation_request_id:
            return  # stale (plan §11)
        result = cast(TranslationResult, payload)
        self._last_result_kind = "translation"
        self._result_view.setPlainText(format_translation_result(result))
        label = (
            "AI-generated — unverified" + (" (cached)" if result.cached else "")
            if result.status is LookupStatus.FOUND
            else "No result"
        )
        self._status_label.setText(label)
        # Favourites are words: a translated sentence is not one.
        self._favourite_button.setEnabled(False)
        # Keep the translation history panel current without manual refresh.
        self._worker.refresh_app_state()
        self._dictionary_log.append(log_line("Completed", "translation", label))

    def _clear_audio_row(self) -> None:
        while self._audio_row.count():
            item = self._audio_row.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    def _render_pronounce_button(self, headword: str, language_value: str) -> None:
        """Single 🔊 button on every verified hit; consent prompt lives in the click."""
        self._clear_audio_row()
        if self._services.audio is None:
            return  # demo/storage-less mode degrades honestly
        button = QPushButton("🔊 Pronounce", self)
        button.setToolTip("Play or download pronunciation recordings (Wikimedia Commons)")
        button.clicked.connect(
            lambda _checked=False, h=headword, lv=language_value: self._on_pronunciation_clicked(
                h, lv
            )
        )
        self._audio_row.addWidget(button)

    def _on_pronunciation_clicked(self, headword: str, language_value: str) -> None:
        audio = self._services.audio
        if audio is not None and not audio.enabled:
            answer = QMessageBox.question(
                self,
                "Download pronunciation?",
                f'Fetch pronunciation recordings for "{headword}" from\n'
                "Wikimedia Commons? Recordings are cached on this device.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self._worker.set_audio_enabled(True)  # persists; one-time consent
        sender = self.sender()
        if isinstance(sender, QPushButton):
            sender.setEnabled(False)
            sender.setText("🔊 Fetching…")
        self._worker.request_pronunciations(headword, language_value)

    def _on_pronunciations(self, headword: str, payload: object) -> None:
        """Render UK/US playback buttons for the current verified hit."""
        result = self._last_result
        if self._last_result_kind != "lookup" or result is None or result.headword != headword:
            return
        clips = cast("tuple[AudioClip, ...]", payload)
        self._clear_audio_row()
        if not clips:
            # Honest empty state: no recordings exist (or fetch failed).
            button = QPushButton("🔊 Pronounce", self)
            button.setEnabled(False)
            button.setToolTip("No pronunciation recordings found for this word")
            self._audio_row.addWidget(button)
            return
        for clip in clips:
            button = QPushButton(f"🔊 {clip.variant.upper()}", self)
            button.setToolTip(
                f"{clip.license_short} — Wikimedia Commons recording by "
                f"{clip.artist or 'unknown speaker'}"
            )
            path = clip.local_path
            if not path:
                button.setEnabled(False)
                self._audio_row.addWidget(button)
                continue
            button.clicked.connect(lambda _checked=False, p=path: self._play_audio(p))
            self._audio_row.addWidget(button)

    def _on_audio_state(self, state: QMediaPlayer.PlaybackState) -> None:
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self._dictionary_log.append(log_line("Started", "audio playback"))

    def _on_audio_error(self, err: QMediaPlayer.Error, msg: str) -> None:
        self._dictionary_log.append(log_line("Failed", "audio playback", f"{err}: {msg}"))

    def _play_audio(self, local_path: str) -> None:
        # Rebind to the CURRENT system default on every click. Qt caches the
        # output device when the audio backend initialises, so a user who
        # switches devices mid-session (user report 2026-12-27: afplay audible
        # while the long-running app stayed silent) would otherwise keep writing
        # into a stale device — e.g. idle AirPods left as default at launch.
        device = QMediaDevices.defaultAudioOutput()
        # QByteArray id → str cache key; PySide6's stubs type data() as
        # memoryview but it is bytes at runtime (verified on 3.15/Qt 6.12).
        device_key = cast("bytes", device.id().data()).decode("utf-8", "replace")
        if not device.isNull() and (
            self._audio_output is None or self._audio_output_device_id != device_key
        ):
            # Rebind only when the default actually changed; the player keeps
            # ownership of the sink we hand it.
            self._audio_output = QAudioOutput(device)
            self._audio_output_device_id = device_key
            self._audio_player.setAudioOutput(self._audio_output)
        self._audio_player.setSource(QUrl.fromLocalFile(local_path))
        self._audio_player.play()

    def _on_export_bookmarks(self) -> None:
        choice, _filter = QFileDialog.getSaveFileName(
            self,
            "Export bookmarks",
            "vocabloom-bookmarks.txt",
            "Text (*.txt);;JSON (*.json);;CSV (*.csv);;Anki package (*.apkg)",
        )
        if not choice:
            return
        suffix = Path(choice).suffix.lower()
        if suffix == ".apkg":
            self._worker.export_apkg(choice)
            return
        fmt = {".txt": "txt", ".json": "json", ".csv": "csv"}.get(suffix, "txt")
        self._worker.export_bookmarks(fmt, choice)

    def _on_import_bookmarks(self) -> None:
        choice, _filter = QFileDialog.getOpenFileName(
            self,
            "Import Anki notes (plain text)",
            "",
            "Anki notes (*.txt);;Anki package (*.apkg);;All files (*)",
        )
        if not choice:
            return
        if Path(choice).suffix.lower() == ".apkg":
            self._worker.import_anki_apkg(choice)
            return
        self._worker.import_anki_notes(choice)

    def _open_settings_window(self) -> None:
        self._settings_window.show()
        self._settings_window.raise_()
        self._settings_window.activateWindow()

    def _on_examples(self, headword: str, payload: object) -> None:
        """Insert background usage examples under the current dictionary hit."""
        result = self._last_result
        if (
            self._last_result_kind != "lookup"
            or result is None
            or result.headword != headword
            or not payload
        ):
            return
        lines = ["", "AI-generated — unverified"]
        for example in cast("tuple[Example, ...]", payload):
            lines.append(f"• {example.english} — {example.chinese}")
        self._result_view.append("\n".join(lines))
        self._dictionary_log.append(log_line("Ready", f"usage examples for '{headword}'"))

    # -- Compose slots (§11 amendment 2026-12-27b: chat-style rewrite view) ----------

    def _on_rewrite(self) -> None:
        text = self._compose_input.toPlainText().strip()
        if not text:
            return
        tone = self._tone_box.currentData()
        if not isinstance(tone, str):
            return
        self._next_request_id += 1
        self._current_rewrite_request_id = self._next_request_id
        self._compose_status.setText("Rewriting…")
        self._worker.submit_rewrite(
            RewriteRequest(request_id=self._current_rewrite_request_id, text=text, tone=tone)
        )
        self._compose_log.append(log_line("Submitted", "compose request", f"tone={tone}"))
        self._start_live_thinking()

    def _on_cancel_rewrite(self) -> None:
        self._worker.cancel_rewrite()
        self._current_rewrite_request_id = -1  # discard any late result
        self._end_live_thinking()
        self._compose_status.setText("Cancelled")
        self._compose_log.append(log_line("Cancelled", "compose request"))

    def _on_rewrite_result(self, request_id: int, payload: object) -> None:
        if request_id != self._current_rewrite_request_id:
            return  # stale (plan §11)
        self._end_live_thinking()
        result = cast(RewriteResult, payload)
        if result.status is not LookupStatus.FOUND or not result.rewritten:
            self._compose_status.setText(result.caveat or "No result")
            self._compose_log.append(
                log_line(
                    "Unavailable",
                    "compose result",
                    str(result.caveat) if result.caveat else "no result",
                )
            )
            return
        now_label = _format_timestamp(datetime.now())
        self._add_compose_bubble(
            text=result.original_text, header=f"You · {result.tone}", timestamp=now_label
        )
        if result.reasoning:
            # Deliberation sits BETWEEN the two bubbles (field feedback
            # 2026-12-27): bottom-of-assistant placement read as an afterthought.
            self._add_thinking_frame(result.reasoning)
        self._add_compose_bubble(
            text=result.rewritten,
            header="AI-generated — unverified" + (" (cached)" if result.cached else ""),
            footer=result.note,
            assistant=True,
            timestamp=now_label,
        )
        self._compose_live_keys.add((result.original_text, result.rewritten))
        self._compose_status.setText("")
        detail = "cached replay" if result.cached else ""
        self._compose_log.append(log_line("Completed", "compose request", detail))
        if result.note:
            self._compose_log.append(log_line("Added", "compose note", result.note))
        # Compose history seeds the chat view; refresh keeps it current.
        self._worker.refresh_app_state()

    def _add_thinking_frame(self, reasoning: str) -> None:
        """Standalone deliberation panel (amendment 2026-12-27g placement).

        Inserted between the user and assistant bubbles; collapsed by default.
        Display-only — never part of the rewritten output (§ provenance).
        """
        frame = QFrame(self._compose_host)
        frame.setObjectName("thinkingPanel")
        frame.setFrameShape(QFrame.Shape.NoFrame)  # flat tint via ADR-0002 stylesheet
        box = QVBoxLayout(frame)
        box.setContentsMargins(8, 6, 8, 6)

        toggle = QPushButton("Thinking process ▸", frame)
        toggle.setCheckable(True)
        view = QTextEdit(frame)
        view.setReadOnly(True)
        view.setText(reasoning)
        view.setMaximumHeight(160)
        view.setVisible(False)

        def _toggle_thinking(checked: bool, btn: QPushButton = toggle, v: QTextEdit = view) -> None:
            btn.setText("Thinking process ▾" if checked else "Thinking process ▸")
            v.setVisible(checked)

        toggle.toggled.connect(_toggle_thinking)
        box.addWidget(toggle)
        box.addWidget(view)

        self._compose_column.insertWidget(self._compose_column.count() - 1, frame)
        self._compose_hint.setVisible(False)

    def _add_compose_bubble(
        self,
        *,
        text: str,
        header: str,
        footer: str | None = None,
        assistant: bool = False,
        refine_text: str | None = None,
        timestamp: str | None = None,
    ) -> None:
        """One Slack-style message row (ADR-0002): bold sender and a muted
        human-readable time on the meta line, body below; no box chrome — rows
        are separated by whitespace only."""
        row = QWidget(self._compose_host)
        box = QVBoxLayout(row)
        box.setContentsMargins(4, 2, 4, 10)
        box.setSpacing(2)

        meta_row = QHBoxLayout()
        title = QLabel(header, row)
        title_font = title.font()
        title_font.setBold(True)
        title.setFont(title_font)
        meta_row.addWidget(title)
        if timestamp:
            time_label = QLabel(timestamp, row)
            time_label.setProperty("timeLabel", True)
            meta_row.addWidget(time_label)
        meta_row.addStretch(1)
        if refine_text is not None:
            refine_button = QPushButton("Refine", row)
            refine_button.clicked.connect(
                lambda _checked=False, src=refine_text: self._load_into_composer(src)
            )
            meta_row.addWidget(refine_button)
        # Every message gets a one-click Copy (field feedback: QLabel bodies are
        # mouse-selectable but have no context menu — selection alone was not
        # discoverable enough).
        copy_button = QPushButton("Copy", row)

        def _copy_bubble(
            _checked: bool = False, t: str = text, b: QPushButton = copy_button
        ) -> None:
            QApplication.clipboard().setText(t)
            self._flash_copied(b)

        copy_button.clicked.connect(_copy_bubble)
        meta_row.addWidget(copy_button)
        box.addLayout(meta_row)

        body = QLabel(text, row)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(body)

        if footer:
            note_label = QLabel(footer, row)
            note_label.setWordWrap(True)
            note_label.setProperty("noteLabel", True)
            box.addWidget(note_label)

        if self._compose_message_count and not assistant:
            # Obvious divider between conversation turns (field feedback
            # 2026-12-27): whitespace-only separation read as "no structure".
            # Placed before user rows so a reply stays attached to its
            # deliberation panel.
            divider = QFrame(self._compose_host)
            divider.setObjectName("messageDivider")
            divider.setFrameShape(QFrame.Shape.HLine)
            self._compose_column.insertWidget(self._compose_column.count() - 1, divider)
        self._compose_message_count += 1
        self._compose_column.insertWidget(self._compose_column.count() - 1, row)
        self._compose_hint.setVisible(False)

    # -- Live streaming thinking section (amendment 2026-12-27d) -------------------

    def _start_live_thinking(self) -> None:
        """Open the expandable live section while a generation is in flight."""
        if self._live_thinking_frame is not None:
            return  # one live section per generation
        frame = QFrame(self._compose_host)
        frame.setFrameShape(QFrame.Shape.StyledPanel)
        box = QVBoxLayout(frame)
        box.setContentsMargins(8, 6, 8, 6)

        head_row = QHBoxLayout()
        title = QLabel("Thinking…", frame)
        title_font = title.font()
        title_font.setBold(True)
        title.setFont(title_font)
        head_row.addWidget(title)
        head_row.addStretch(1)
        toggle = QPushButton("Thinking process ▾", frame)
        toggle.setCheckable(True)
        toggle.setChecked(True)  # streaming is the point: show it live
        view = QTextEdit(frame)
        view.setReadOnly(True)
        view.setMaximumHeight(160)

        def _toggle_live(checked: bool, btn: QPushButton = toggle, v: QTextEdit = view) -> None:
            btn.setText("Thinking process ▾" if checked else "Thinking process ▸")
            v.setVisible(checked)

        toggle.toggled.connect(_toggle_live)
        head_row.addWidget(toggle)
        box.addLayout(head_row)
        box.addWidget(view)

        self._compose_column.insertWidget(self._compose_column.count() - 1, frame)
        self._live_thinking_frame = frame
        self._live_thinking_view = view
        self._compose_hint.setVisible(False)

    def _on_reasoning_delta(self, text: str) -> None:
        view = self._live_thinking_view
        if view is None or not text:
            return  # result already landed, or empty delta
        view.moveCursor(QTextCursor.MoveOperation.End)
        view.insertPlainText(text)
        view.ensureCursorVisible()

    def _end_live_thinking(self) -> None:
        frame = self._live_thinking_frame
        if frame is not None:
            self._compose_column.removeWidget(frame)
            # Detach immediately: deleteLater() alone leaves the widget a child
            # of the host (and its buttons findable) until events are processed.
            frame.setParent(None)
            frame.deleteLater()
        self._live_thinking_frame = None
        self._live_thinking_view = None

    def _load_into_composer(self, text: str) -> None:
        self._compose_input.setPlainText(text)
        self._compose_status.setText("Loaded — adjust tone/text and Rewrite")

    def _on_rewrite_history(self, payload: object) -> None:
        if self._compose_seeded:
            return  # live appends own the view after seeding (amendment 2026-12-27b)
        items = cast(tuple[RewriteHistoryItem, ...], payload)
        self._compose_seeded = True
        for item in reversed(items):  # oldest first — chat order
            if (item.original_text, item.rewritten) in self._compose_live_keys:
                continue  # already displayed live; seeding must not duplicate it
            stamp = _humanize_utc(item.created_at_utc)
            self._add_compose_bubble(
                text=item.original_text,
                header=f"You · {item.tone}",
                refine_text=item.original_text,
                timestamp=stamp,
            )
            self._add_compose_bubble(
                text=item.rewritten,
                header="AI-generated — unverified",
                footer=item.note,
                assistant=True,
                timestamp=stamp,
            )

    def _on_clear_rewrites(self) -> None:
        # Two-step in-place confirmation (amendment 2026-12-27f): the blocking
        # modal never returned Yes reliably in field use, so clear appeared to
        # do nothing. Arm on first click, execute on second within 4 s.
        if self._clear_armed:
            self._disarm_clear()
            self._worker.clear_rewrites()
            self._clear_compose_conversation()
            # Full view reset: the composer and status belong to the cleared output.
            self._compose_input.clear()
            self._compose_status.setText("")
            return
        self._clear_armed = True
        self._clear_rewrites_button.setText("Confirm clear?")
        if self._clear_timer is None:
            self._clear_timer = QTimer(self)
            self._clear_timer.setSingleShot(True)
            self._clear_timer.timeout.connect(self._disarm_clear)
        self._clear_timer.start(4000)

    def _disarm_clear(self) -> None:
        self._clear_armed = False
        self._clear_rewrites_button.setText("Clear history")
        self._clear_compose_conversation()
        # Full view reset: the composer and status belong to the cleared output.
        self._compose_input.clear()
        self._compose_status.setText("")

    def _clear_compose_conversation(self) -> None:
        self._compose_live_keys.clear()
        self._compose_message_count = 0
        for index in range(self._compose_column.count() - 1, -1, -1):
            item = self._compose_column.itemAt(index)
            widget = item.widget() if item is not None else None
            if widget is not None and widget is not self._compose_hint:
                self._compose_column.takeAt(index)
                widget.deleteLater()
        self._compose_hint.setVisible(True)

    # -- History panels (ADR-0003) ---------------------------------------------------------

    def _on_histories_updated(self, payload: object) -> None:
        items = cast("tuple[HistoryItem, ...]", payload)
        self._history_panel.set_items(items)

    def _on_history_activate(self, item: HistoryItem) -> None:
        if item.kind == "lookup":
            self._on_dict_history_activate(item)
        else:
            self._on_translate_history_activate(item)

    def _on_delete_history_row(self, item: HistoryItem) -> None:
        self._worker.delete_history_item(item.id)

    def _on_clear_all_history(self) -> None:
        # Merged panel: Clear wipes both streams (per-kind caps still apply at
        # the repository level).
        self._worker.clear_history()

    def _on_delete_dict_history(self, item: HistoryItem) -> None:
        self._worker.delete_history_item(item.id)

    def _on_delete_translate_history(self, item: HistoryItem) -> None:
        self._worker.delete_history_item(item.id)

    def _on_dict_history_activate(self, item: HistoryItem) -> None:
        result = LookupResult.model_validate_json(item.result_json)
        self._last_result = result
        self._last_result_kind = "lookup"
        self._result_view.setPlainText(format_lookup_result(result))
        self._status_label.setText(provenance_label(result))
        self._tabs.setCurrentIndex(0)

    def _on_translate_history_activate(self, item: HistoryItem) -> None:
        result = TranslationResult.model_validate_json(item.result_json)
        self._last_result_kind = "translation"
        self._result_view.setPlainText(format_translation_result(result))
        self._status_label.setText("AI-generated — unverified")
        self._tabs.setCurrentIndex(0)

    def _apply_history_setting(self, enabled: bool) -> None:
        # Block signals so the programmatic update does not re-trigger the toggle.
        self._history_checkbox.blockSignals(True)
        self._history_checkbox.setChecked(enabled)
        self._history_checkbox.blockSignals(False)

    def _on_history_toggled(self, checked: bool) -> None:
        self._worker.set_history_enabled(checked)

    def _apply_retrieval_setting(self, enabled: bool) -> None:
        # Block signals so the programmatic update does not re-trigger the toggle.
        self._retrieval_checkbox.blockSignals(True)
        self._retrieval_checkbox.setChecked(enabled)
        self._retrieval_checkbox.blockSignals(False)

    def _on_retrieval_toggled(self, checked: bool) -> None:
        self._worker.set_retrieval_enabled(checked)

    # -- Appearance slots (§11 theme) ------------------------------------------------

    def _on_theme_changed(self, _index: int) -> None:
        mode = self._theme_combo.currentData()
        if isinstance(mode, str):
            # Persists on the worker loop; the emission re-applies idempotently.
            self._worker.set_theme(mode)

    def _apply_theme_setting(self, mode: object) -> None:
        """Populate + apply the persisted appearance selection."""
        if not isinstance(mode, str) or mode not in ("system", "light", "dark"):
            return
        self._theme_mode = mode
        self._theme_combo.blockSignals(True)
        index = self._theme_combo.findData(mode)
        if index >= 0:
            self._theme_combo.setCurrentIndex(index)
        self._theme_combo.blockSignals(False)
        self._apply_palette()

    def _on_color_scheme_changed(self, scheme: Qt.ColorScheme) -> None:
        # OS appearance changed while following it (§11 system mode).
        del scheme  # the current value is re-read from styleHints directly
        if self._theme_mode == "system":
            self._apply_palette()

    def _resolve_system_dark(self) -> bool:
        """True when the OS demands dark; Unknown (headless/offscreen) → light."""
        return QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark

    def _apply_palette(self) -> None:
        dark = self._theme_mode == "dark" or (
            self._theme_mode == "system" and self._resolve_system_dark()
        )
        app = QApplication.instance()
        if isinstance(app, QApplication):
            # App-level so dialogs/menus/popups follow too. (isinstance narrows
            # the QCoreApplication|None stub to the widget-application API.)
            app.setPalette(_build_palette(dark))
            app.setStyleSheet(_flat_stylesheet(dark))

    # -- AI backend slots (ADR-0001) -----------------------------------------------

    def _on_backend_changed(self, _index: int) -> None:
        backend = self._backend_combo.currentData()
        if isinstance(backend, str):
            self._worker.set_ai_backend(backend)
        self._update_backend_widgets()

    def _on_provider_type_changed(self, _index: int) -> None:
        self._update_key_status()

    def _on_save_remote_config(self) -> None:
        provider_type = self._provider_type_combo.currentData()
        if isinstance(provider_type, str):
            self._worker.save_remote_config(
                provider_type, self._base_url_edit.text(), self._model_edit.text()
            )

    def _on_save_api_key(self) -> None:
        key = self._api_key_edit.text().strip()
        provider_type = self._provider_type_combo.currentData()
        if key and isinstance(provider_type, str):
            self._worker.save_api_key(provider_type, key)
            self._api_key_edit.clear()

    def _on_forget_api_key(self) -> None:
        provider_type = self._provider_type_combo.currentData()
        if isinstance(provider_type, str):
            self._worker.forget_api_key(provider_type)

    def _apply_remote_settings(self, state: object) -> None:
        """Populate backend controls from persisted state (signals blocked)."""
        if not isinstance(state, RemoteBackendState):
            return
        self._remote_state = state
        self._backend_settings_available = state.available
        self._backend_combo.blockSignals(True)
        index = self._backend_combo.findData(state.backend)
        if index >= 0:
            self._backend_combo.setCurrentIndex(index)
        self._backend_combo.blockSignals(False)
        self._provider_type_combo.blockSignals(True)
        type_index = self._provider_type_combo.findData(state.provider_type)
        if type_index >= 0:
            self._provider_type_combo.setCurrentIndex(type_index)
        self._provider_type_combo.blockSignals(False)
        self._base_url_edit.setText(state.base_url)
        self._model_edit.setText(state.model)
        self._update_backend_widgets()
        self._update_key_status()

    def _update_backend_widgets(self) -> None:
        """Remote config widgets are only meaningful when 'remote' is selected."""
        remote_selected = self._backend_combo.currentData() == "remote"
        available = self._backend_settings_available
        self._backend_combo.setEnabled(available)
        for widget in (
            self._provider_type_combo,
            self._base_url_edit,
            self._model_edit,
            self._api_key_edit,
            self._save_remote_button,
            self._save_key_button,
            self._forget_key_button,
        ):
            widget.setEnabled(available and remote_selected)
        if not available:
            self._key_status_label.setText(
                "AI backend settings unavailable in this mode (demo or storage-less)."
            )

    def _update_key_status(self) -> None:
        state = self._remote_state
        provider_type = self._provider_type_combo.currentData()
        if state is None or not self._backend_settings_available:
            return
        if not isinstance(provider_type, str):
            return
        has_key = (
            state.has_openai_key if provider_type == OPENAI_COMPAT else state.has_anthropic_key
        )
        self._key_status_label.setText(
            "API key stored for this provider."
            if has_key
            else "No API key stored for this provider."
        )

    # -- Settings tab slots (plan §13 model management) ---------------------------

    def _on_verify_model(self) -> None:
        # Immediate acknowledgement; the terminal ok/not-ok result arrives via
        # model_operation_result / model_operation_failed (field feedback).
        self._model_status_label.setText("Verifying integrity (SHA-256) …")
        self._model_verify_button.setEnabled(False)
        self._settings_log.append(log_line("Started", "integrity verification", "SHA-256"))
        self._worker.verify_model()

    def _on_download_model(self) -> None:
        self._model_status_label.setText(
            "Downloading model — progress below; verified before activation."
        )
        self._model_download_button.setEnabled(False)
        self._settings_log.append(
            log_line("Started", "model download", "verified before activation")
        )
        self._worker.download_model()

    def _apply_model_status(self, status: ArtifactStatus) -> None:
        size_gb = status.expected_size / 1e9
        if status.state is ArtifactState.VERIFIED:
            text = f"Bundle model installed and verified ({size_gb:.2f} GB)."
        elif status.state is ArtifactState.UNVERIFIED:
            text = (
                f"Bundle model installed ({size_gb:.2f} GB) — integrity not yet "
                "verified; first run checks automatically."
            )
        elif status.state is ArtifactState.CORRUPT:
            text = (
                "Bundle model artifact is corrupt or the wrong size — download / repair required."
            )
        else:  # MISSING
            text = (
                f"Model not installed — AI features need a one-time download of "
                f"about {size_gb:.2f} GB. The dictionary works offline without it."
            )
        self._model_status_label.setText(text)
        self._model_verify_button.setEnabled(status.state is not ArtifactState.MISSING)
        # Re-download intent is explicit once the model is already verified
        # (field feedback: testers couldn't tell a prior download's outcome).
        if status.state is ArtifactState.VERIFIED:
            self._model_download_button.setText("Download again (repair)")
        else:
            self._model_download_button.setText("Download / repair")
        # Any status emission ends an operation: hide progress + cancel affordances.
        self._model_progress.setVisible(False)
        self._model_cancel_button.setVisible(False)

    def _apply_download_progress(self, done: int, total: int) -> None:
        self._model_progress.setVisible(True)
        self._model_cancel_button.setVisible(True)
        if total > 0:
            self._model_progress.setMaximum(total)
            self._model_progress.setValue(done)

    def _apply_model_operation_result(self, message: str) -> None:
        """Explicit terminal success feedback (verify passed / download done)."""
        self._model_status_label.setText(message)
        self._settings_log.append(log_line("Completed", "model operation", message))
        self._model_download_button.setEnabled(True)

    def _on_model_operation_failed(self, message: str) -> None:
        self._model_status_label.setText(f"Error: {message}")
        self._settings_log.append(log_line("Failed", "model operation", message))
        # Operations ended — restore the download affordance (verify button is
        # re-enabled by the status emission that precedes every terminal message).
        self._model_download_button.setEnabled(True)

    # -- Favourites: label tree + items (ADR-0003) ---------------------------------------

    def _on_favourites_updated(self, payload: object) -> None:
        state = cast(FavouritesState, payload)
        signature = (
            tuple((item.id, item.label_id) for item in state.items),
            tuple((label.id, label.name, label.parent_id) for label in state.labels),
        )
        if signature == getattr(self, "_fav_signature", None):
            # Unchanged favourites: skip rebuild churn (accessibility-bridge
            # warnings + needless widget work on every lookup refresh).
            return
        self._fav_signature = signature
        self._favourite_state = state
        selected_id = self._selected_label_id()
        self._rebuild_fav_tree(selected_id)
        self._refresh_fav_list()
        self._refresh_favourite_feedback()

    def _on_favourites_error(self, message: str) -> None:
        self._fav_status.setText(message)

    def _selected_label_id(self) -> int | None:
        node = self._fav_tree.currentItem()
        if node is None:
            return None
        value = node.data(0, Qt.ItemDataRole.UserRole)
        return None if value in (None, -1) else int(value)

    def _rebuild_fav_tree(self, selected_id: int | None) -> None:
        self._fav_tree.blockSignals(True)
        self._fav_tree.clear()
        root = QTreeWidgetItem(self._fav_tree, ["Bookmark"])
        root.setData(0, Qt.ItemDataRole.UserRole, -1)  # unlabelled bucket
        by_parent: dict[int | None, list[FavouriteLabel]] = {}
        for label in self._favourite_state.labels:
            by_parent.setdefault(label.parent_id, []).append(label)

        def add_children(parent_node: QTreeWidgetItem, parent_id: int | None) -> None:
            children = sorted(by_parent.get(parent_id, ()), key=lambda lbl: lbl.name.casefold())
            for label in children:
                node = QTreeWidgetItem(parent_node, [label.name])
                node.setData(0, Qt.ItemDataRole.UserRole, label.id)
                add_children(node, label.id)

        add_children(root, None)
        self._fav_tree.expandAll()
        target = root if selected_id is None else self._find_node(selected_id)
        if target is not None:
            self._fav_tree.setCurrentItem(target)
        self._fav_tree.blockSignals(False)

    def _find_node(self, label_id: int) -> QTreeWidgetItem | None:
        stack: list[QTreeWidgetItem] = [
            node
            for i in range(self._fav_tree.topLevelItemCount())
            if (node := self._fav_tree.topLevelItem(i)) is not None
        ]
        while stack:
            node = stack.pop()
            if node.data(0, Qt.ItemDataRole.UserRole) == label_id:
                return node
            for index in range(node.childCount()):
                child = node.child(index)
                if child is not None:
                    stack.append(child)
        return None

    def _refresh_fav_list(self) -> None:
        selected = self._selected_label_id()
        self._fav_items_shown = [
            item for item in self._favourite_state.items if item.label_id == selected
        ]
        self._fav_item_tree.clear()
        for item in self._fav_items_shown:
            node = QTreeWidgetItem(self._fav_item_tree, [f"{item.headword} ({item.language})"])
            node.setData(0, Qt.ItemDataRole.UserRole, item.id)
            # This PySide6 build exposes no ItemIsExpandable flag and Qt draws
            # the branch arrow only for rows with children — a placeholder child
            # is the affordance that makes detail reachable by mouse.
            QTreeWidgetItem(node, ["(expand for detail)"])

    def _current_fav_row(self) -> int:
        """Top-level row of the current selection (children walk up to it)."""
        node = self._fav_item_tree.currentItem()
        while node is not None and node.parent() is not None:
            node = node.parent()
        if node is None:
            return -1
        return self._fav_item_tree.indexOfTopLevelItem(node)

    def _on_fav_item_expanded(self, node: QTreeWidgetItem) -> None:
        # Lazy + once per row: detail fetches go through the worker loop.
        if node.data(0, Qt.ItemDataRole.UserRole + 1):
            return
        item = next(
            (
                i
                for i in self._favourite_state.items
                if i.id == node.data(0, Qt.ItemDataRole.UserRole)
            ),
            None,
        )
        if item is None:
            return
        node.setData(0, Qt.ItemDataRole.UserRole + 1, True)
        if item.result_json:
            self._render_snapshot(node, item.result_json)
            return
        self._worker.load_favourite_detail(item.headword, item.language)

    def _attach_detail_text_area(self, node: QTreeWidgetItem, text: str) -> None:
        """Expanded detail is ONE read-only text area, not per-line items.

        Field feedback 2026-12-27: line-per-item rows fragmented the entry; a
        single wrapped text block reads like the dictionary result view.
        """
        child = QTreeWidgetItem(node, [""])
        editor = QTextEdit(child.treeWidget() or node)
        editor.setReadOnly(True)
        # ClickFocus, not NoFocus (user report 2026-12-28): with NoFocus the
        # area could be mouse-selected but never received keyboard focus, so
        # Cmd/Ctrl+C silently did nothing while right-click→Copy worked.
        editor.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        editor.setText(text)
        # Size to content (wrapped), bounded so long entries stay scrollable.
        editor.document().setTextWidth(max(200, self._fav_item_tree.viewport().width()))
        height = int(editor.document().documentLayout().documentSize().height()) + 16
        editor.setFixedHeight(min(320, max(72, height)))
        self._fav_item_tree.setItemWidget(child, 0, editor)

    def _render_snapshot(self, node: QTreeWidgetItem, result_json: str) -> None:
        """Render the cloned lookup result stored on the favourite row."""
        try:
            result = LookupResult.model_validate_json(result_json)
        except ValueError:
            # Corrupt snapshot: fall through to an honest empty state.
            self._attach_detail_text_area(node, "Stored detail could not be read.")
            return
        while node.childCount():
            child = node.child(0)
            if child is not None:
                node.removeChild(child)
        lines = [provenance_label(result)]
        for index, sense in enumerate(result.senses, start=1):
            parts = [p for p in (sense.part_of_speech, sense.definition_en) if p]
            text = " — ".join(parts) if parts else "(no definition recorded)"
            lines.append(f"{index}. {text}")
            if sense.meaning_zh:
                lines.append("中文：" + " / ".join(sense.meaning_zh))
        if result.ipa or result.pinyin:
            phonetic = result.ipa or result.pinyin
            lines.append(f"Pronunciation: {phonetic}")
        self._attach_detail_text_area(node, "\n".join(lines))

    def _on_fav_details(self, headword: str, language_value: str, entries: object) -> None:
        rows = cast("tuple[LexicalEntry, ...]", entries)
        for index in range(self._fav_item_tree.topLevelItemCount()):
            node = self._fav_item_tree.topLevelItem(index)
            if node is None or node.data(0, Qt.ItemDataRole.UserRole + 2):
                continue
            item = next(
                (
                    i
                    for i in self._favourite_state.items
                    if i.id == node.data(0, Qt.ItemDataRole.UserRole)
                ),
                None,
            )
            if item is None or item.headword != headword or item.language != language_value:
                continue
            node.setData(0, Qt.ItemDataRole.UserRole + 2, True)
            # Drop the placeholder affordance before inserting real detail.
            while node.childCount():
                child = node.child(0)
                if child is not None:
                    node.removeChild(child)
            if not rows:
                self._attach_detail_text_area(node, "No lexical entry in the bundled pack.")
                continue
            lines: list[str] = []
            for entry in rows:
                if entry.ipa or entry.pinyin:
                    phonetic = entry.ipa or entry.pinyin
                    lines.append(f"Pronunciation: {phonetic}")
                parts = [p for p in (entry.part_of_speech, entry.definition_en) if p]
                text = " — ".join(parts) if parts else "(no definition recorded)"
                lines.append(f"{text}  [{entry.source_id}]")
                if entry.meaning_zh:
                    # The verified en→zh translation carried by the lexical pack.
                    lines.append("中文：" + " / ".join(entry.meaning_zh))
            self._attach_detail_text_area(node, "\n".join(lines))

    def _on_fav_node_selected(self) -> None:
        self._refresh_fav_list()

    def _selected_fav_items(self) -> list[FavouriteItem]:
        """Favourites behind the current multi-selection (children walk up)."""
        ids: set[int] = set()
        for node in self._fav_item_tree.selectedItems():
            top: QTreeWidgetItem | None = node
            while top is not None and top.parent() is not None:
                top = top.parent()
            if top is None:
                continue
            value = top.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(value, int):
                ids.add(value)
        return [item for item in self._favourite_state.items if item.id in ids]

    def _on_fav_double_clicked(self, node: QTreeWidgetItem, _column: int) -> None:
        # Double-click is an alternative to the expander arrow (user request).
        top: QTreeWidgetItem | None = node
        while top is not None and top.parent() is not None:
            top = top.parent()
        if top is not None:
            top.setExpanded(not top.isExpanded())

    def _on_move_to_clicked(self) -> None:
        if not self._selected_fav_items():
            self._fav_status.setText("Select bookmark(s) first.")
            return
        menu = self._move_menu
        self._populate_label_menu(menu, self._on_pick_move_label)
        menu.popup(self._fav_move_button.mapToGlobal(self._fav_move_button.rect().bottomLeft()))

    def _on_pick_move_label(self, label_id: int | None) -> None:
        items = self._selected_fav_items()
        if not items:
            return
        path = self._label_path(label_id)
        moved = 0
        for item in items:
            if item.label_id != label_id:
                self._worker.set_favourite_label(item.id, label_id)
                # Log names the destination — a bare "moved" was useless.
                self._fav_log.append(log_line("Moved", f"bookmark '{item.headword}'", path))
                moved += 1
        self._fav_status.setText(
            f"Moved {moved} bookmark(s) to {path}." if moved else f"Already in {path}."
        )

    # -- inline label editor (no modal dialogs, ADR-0003) -------------------------------

    def _on_new_label(self) -> None:
        self._label_edit_mode = "create"
        self._label_edit_parent = self._selected_label_id()
        self._label_editor_box.setVisible(True)
        self._label_editor.clear()
        where = "Bookmark (root)" if self._label_edit_parent is None else "the selected label"
        self._fav_status.setText(f"New label under {where}:")

    def _on_rename_label(self) -> None:
        label_id = self._selected_label_id()
        if label_id is None:
            self._fav_status.setText("Select a label to rename (root bucket cannot).")
            return
        node = self._find_node(label_id)
        self._label_edit_mode = "rename"
        self._label_edit_target = label_id
        self._label_editor_box.setVisible(True)
        self._label_editor.setText(node.text(0) if node else "")

    def _on_delete_label(self) -> None:
        label_id = self._selected_label_id()
        if label_id is None:
            self._fav_status.setText("Select a label to delete (root bucket cannot).")
            return
        # User decision 2026-12-28: deletion removes the subtree's bookmarks;
        # warn first whenever anything lives under it.
        subtree = self._label_subtree_ids(label_id)
        fav_count = sum(1 for item in self._favourite_state.items if item.label_id in subtree)
        label_count = len(subtree) - 1
        if fav_count or label_count:
            answer = QMessageBox.question(
                self,
                "Delete label?",
                f"Delete this label and {label_count} sub-label(s), removing "
                f"{fav_count} bookmark(s) under it? This cannot be undone.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        label_name = next(
            (label.name for label in self._favourite_state.labels if label.id == label_id),
            "?",
        )
        self._worker.delete_label(label_id)
        self._fav_log.append(
            log_line(
                "Deleted",
                f"label '{label_name}'",
                f"{fav_count} bookmarks, {label_count} sub-labels",
            )
        )
        self._fav_status.setText("Label and its bookmarks removed.")

    def _label_subtree_ids(self, label_id: int) -> set[int]:
        ids = {label_id}
        changed = True
        while changed:
            changed = False
            for label in self._favourite_state.labels:
                if label.parent_id in ids and label.id not in ids:
                    ids.add(label.id)
                    changed = True
        return ids

    def _on_label_editor_ok(self) -> None:
        name = self._label_editor.text().strip()
        if not name:
            return
        if self._label_edit_mode == "rename" and self._label_edit_target is not None:
            self._worker.rename_label(self._label_edit_target, name)
        else:
            self._worker.create_label(name, self._label_edit_parent)
        self._hide_label_editor()

    def _hide_label_editor(self) -> None:
        self._label_editor_box.setVisible(False)

    def _on_remove_favourite(self) -> None:
        items = self._selected_fav_items()
        if not items:
            self._fav_status.setText("Select bookmark(s) first.")
            return
        for item in items:
            self._worker.remove_favourite(item.headword, Language(item.language))

    # -- lifecycle ------------------------------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        self._worker.close()
        super().closeEvent(event)
