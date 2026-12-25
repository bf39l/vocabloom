"""Async worker bridge: dedicated event loop thread with typed requests (plan §11).

Design rules encoded here:

- One dedicated QThread owns one asyncio loop; the coordinator runs there.
- All mutable worker state lives on that loop, so no locks are needed — the UI
  thread only schedules work via ``call_soon_threadsafe``.
- Superseded requests are cancelled and their results discarded by request ID;
  stale results are never emitted (plan §11).
- Qt widgets are never touched from the worker thread: signals cross threads
  through Qt's queued connections.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, QThread, Signal

from ai_dictionary.application.lookup import LookupCoordinator
from ai_dictionary.domain.enums import Language


@dataclass(frozen=True, slots=True)
class LookupRequest:
    """Typed request handed from the UI thread to the worker loop."""

    request_id: int
    query: str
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
    """Bridges UI-thread lookup requests to the dedicated async worker loop."""

    #: (request_id, LookupResult) — emitted only for the current request.
    result_ready = Signal(int, object)
    #: (request_id, human-readable message) for operational failures.
    failed = Signal(int, str)

    def __init__(
        self,
        coordinator: LookupCoordinator,
        *,
        on_close: Callable[[], Awaitable[None]] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._coordinator = coordinator
        #: Optional app-owned cleanup coroutine run on the worker loop at close.
        self._on_close = on_close
        self._thread = _LoopThread(self)
        # Touched only from the worker loop (see module docstring).
        self._current_request_id = -1
        self._task: asyncio.Task[None] | None = None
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

    def _schedule(self, fn: object, *args: object) -> None:
        loop = self._thread.loop
        if loop is None or not loop.is_running():
            raise RuntimeError("worker is not running")
        loop.call_soon_threadsafe(fn, *args)  # type: ignore[arg-type]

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
        except Exception as exc:
            # Boundary rule: an operational failure must not kill the worker
            # loop; report it through the failed signal instead.
            if request.request_id == self._current_request_id:
                self.failed.emit(request.request_id, str(exc))
            return
        else:
            if request.request_id == self._current_request_id:
                self.result_ready.emit(request.request_id, result)
