"""Async worker bridge: dedicated event loop thread with typed requests (plan §11).

Design rules encoded here:

- One dedicated QThread owns one asyncio loop; the coordinators and all
  app-state SQLite I/O run there, so no locks are needed — the UI thread only
  schedules work via ``call_soon_threadsafe``.
- Superseded requests are cancelled and their results discarded by request ID;
  stale results are never emitted (plan §11). Lookup and translation share one
  request-ID space owned by the window, so a single ``failed`` signal routes
  unambiguously.
- Qt widgets are never touched from the worker thread: signals cross threads
  through Qt's queued connections.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from vocabloom.application.audio import PronunciationCoordinator
from vocabloom.application.bookmarks import (
    AnkiNotesImportError,
    ensure_label_chain,
    export_csv,
    export_json,
    export_text,
    html_to_plain,
    label_chain,
    parse_anki_notes,
    render_note_back,
    resolve_deck_segments,
)
from vocabloom.application.lookup import LookupCoordinator
from vocabloom.application.retrieval import RetrievalPolicy
from vocabloom.application.rewrite import RewriteCoordinator
from vocabloom.application.translation import TranslationCoordinator
from vocabloom.domain.enums import Language
from vocabloom.domain.errors import (
    ModelDownloadError,
    ModelVerificationError,
)
from vocabloom.domain.models import FavouritesState, HistoryItem, LookupResult
from vocabloom.domain.protocols import LexiconRepository
from vocabloom.infrastructure.anki.apkg import (
    ApkgError,
    ApkgExportRow,
    read_apkg,
    write_apkg,
)
from vocabloom.infrastructure.providers.factory import (
    ANTHROPIC,
    OPENAI_COMPAT,
    api_key_name,
)
from vocabloom.infrastructure.runtime.model_management import ModelManagement
from vocabloom.infrastructure.secrets import KeyStore
from vocabloom.infrastructure.storage.app_state import AppStateRepository
from vocabloom.ui.process_log import log_line


@dataclass(frozen=True, slots=True)
class LookupRequest:
    """Typed request handed from the UI thread to the worker loop."""

    request_id: int
    query: str
    source_language: Language
    target_language: Language


@dataclass(frozen=True, slots=True)
class TranslateRequest:
    """Typed translation request (plan §11 Translate view)."""

    request_id: int
    text: str
    source_language: Language
    target_language: Language


@dataclass(frozen=True, slots=True)
class RewriteRequest:
    """Typed rewrite request (plan §11 amendment 2026-12-26; Rewrite view)."""

    request_id: int
    text: str
    tone: str


#: Valid AI backend selections (ADR-0001); unset persists as "local" — the
#: historical behaviour (use the installed bundle model when present).
_AI_BACKENDS = frozenset({"none", "local", "remote"})

#: Appearance selections (§11 dark/light theme); unset defaults to following the OS.
_THEME_MODES = frozenset({"system", "light", "dark"})


@dataclass(frozen=True, slots=True)
class RemoteBackendState:
    """Persisted AI backend selection + remote config state (ADR-0001).

    ``available=False`` means demo/storage-less mode — the UI disables the
    backend controls instead of showing dead widgets.
    """

    available: bool
    backend: str = "local"  # "none" | "local" | "remote"
    provider_type: str = OPENAI_COMPAT
    base_url: str = ""
    model: str = ""
    has_openai_key: bool = False
    has_anthropic_key: bool = False


def _shutdown_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Cancel pending tasks and stop the loop; runs on the worker loop itself."""
    for task in asyncio.all_tasks(loop):
        task.cancel()
    loop.stop()


async def _graceful_shutdown(
    loop: asyncio.AbstractEventLoop, hook: Callable[[], Awaitable[None]]
) -> None:
    """Run an app-owned cleanup coroutine on the worker loop, then stop it.

    Used for managed-runtime shutdown (plan §10 graceful exit): the hook runs
    while the loop is still alive; failures never block application exit.
    """
    # Best-effort cleanup; orphan recovery (stale-socket cleanup) covers crashes.
    with contextlib.suppress(Exception):
        await hook()
    _shutdown_loop(loop)


class _LoopThread(QThread):
    """QThread subclass that owns a single asyncio event loop."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._started = threading.Event()

    @property
    def loop(self) -> asyncio.AbstractEventLoop | None:
        return self._loop

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        self._started.set()
        try:
            loop.run_forever()
        finally:
            # Cancel anything still pending so shutdown does not leak tasks.
            for task in asyncio.all_tasks(loop):
                task.cancel()
            loop.close()

    def wait_ready(self, timeout: float = 5.0) -> bool:
        return self._started.wait(timeout)


class LookupWorker(QObject):
    """Bridges UI-thread requests to the dedicated async worker loop."""

    #: (request_id, LookupResult) — emitted only for the current lookup request.
    result_ready = Signal(int, object)
    #: (request_id, TranslationResult) — emitted only for the current translation.
    translation_ready = Signal(int, object)

    rewrite_ready = Signal(int, object)

    rewrite_history_updated = Signal(object)

    #: Live reasoning deltas during a streamed compose generation (amendment 2026-12-27d).
    reasoning_delta = Signal(str)
    #: (request_id, human-readable message) for operational failures of either kind.
    failed = Signal(int, str)
    #: Fresh history list after any load/mutation (plan §12 storage rules).
    history_updated = Signal(object)
    #: Atomic favourites snapshot (labels + items) after any mutation/load.
    favourites_updated = Signal(object)
    #: Validation feedback for label/favourite mutations (ADR-0003).
    favourites_error = Signal(str)
    #: Pronunciation clips for the current headword (ADR-0007):
    #: (headword, tuple[AudioClip, ...]) — empty when unavailable/off-consent.
    pronunciation_ready = Signal(str, object)
    #: Human-readable progress lines for the Dictionary process log (ADR-0007).
    audio_feedback = Signal(str)
    #: Bookmark export/import progress + honest failures (user request 2026-12-28).
    bookmark_feedback = Signal(str)
    #: Background usage examples for a verified dictionary hit (ADR-0005):
    #: (headword, tuple[Example, ...]) — empty tuple means unavailable/failed.
    examples_ready = Signal(str, object)
    #: Lazy lexical detail for an expanded favourites row:
    #: (headword, language value, tuple[LexicalEntry, ...]) — empty tuple means
    #: the bundled pack has no entry (honest "no result", never fabricated).
    favourite_details_ready = Signal(str, str, object)
    #: Current history-storage toggle state (§12 user control).
    settings_updated = Signal(bool)
    #: Current online-retrieval opt-in state (§8 default OFF; explicit consent).
    retrieval_updated = Signal(bool)
    #: Bundle-model integrity state (§13) — emitted on startup and after any
    #: status/verify/download change. Payload: ArtifactStatus.
    model_status_updated = Signal(object)
    #: (bytes_done, total_bytes) during a bundle-model download; throttled by
    #: the downloader's byte-delta step so signal volume stays bounded.
    download_progress = Signal(int, int)
    #: Human-readable message when a model operation fails (not request-keyed).
    model_operation_failed = Signal(str)

    #: Explicit terminal success feedback for verify/download operations —
    #: field testing 2026-12-26: an unchanged status line gave no ok/not-ok signal.
    model_operation_result = Signal(str)

    #: ADR-0001 AI backend selection + remote provider config state.
    remote_settings_updated = Signal(object)

    #: Appearance selection ("system" | "light" | "dark"); applied live by the UI.
    theme_updated = Signal(str)

    def __init__(
        self,
        coordinator: LookupCoordinator,
        *,
        translation: TranslationCoordinator | None = None,
        rewrite: RewriteCoordinator | None = None,
        app_state: AppStateRepository | None = None,
        audio: PronunciationCoordinator | None = None,
        lexicon: LexiconRepository | None = None,
        retrieval_policy: RetrievalPolicy | None = None,
        model_management: ModelManagement | None = None,
        keystore: KeyStore | None = None,
        on_close: Callable[[], Awaitable[None]] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._coordinator = coordinator
        self._translation = translation
        self._rewrite = rewrite
        self._app_state = app_state
        #: ADR-0007 pronunciation audio coordinator; None degrades honestly.
        self._audio = audio
        #: Lexical pack for favourites detail rows (ADR-0003 follow-up).
        self._lexicon = lexicon
        #: §8 retrieval policy; mutated on the worker loop only (bridge rule).
        self._retrieval_policy = retrieval_policy
        #: §13 bundle-model management; None in demo/dictionary-only mode.
        self._model_management = model_management
        #: ADR-0001 credential store for remote API keys; None in demo mode.
        self._keystore = keystore
        # Download state — touched only from the worker loop (bridge rule);
        # cancel_download() schedules onto this loop like lookup cancellation.
        self._download_cancel: asyncio.Event | None = None
        self._downloading = False
        #: Optional app-owned cleanup coroutine run on the worker loop at close.
        self._on_close = on_close
        self._thread = _LoopThread(self)
        # Touched only from the worker loop (see module docstring).
        self._current_request_id = -1
        self._task: asyncio.Task[None] | None = None
        self._current_translation_request_id = -1
        self._translation_task: asyncio.Task[None] | None = None
        self._current_rewrite_request_id = -1
        self._rewrite_task: asyncio.Task[None] | None = None
        # Serialises every app-state operation on the worker loop. Without it,
        # a slow earlier read (e.g. the initial refresh yielding at its first
        # to_thread hop) could emit STALE state after a later one — overwriting
        # freshly populated lists with empty reads (caught by flaky UI tests).
        self._app_state_lock = asyncio.Lock()
        self._thread.start()
        if not self._thread.wait_ready():
            raise RuntimeError("worker event loop failed to start")

    # -- UI-thread entry points (thread-safe) --------------------------------

    def submit(self, request: LookupRequest) -> None:
        """Schedule a lookup; supersedes and cancels any in-flight request."""
        self._schedule(self._dispatch, request)

    def cancel_current(self) -> None:
        """Cancel the in-flight lookup without emitting a result."""
        self._schedule(self._cancel_current)

    def submit_translation(self, request: TranslateRequest) -> None:
        """Schedule a translation; supersedes and cancels any in-flight one."""
        self._schedule(self._dispatch_translation, request)

    def cancel_translation(self) -> None:
        """Cancel the in-flight translation without emitting a result."""
        self._schedule(self._cancel_current_translation)

    def submit_rewrite(self, request: RewriteRequest) -> None:
        """Schedule a rewrite; supersedes and cancels any in-flight one."""
        self._schedule(self._dispatch_rewrite, request)

    def cancel_rewrite(self) -> None:
        """Cancel the in-flight rewrite without emitting a result."""
        self._schedule(self._cancel_current_rewrite)

    def delete_rewrite_item(self, item_id: int) -> None:
        self._schedule_coro(self._delete_rewrite_item(item_id))

    def clear_rewrites(self) -> None:
        self._schedule_coro(self._clear_rewrites())

    # App-state operations (plan §12): all SQLite I/O runs on the worker loop.

    def refresh_app_state(self) -> None:
        """Load history + favourites + toggle state; emit all three signals."""
        self._schedule_coro(self._refresh_app_state())

    def delete_history_item(self, item_id: int) -> None:
        self._schedule_coro(self._delete_history_item(item_id))

    def clear_history(self, kind: str | None = None) -> None:
        self._schedule_coro(self._clear_history(kind))

    def set_history_enabled(self, enabled: bool) -> None:
        self._schedule_coro(self._set_history_enabled(enabled))

    def set_retrieval_enabled(self, enabled: bool) -> None:
        """§8 explicit opt-in/out; persists when storage exists."""
        self._schedule_coro(self._set_retrieval_enabled(enabled))

    def set_audio_enabled(self, enabled: bool) -> None:
        """ADR-0007 consent (one-time prompt); persists + flips the coordinator flag."""
        self._schedule_coro(self._set_audio_enabled(enabled))

    async def _set_audio_enabled(self, enabled: bool) -> None:
        if self._app_state is not None:
            await self._app_state.set_setting("audio_enabled", "1" if enabled else "0")
        if self._audio is not None:
            # Worker-loop mutation only — the coordinator reads this flag on
            # the same loop (bridge rule; no cross-thread mutable state).
            self._audio.set_enabled(enabled)

    # -- AI backend settings (ADR-0001) ------------------------------------------

    def set_ai_backend(self, backend: str) -> None:
        """Persist the AI backend choice; takes effect on next launch."""
        self._schedule_coro(self._set_ai_backend(backend))

    def save_remote_config(self, provider_type: str, base_url: str, model: str) -> None:
        """Persist remote provider type/base-URL/model (next-launch effect)."""
        self._schedule_coro(self._save_remote_config(provider_type, base_url, model))

    def save_api_key(self, provider_type: str, key: str) -> None:
        """Store the user's API key in the owner-only credential file."""
        self._schedule_coro(self._save_api_key(provider_type, key))

    def forget_api_key(self, provider_type: str) -> None:
        """Remove a stored API key from the credential file."""
        self._schedule_coro(self._forget_api_key(provider_type))

    def set_theme(self, mode: str) -> None:
        """Persist the appearance choice; the UI applies it immediately."""
        self._schedule_coro(self._set_theme(mode))

    # -- Bundle-model management (plan §13) ------------------------------------

    def refresh_model_status(self) -> None:
        """Emit the current bundle-model integrity state (fast, no hashing)."""
        if self._model_management is not None:
            self._schedule_coro(self._refresh_model_status())

    def verify_model(self) -> None:
        """Run a full SHA-256 verification pass on the worker loop."""
        if self._model_management is not None:
            self._schedule_coro(self._verify_model())

    def download_model(self) -> None:
        """Download/repair the bundle artifact with progress + cancellation."""
        if self._model_management is not None:
            self._schedule_coro(self._download_model())

    def cancel_download(self) -> None:
        """Request cancellation of an in-flight model download (thread-safe)."""
        self._schedule(self._cancel_download)

    def add_favourite(
        self,
        headword: str,
        language: Language,
        *,
        label_id: int | None = None,
        result_json: str | None = None,
    ) -> None:
        self._schedule_coro(self._add_favourite(headword, language, label_id, result_json))

    def request_pronunciations(self, headword: str, language_value: str) -> None:
        """Fetch cached-or-fresh pronunciation clips for one headword."""
        self._schedule_coro(self._run_pronunciations(headword, language_value))

    async def _run_pronunciations(self, headword: str, language_value: str) -> None:
        if self._audio is None:
            self.pronunciation_ready.emit(headword, ())
            return
        try:
            language = Language(language_value)
        except ValueError:
            self.pronunciation_ready.emit(headword, ())
            return
        self.audio_feedback.emit(log_line("Started", f"pronunciation fetch for '{headword}'"))
        try:
            clips = await self._audio.pronunciations(headword, language)
        except Exception as exc:  # honest failure line; never a silent stall
            self.audio_feedback.emit(
                log_line("Failed", f"pronunciation fetch for '{headword}'", str(exc))
            )
            self.pronunciation_ready.emit(headword, ())
            return
        if clips:
            variants = ", ".join(c.variant.upper() for c in clips)
            self.audio_feedback.emit(
                log_line("Completed", f"pronunciation for '{headword}'", variants)
            )
        else:
            self.audio_feedback.emit(log_line("No-result", f"recordings for '{headword}'"))
        self.pronunciation_ready.emit(headword, clips)

    # -- bookmarks export/import (user request 2026-12-28) -------------------------

    def export_bookmarks(self, fmt: str, path_str: str) -> None:
        self._schedule_coro(self._run_export_bookmarks(fmt, Path(path_str)))

    async def _run_export_bookmarks(self, fmt: str, path: Path) -> None:
        if self._app_state is None:
            self.bookmark_feedback.emit(
                log_line("Unavailable", "bookmark export", "no user-state storage")
            )
            return
        try:
            favourites = await self._app_state.list_favourites()
            labels = await self._app_state.list_labels()
            if fmt == "txt":
                payload = export_text(favourites, labels)
            elif fmt == "json":
                payload = export_json(favourites, labels)
            elif fmt == "csv":
                payload = export_csv(favourites, labels)
            else:
                self.bookmark_feedback.emit(
                    log_line("Failed", f"export as '{fmt}'", "unknown format")
                )
                return
            await asyncio.to_thread(path.write_text, payload, encoding="utf-8")
            self.bookmark_feedback.emit(
                log_line("Exported", f"{len(favourites)} bookmarks to '{path.name}'", fmt)
            )
        except Exception as exc:  # honest failure line; never a silent stall
            self.bookmark_feedback.emit(log_line("Failed", "bookmark export", str(exc)))

    def import_anki_notes(self, path_str: str, fallback_label: str = "") -> None:
        self._schedule_coro(self._run_import_anki_notes(Path(path_str), fallback_label))

    async def _run_import_anki_notes(self, path: Path, fallback_label: str = "") -> None:
        if self._app_state is None:
            self.bookmark_feedback.emit(
                log_line("Unavailable", "bookmark import", "no user-state storage")
            )
            return
        try:
            text = await asyncio.to_thread(path.read_text, encoding="utf-8")
            rows = parse_anki_notes(text)
        except (OSError, AnkiNotesImportError) as exc:
            self.bookmark_feedback.emit(log_line("Failed", "bookmark import", str(exc)))
            return
        no_deck_info = not any(segments for _, _, segments in rows)
        rows = tuple(
            (headword, note, resolve_deck_segments(segments, fallback_label))
            for headword, note, segments in rows
        )
        await self._apply_import_rows(rows, path.name, no_deck_info=no_deck_info)

    async def _apply_import_rows(
        self,
        rows: tuple[tuple[str, str | None, tuple[str, ...]], ...],
        source_name: str,
        *,
        no_deck_info: bool = False,
    ) -> None:
        if self._app_state is None:  # callers gate; defensive for direct use
            return
        imported = skipped = 0
        for headword, note, segments in rows:
            try:
                label_id = await ensure_label_chain(self._app_state, segments)
                await self._app_state.add_favourite(
                    headword, Language.EN, note=note, label_id=label_id
                )
                imported += 1
            except Exception:  # duplicate headword or invalid label name: skip honestly
                skipped += 1
        details: list[str] = []
        if no_deck_info:
            details.append("no deck info in file")
        if skipped:
            details.append(f"{skipped} skipped as duplicates/invalid")
        self.bookmark_feedback.emit(
            log_line(
                "Imported",
                f"{imported} bookmarks from '{source_name}'",
                "; ".join(details),
            )
        )
        # Already on the worker loop: refresh so the Bookmark tab shows the new
        # labels/items immediately (user report 2026-12-28: "imported 451 …
        # nothing shown up" — the apkg path never refreshed at all).
        await self._refresh_app_state()

    def import_anki_apkg(self, path_str: str) -> None:
        self._schedule_coro(self._run_import_anki_apkg(Path(path_str)))

    async def _run_import_anki_apkg(self, path: Path) -> None:
        if self._app_state is None:
            self.bookmark_feedback.emit(
                log_line("Unavailable", "bookmark import", "no user-state storage")
            )
            return
        try:
            notes = await asyncio.to_thread(read_apkg, path)
        except (OSError, ApkgError) as exc:
            self.bookmark_feedback.emit(log_line("Failed", "apkg import", str(exc)))
            return
        rows = tuple(
            (note.headword, html_to_plain(note.back_html), note.deck_segments) for note in notes
        )
        no_deck_info = not any(segments for _, _, segments in rows)
        await self._apply_import_rows(rows, path.name, no_deck_info=no_deck_info)

    def export_apkg(self, path_str: str) -> None:
        self._schedule_coro(self._run_export_apkg(Path(path_str)))

    async def _run_export_apkg(self, path: Path) -> None:
        if self._app_state is None:
            self.bookmark_feedback.emit(
                log_line("Unavailable", "bookmark export", "no user-state storage")
            )
            return
        try:
            favourites = await self._app_state.list_favourites()
            labels = await self._app_state.list_labels()
            rows = tuple(
                ApkgExportRow(
                    headword=item.headword,
                    back_html=render_note_back(
                        LookupResult.model_validate_json(item.result_json)
                        if item.result_json
                        else None,
                        item.note,
                    ),
                    deck_segments=label_chain(labels, item.label_id),
                )
                for item in favourites
            )
            payload = await asyncio.to_thread(write_apkg, rows)
            await asyncio.to_thread(path.write_bytes, payload)
            self.bookmark_feedback.emit(
                log_line("Exported", f"{len(rows)} bookmarks to '{path.name}'", "apkg")
            )
        except Exception as exc:  # honest failure line; never a silent stall
            self.bookmark_feedback.emit(log_line("Failed", "bookmark export", str(exc)))

    def request_examples(self, headword: str) -> None:
        """Kick off background example generation after a dictionary hit."""
        self._schedule_coro(self._run_examples(headword))

    async def _run_examples(self, headword: str) -> None:
        examples = await self._coordinator.generate_examples(headword)
        self.examples_ready.emit(headword, examples)

    def load_favourite_detail(self, headword: str, language_value: str) -> None:
        """Fetch lexical detail for an expanded favourites row (lazy, cached UI-side)."""
        self._schedule_coro(self._load_favourite_detail(headword, language_value))

    def remove_favourite(self, headword: str, language: Language) -> None:
        self._schedule_coro(self._remove_favourite(headword, language))

    def close(self) -> None:
        """Stop the worker loop and join the thread. Idempotent."""
        loop = self._thread.loop
        if loop is not None and loop.is_running():
            if self._on_close is not None:
                hook = self._on_close
                loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(_graceful_shutdown(loop, hook))
                )
            else:
                loop.call_soon_threadsafe(_shutdown_loop, loop)
        self._thread.wait()

    # -- worker-loop internals -------------------------------------------------

    async def _refresh_model_status(self) -> None:
        management = self._model_management
        if management is None:
            return
        status = await asyncio.to_thread(management.status)
        self.model_status_updated.emit(status)

    async def _verify_model(self) -> None:
        management = self._model_management
        if management is None:
            return
        try:
            ok = await management.verify()
        except OSError as exc:
            # Status first (restores buttons/progress), terminal message last —
            # the label must END on the explicit result, never be overwritten
            # by a state refresh afterwards.
            await self._refresh_model_status()
            self.model_operation_failed.emit(f"verification failed: {exc}")
            return
        await self._refresh_model_status()
        if ok:
            self.model_operation_result.emit(
                "Integrity verified ✓ — artifact matches its pinned SHA-256."
            )
        else:
            self.model_operation_failed.emit(
                "integrity check FAILED — the artifact does not match its pinned "
                "checksum; use Download / repair to replace it"
            )

    async def _download_model(self) -> None:
        management = self._model_management
        if management is None or self._downloading:
            return
        self._downloading = True
        cancel_event = asyncio.Event()
        self._download_cancel = cancel_event

        async def _on_progress(done: int, total: int) -> None:
            self.download_progress.emit(done, total)

        outcome: str | None = None
        try:
            await management.download(on_progress=_on_progress, cancel_event=cancel_event)
            if cancel_event.is_set():
                outcome = "Download cancelled."
            else:
                outcome = "Download complete — model verified and ready ✓"
        except ModelDownloadError as exc:
            # User-initiated cancellation is not an error state (§10 responsive UI).
            if cancel_event.is_set():
                outcome = "Download cancelled."
            else:
                self.model_operation_failed.emit(f"download failed: {exc}")
        except ModelVerificationError as exc:
            self.model_operation_failed.emit(str(exc))
        finally:
            self._downloading = False
            self._download_cancel = None
        await self._refresh_model_status()
        if outcome is not None:
            # Terminal message AFTER the status refresh so it survives (ordering
            # rule from _verify_model; queued emissions preserve order).
            self.model_operation_result.emit(outcome)

    def _cancel_download(self) -> None:
        """Worker-loop side of cancel_download(): set the cancellation event."""
        if self._download_cancel is not None:
            self._download_cancel.set()

    def _schedule(self, fn: object, *args: object) -> None:
        loop = self._thread.loop
        if loop is None or not loop.is_running():
            raise RuntimeError("worker is not running")
        loop.call_soon_threadsafe(fn, *args)  # type: ignore[arg-type]

    def _schedule_coro(self, coro: Coroutine[None, None, None]) -> None:
        """Schedule a coroutine as a task on the worker loop."""
        loop = self._thread.loop
        if loop is None or not loop.is_running():
            coro.close()  # avoid "never awaited" warnings during shutdown
            raise RuntimeError("worker is not running")
        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(coro))

    def _dispatch(self, request: LookupRequest) -> None:
        self._current_request_id = request.request_id
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = asyncio.create_task(self._run(request))

    def _cancel_current(self) -> None:
        self._current_request_id = -1
        if self._task is not None and not self._task.done():
            self._task.cancel()

    async def _run(self, request: LookupRequest) -> None:
        try:
            result = await self._coordinator.lookup(
                request.query,
                source_language=request.source_language,
                target_language=request.target_language,
            )
        except asyncio.CancelledError:
            # Superseded or cancelled: emit nothing (stale-result rule).
            raise
        except Exception as exc:  # operational failure → honest UI message
            self.failed.emit(request.request_id, str(exc))
            return
        self.result_ready.emit(request.request_id, result)

    def _dispatch_translation(self, request: TranslateRequest) -> None:
        self._current_translation_request_id = request.request_id
        if self._translation_task is not None and not self._translation_task.done():
            self._translation_task.cancel()
        self._translation_task = asyncio.create_task(self._run_translation(request))

    def _cancel_current_translation(self) -> None:
        self._current_translation_request_id = -1
        if self._translation_task is not None and not self._translation_task.done():
            self._translation_task.cancel()

    async def _run_translation(self, request: TranslateRequest) -> None:
        assert self._translation is not None  # wired by the window when needed
        try:
            result = await self._translation.translate(
                request.text,
                source_language=request.source_language,
                target_language=request.target_language,
            )
        except asyncio.CancelledError:
            raise  # superseded or cancelled: emit nothing (stale-result rule)
        except Exception as exc:
            self.failed.emit(request.request_id, str(exc))
            return
        self.translation_ready.emit(request.request_id, result)

    def _dispatch_rewrite(self, request: RewriteRequest) -> None:
        self._current_rewrite_request_id = request.request_id
        if self._rewrite_task is not None and not self._rewrite_task.done():
            self._rewrite_task.cancel()
        self._rewrite_task = asyncio.create_task(self._run_rewrite(request))

    def _cancel_current_rewrite(self) -> None:
        self._current_rewrite_request_id = -1
        if self._rewrite_task is not None and not self._rewrite_task.done():
            self._rewrite_task.cancel()

    async def _run_rewrite(self, request: RewriteRequest) -> None:
        assert self._rewrite is not None  # wired by the window when needed

        # Throttled delta emission (amendment 2026-12-27d): per-token signals
        # would flood the Qt event loop; batch into ~0.12 s windows instead.
        pending: list[str] = []
        scheduled = {"v": False}

        def _flush() -> None:
            scheduled["v"] = False
            if not pending:
                return
            batch = "".join(pending)
            pending.clear()
            self.reasoning_delta.emit(batch)

        def emit_delta(delta: str) -> None:
            pending.append(delta)
            if not scheduled["v"]:
                scheduled["v"] = True
                asyncio.get_running_loop().call_later(0.12, _flush)

        try:
            result = await self._rewrite.rewrite(
                request.text, tone=request.tone, on_reasoning_delta=emit_delta
            )
        except asyncio.CancelledError:
            raise  # superseded or cancelled: emit nothing (stale-result rule)
        except Exception as exc:
            self.failed.emit(request.request_id, str(exc))
            return
        _flush()  # deliver any tail deltas before the terminal result
        self.rewrite_ready.emit(request.request_id, result)
        if self._app_state is not None:
            # Keep the history list fresh immediately after a recorded rewrite
            # (ordered under the app-state lock — bridge rule).
            self._schedule_coro(self._refresh_app_state())

    async def _delete_rewrite_item(self, item_id: int) -> None:
        if self._app_state is None:
            return  # demo/storage-less mode: nothing to mutate
        async with self._app_state_lock:
            await self._app_state.delete_rewrite_item(item_id)
            self.rewrite_history_updated.emit(await self._app_state.list_rewrites())

    async def _clear_rewrites(self) -> None:
        if self._app_state is None:
            return
        async with self._app_state_lock:
            await self._app_state.clear_rewrites()
            self.rewrite_history_updated.emit(())

    # -- app-state coroutines ----------------------------------------------------

    async def _refresh_app_state(self) -> None:
        async with self._app_state_lock:
            await self._refresh_app_state_locked()

    async def _refresh_app_state_locked(self) -> None:
        if self._app_state is None:
            self.settings_updated.emit(True)
            self.history_updated.emit(())
            self.rewrite_history_updated.emit(())
            self.favourites_updated.emit(FavouritesState())
            self.remote_settings_updated.emit(RemoteBackendState(available=False))
            self.theme_updated.emit("system")
            return
        enabled = await self._app_state.history_enabled()
        # Per-tab panels filter client-side over the whole capped log (ADR-0003).
        items = await self._app_state.list_history(limit=400)
        rewrites = await self._app_state.list_rewrites()
        favourites = await self._favourites_state_locked()
        self.settings_updated.emit(enabled)
        self.retrieval_updated.emit(
            self._retrieval_policy.enabled if self._retrieval_policy is not None else False
        )
        self.history_updated.emit(items)
        # Emitted under the same lock in scheduling order (bridge rule):
        # rewrite history never overwrites a later refresh with stale rows.
        self.rewrite_history_updated.emit(rewrites)
        self.favourites_updated.emit(favourites)
        self.remote_settings_updated.emit(await self._remote_state_locked())
        theme = await self._app_state.get_setting("theme", "system") or "system"
        self.theme_updated.emit(theme if theme in _THEME_MODES else "system")

    async def _delete_history_item(self, item_id: int) -> None:
        async with self._app_state_lock:
            await self._delete_history_item_locked(item_id)

    async def _delete_history_item_locked(self, item_id: int) -> None:
        if self._app_state is not None:
            await self._app_state.delete_history_item(item_id)
        self.history_updated.emit(await self._list_or_empty())

    async def _clear_history(self, kind: str | None) -> None:
        async with self._app_state_lock:
            removed = 0
            if self._app_state is not None:
                removed = len(await self._app_state.list_history())
            await self._clear_history_locked(kind)
            if self._app_state is not None:
                self.bookmark_feedback.emit(log_line("Cleared", "history", f"{removed} items"))

    async def _clear_history_locked(self, kind: str | None) -> None:
        if self._app_state is not None:
            await self._app_state.clear_history(kind)
        self.history_updated.emit(await self._list_or_empty())

    async def _set_history_enabled(self, enabled: bool) -> None:
        async with self._app_state_lock:
            await self._set_history_enabled_locked(enabled)

    async def _set_history_enabled_locked(self, enabled: bool) -> None:
        if self._app_state is not None:
            await self._app_state.set_setting("history_enabled", "1" if enabled else "0")
        self.settings_updated.emit(enabled)

    async def _set_retrieval_enabled(self, enabled: bool) -> None:
        async with self._app_state_lock:
            await self._set_retrieval_enabled_locked(enabled)

    async def _set_retrieval_enabled_locked(self, enabled: bool) -> None:
        # Persist BEFORE flipping the in-memory flag: observers of the policy
        # (tests, coordinator reads on this loop) must never see consent as
        # active while the write is still uncommitted — and a failed write
        # leaves memory and storage consistent.
        if self._app_state is not None:
            await self._app_state.set_setting("retrieval_enabled", "1" if enabled else "0")
        if self._retrieval_policy is not None:
            # Worker-loop mutation only — the coordinator reads this flag on
            # the same loop (bridge rule; no cross-thread mutable state).
            self._retrieval_policy.enabled = enabled
        self.retrieval_updated.emit(enabled)

    # -- AI backend coroutines (ADR-0001) ----------------------------------------

    async def _set_ai_backend(self, backend: str) -> None:
        async with self._app_state_lock:
            if self._app_state is not None and backend in _AI_BACKENDS:
                await self._app_state.set_setting("ai_backend", backend)
            self.remote_settings_updated.emit(await self._remote_state_locked())

    async def _save_remote_config(self, provider_type: str, base_url: str, model: str) -> None:
        async with self._app_state_lock:
            if self._app_state is not None and provider_type in (OPENAI_COMPAT, ANTHROPIC):
                await self._app_state.set_setting("remote_provider_type", provider_type)
                await self._app_state.set_setting("remote_base_url", base_url.strip())
                await self._app_state.set_setting("remote_model", model.strip())
            self.remote_settings_updated.emit(await self._remote_state_locked())

    async def _save_api_key(self, provider_type: str, key: str) -> None:
        async with self._app_state_lock:
            if self._keystore is not None and key.strip():
                await asyncio.to_thread(
                    self._keystore.store, api_key_name(provider_type), key.strip()
                )
            self.remote_settings_updated.emit(await self._remote_state_locked())

    async def _forget_api_key(self, provider_type: str) -> None:
        async with self._app_state_lock:
            if self._keystore is not None:
                await asyncio.to_thread(self._keystore.delete, api_key_name(provider_type))
            self.remote_settings_updated.emit(await self._remote_state_locked())

    async def _set_theme(self, mode: str) -> None:
        async with self._app_state_lock:
            if self._app_state is not None and mode in _THEME_MODES:
                await self._app_state.set_setting("theme", mode)
            # Invalid modes degrade to the safe default rather than sticking.
            self.theme_updated.emit(mode if mode in _THEME_MODES else "system")

    async def _remote_state_locked(self) -> RemoteBackendState:
        """Read persisted backend state; keystore file I/O hops to a thread."""
        if self._app_state is None:
            return RemoteBackendState(available=False)
        backend = await self._app_state.get_setting("ai_backend", "local") or "local"
        provider_type = (
            await self._app_state.get_setting("remote_provider_type", OPENAI_COMPAT)
            or OPENAI_COMPAT
        )
        base_url = await self._app_state.get_setting("remote_base_url", "") or ""
        model = await self._app_state.get_setting("remote_model", "") or ""
        has_openai = False
        has_anthropic = False
        if self._keystore is not None:
            has_openai = (
                await asyncio.to_thread(self._keystore.get, api_key_name(OPENAI_COMPAT)) is not None
            )
            has_anthropic = (
                await asyncio.to_thread(self._keystore.get, api_key_name(ANTHROPIC)) is not None
            )
        return RemoteBackendState(
            available=True,
            backend=backend,
            provider_type=provider_type,
            base_url=base_url,
            model=model,
            has_openai_key=has_openai,
            has_anthropic_key=has_anthropic,
        )

    async def _add_favourite(
        self,
        headword: str,
        language: Language,
        label_id: int | None,
        result_json: str | None,
    ) -> None:
        async with self._app_state_lock:
            await self._add_favourite_locked(headword, language, label_id, result_json)

    async def _add_favourite_locked(
        self,
        headword: str,
        language: Language,
        label_id: int | None,
        result_json: str | None,
    ) -> None:
        if self._app_state is not None:
            await self._app_state.add_favourite(
                headword, language, label_id=label_id, result_json=result_json
            )
        self.favourites_updated.emit(await self._favourites_state_locked())

    async def _load_favourite_detail(self, headword: str, language_value: str) -> None:
        if self._lexicon is None:
            self.favourite_details_ready.emit(headword, language_value, ())
            return
        try:
            language = Language(language_value)
        except ValueError:
            self.favourite_details_ready.emit(headword, language_value, ())
            return
        entries = await self._lexicon.lookup_exact(headword, language)
        if not entries and language is Language.EN:
            # Same lemma fallback chain as lookups (plan §7): inflected forms.
            lemma = await self._lexicon.lookup_lemma_for(headword, language)
            if lemma is not None:
                entries = await self._lexicon.lookup_exact(lemma, language)
        self.favourite_details_ready.emit(headword, language_value, tuple(entries))

    # -- favourite labels (ADR-0003) -------------------------------------------------

    async def _favourites_state_locked(self) -> FavouritesState:
        if self._app_state is None:
            return FavouritesState()
        labels = await self._app_state.list_labels()
        items = await self._app_state.list_favourites()
        return FavouritesState(labels=labels, items=items)

    def create_label(self, name: str, parent_id: int | None = None) -> None:
        self._schedule_coro(self._label_mutation(lambda state: state.create_label(name, parent_id)))

    def rename_label(self, label_id: int, name: str) -> None:
        self._schedule_coro(self._label_mutation(lambda state: state.rename_label(label_id, name)))

    def delete_label(self, label_id: int) -> None:
        self._schedule_coro(self._label_mutation(lambda state: state.delete_label(label_id)))

    def set_favourite_label(self, favourite_id: int, label_id: int | None) -> None:
        self._schedule_coro(
            self._label_mutation(lambda state: state.set_favourite_label(favourite_id, label_id))
        )

    async def _label_mutation(
        self, mutate: Callable[[AppStateRepository], Awaitable[object]]
    ) -> None:
        """Run one label/favourite mutation under the app-state lock and re-emit
        the atomic snapshot; validation errors surface as a signal, never a crash.
        The repository is passed in so the lambda never closes over a nullable."""
        async with self._app_state_lock:
            if self._app_state is None:
                return
            try:
                await mutate(self._app_state)
            except Exception as exc:  # never an unretrieved task exception
                self.favourites_error.emit(f"Label operation failed: {exc}")
                return
            self.favourites_updated.emit(await self._favourites_state_locked())

    async def _remove_favourite(self, headword: str, language: Language) -> None:
        async with self._app_state_lock:
            await self._remove_favourite_locked(headword, language)

    async def _remove_favourite_locked(self, headword: str, language: Language) -> None:
        if self._app_state is not None:
            await self._app_state.remove_favourite(headword, language)
        self.favourites_updated.emit(await self._favourites_state_locked())

    async def _list_or_empty(self) -> tuple[HistoryItem, ...]:
        if self._app_state is None:
            return ()
        return await self._app_state.list_history(limit=400)
