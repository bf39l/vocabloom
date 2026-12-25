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

from PySide6.QtCore import QObject, QThread, Signal

from ai_dictionary.application.lookup import LookupCoordinator
from ai_dictionary.application.retrieval import RetrievalPolicy
from ai_dictionary.application.translation import TranslationCoordinator
from ai_dictionary.domain.enums import Language
from ai_dictionary.domain.errors import ModelDownloadError, ModelVerificationError
from ai_dictionary.domain.models import FavouriteItem, HistoryItem
from ai_dictionary.infrastructure.runtime.model_management import ModelManagement
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository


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
    #: (request_id, human-readable message) for operational failures of either kind.
    failed = Signal(int, str)
    #: Fresh history list after any load/mutation (plan §12 storage rules).
    history_updated = Signal(object)
    #: Fresh favourites list after any mutation/load.
    favourites_updated = Signal(object)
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

    def __init__(
        self,
        coordinator: LookupCoordinator,
        *,
        translation: TranslationCoordinator | None = None,
        app_state: AppStateRepository | None = None,
        retrieval_policy: RetrievalPolicy | None = None,
        model_management: ModelManagement | None = None,
        on_close: Callable[[], Awaitable[None]] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._coordinator = coordinator
        self._translation = translation
        self._app_state = app_state
        #: §8 retrieval policy; mutated on the worker loop only (bridge rule).
        self._retrieval_policy = retrieval_policy
        #: §13 bundle-model management; None in demo/dictionary-only mode.
        self._model_management = model_management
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

    def add_favourite(self, headword: str, language: Language) -> None:
        self._schedule_coro(self._add_favourite(headword, language))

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
            self.model_operation_failed.emit(f"verification failed: {exc}")
            return
        if not ok:
            self.model_operation_failed.emit(
                "integrity check FAILED — the artifact does not match its pinned "
                "checksum; use Download / repair to replace it"
            )
        await self._refresh_model_status()

    async def _download_model(self) -> None:
        management = self._model_management
        if management is None or self._downloading:
            return
        self._downloading = True
        cancel_event = asyncio.Event()
        self._download_cancel = cancel_event

        async def _on_progress(done: int, total: int) -> None:
            self.download_progress.emit(done, total)

        try:
            await management.download(on_progress=_on_progress, cancel_event=cancel_event)
        except ModelDownloadError as exc:
            # User-initiated cancellation is not an error state (§10 responsive UI).
            if not cancel_event.is_set():
                self.model_operation_failed.emit(f"download failed: {exc}")
        except ModelVerificationError as exc:
            self.model_operation_failed.emit(str(exc))
        finally:
            self._downloading = False
            self._download_cancel = None
        await self._refresh_model_status()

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

    # -- app-state coroutines ----------------------------------------------------

    async def _refresh_app_state(self) -> None:
        async with self._app_state_lock:
            await self._refresh_app_state_locked()

    async def _refresh_app_state_locked(self) -> None:
        if self._app_state is None:
            self.settings_updated.emit(True)
            self.history_updated.emit(())
            self.favourites_updated.emit(())
            return
        enabled = await self._app_state.history_enabled()
        items = await self._app_state.list_history()
        favourites = await self._app_state.list_favourites()
        self.settings_updated.emit(enabled)
        self.retrieval_updated.emit(
            self._retrieval_policy.enabled if self._retrieval_policy is not None else False
        )
        self.history_updated.emit(items)
        self.favourites_updated.emit(favourites)

    async def _delete_history_item(self, item_id: int) -> None:
        async with self._app_state_lock:
            await self._delete_history_item_locked(item_id)

    async def _delete_history_item_locked(self, item_id: int) -> None:
        if self._app_state is not None:
            await self._app_state.delete_history_item(item_id)
        self.history_updated.emit(await self._list_or_empty())

    async def _clear_history(self, kind: str | None) -> None:
        async with self._app_state_lock:
            await self._clear_history_locked(kind)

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
        if self._retrieval_policy is not None:
            # Worker-loop mutation only — the coordinator reads this flag on
            # the same loop (bridge rule; no cross-thread mutable state).
            self._retrieval_policy.enabled = enabled
        if self._app_state is not None:
            await self._app_state.set_setting("retrieval_enabled", "1" if enabled else "0")
        self.retrieval_updated.emit(enabled)

    async def _add_favourite(self, headword: str, language: Language) -> None:
        async with self._app_state_lock:
            await self._add_favourite_locked(headword, language)

    async def _add_favourite_locked(self, headword: str, language: Language) -> None:
        if self._app_state is not None:
            await self._app_state.add_favourite(headword, language)
        self.favourites_updated.emit(await self._list_or_empty_favourites())

    async def _remove_favourite(self, headword: str, language: Language) -> None:
        async with self._app_state_lock:
            await self._remove_favourite_locked(headword, language)

    async def _remove_favourite_locked(self, headword: str, language: Language) -> None:
        if self._app_state is not None:
            await self._app_state.remove_favourite(headword, language)
        self.favourites_updated.emit(await self._list_or_empty_favourites())

    async def _list_or_empty(self) -> tuple[HistoryItem, ...]:
        if self._app_state is None:
            return ()
        return await self._app_state.list_history()

    async def _list_or_empty_favourites(self) -> tuple[FavouriteItem, ...]:
        if self._app_state is None:
            return ()
        return await self._app_state.list_favourites()
