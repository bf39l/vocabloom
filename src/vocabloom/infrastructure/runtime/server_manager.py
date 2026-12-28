"""Managed llama-server lifecycle (plan §10).

State machine: UNINSTALLED / DOWNLOADING (reserved for the M3 first-run
downloader) / READY / STARTING / RUNNING / STOPPING / ERROR.

The sidecar serves on a UNIX domain socket — no TCP port is bound; filesystem
permissions gate access, and a per-launch random API key (delivered via a 0600
key file, never argv where ``ps`` could see it) adds defence in depth. The
pinned b13698 was validated end-to-end over UDS on 2026-12-25: health check,
HTTP 401 without the key, and generation with ``enable_thinking=False``.

All mutable state lives on the caller's event loop (worker bridge pattern —
see .memory/decisions.md). Process spawn and health probe are injectable so
unit tests cover every transition without launching binaries or binding
sockets; CI never touches a real server.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol

import httpx

from vocabloom.domain.errors import InferenceUnavailableError
from vocabloom.infrastructure.runtime.manifest import bundle_profile


class ServerState(StrEnum):
    """Lifecycle states (plan §10)."""

    UNINSTALLED = "uninstalled"
    DOWNLOADING = "downloading"  # reserved for the M3 first-run downloader
    READY = "ready"  # artifacts present, no process running
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ServerProfile:
    """A pinned runtime + model pair (official artifacts only)."""

    profile_id: str
    binary_path: Path
    model_path: Path
    ctx_size: int = 4096
    ngl_layers: int = 99
    chat_template_kwargs: dict[str, bool] = field(
        default_factory=lambda: {"enable_thinking": False}
    )

    @property
    def installed(self) -> bool:
        return self.binary_path.is_file() and self.model_path.is_file()


def default_profile(
    repo_root: Path | None = None,
    *,
    model_file: Path | None = None,
    binary_path: Path | None = None,
) -> ServerProfile:
    """Resolve the shipping server profile.

    Profile identity and chat-template flags come from the pinned manifest
    (M3): the confirmed release bundle is UD-Q3_K_XL (user decision
    2026-12-25). Paths default to the dev-checkout convention; packaged builds
    inject settings-resolved locations (user-data model, bundled runtime) so a
    downloaded-and-verified artifact is recognised outside a source tree.
    """
    root = repo_root if repo_root is not None else Path(__file__).resolve().parents[4]
    pinned = bundle_profile()
    exe = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    return ServerProfile(
        profile_id=pinned.profile_id,
        binary_path=(
            binary_path if binary_path is not None else root / "tools" / "llama-b13698" / exe
        ),
        model_path=(
            model_file
            if model_file is not None
            else root / "models" / pinned.profile_id / pinned.filename
        ),
        chat_template_kwargs=dict(pinned.chat_template_kwargs),
    )


#: POSIX-only identity for UID-scoped socket names; Windows stubs lack getuid,
#: so the alias is None there and default_socket_path fails loudly instead of
#: raising AttributeError deep inside a spawn path.
_get_uid: Callable[[], int] | None = getattr(os, "getuid", None)


def default_socket_path(profile_id: str) -> Path:
    """UID-scoped socket path in the system temp directory (POSIX UDS)."""
    if _get_uid is None:
        raise RuntimeError("POSIX user IDs are unavailable on this platform")
    return Path(tempfile.gettempdir()) / f"ai-dictionary-{_get_uid()}-{profile_id}.sock"


class _ProcessHandle(Protocol):
    """Minimal surface ServerManager needs from a spawned process."""

    @property
    def returncode(self) -> int | None: ...

    def terminate(self) -> None: ...

    async def wait(self) -> int: ...


#: Injectable seams — tests substitute fakes; production uses the defaults.
SpawnFn = Callable[[Sequence[str], Path], Awaitable[_ProcessHandle]]
ProbeFn = Callable[[Path], Awaitable[bool]]
ClockFn = Callable[[], float]


async def _default_spawn(args: Sequence[str], log_path: Path) -> _ProcessHandle:
    """Spawn llama-server with fixed argv (no shell interpolation — plan §10).

    The log file is dup'ed into the child at exec time; closing the parent's
    descriptor afterwards does not affect the child's writes. One log per
    launch, overwritten each start (bounded retention for M1).
    """
    # The fd is dup'ed into the child at exec time; closing the parent's
    # descriptor afterwards does not affect the child's writes.
    with open(log_path, "wb") as log_file:
        return await asyncio.create_subprocess_exec(
            *args, stdout=log_file, stderr=subprocess.STDOUT
        )


async def _default_probe(socket_path: Path) -> bool:
    """Health-check the sidecar over its UNIX domain socket."""
    transport = httpx.AsyncHTTPTransport(uds=str(socket_path))
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://llama-server.uds", timeout=5.0
        ) as client:
            response = await client.get("/health")
            return response.status_code == 200
    except httpx.HTTPError, OSError:
        return False


def _write_key_file(key: str) -> Path:
    """Persist the API key with owner-only permissions (mkstemp is 0600)."""
    fd, name = tempfile.mkstemp(prefix="ai-dict-key-", suffix=".txt")
    with os.fdopen(fd, "w") as handle:
        handle.write(key)
    return Path(name)


class ServerManager:
    """Owns exactly one app-spawned llama-server sidecar (plan §10).

    Only processes this manager spawned are ever stopped; a stale socket from
    a crashed run is unlinked before each bind (orphan recovery), and the key
    file is removed on every stop. ``ensure_running`` never auto-restarts from
    ERROR — crashes surface as actionable errors and ``retry()`` is explicit,
    avoiding restart thrash loops.
    """

    def __init__(
        self,
        profile: ServerProfile,
        *,
        socket_path: Path | None = None,
        idle_timeout: float = 300.0,
        start_timeout: float = 120.0,
        probe_interval: float = 0.5,
        spawn: SpawnFn | None = None,
        probe: ProbeFn | None = None,
        clock: ClockFn = time.monotonic,
    ) -> None:
        self._profile = profile
        self.socket_path = (
            socket_path if socket_path is not None else default_socket_path(profile.profile_id)
        )
        self._idle_timeout = idle_timeout
        self._start_timeout = start_timeout
        self._probe_interval = probe_interval
        self._spawn = spawn or _default_spawn
        self._probe = probe or _default_probe
        self._clock = clock
        self.state: ServerState = (
            ServerState.READY if profile.installed else ServerState.UNINSTALLED
        )
        #: Per-launch random credential; ``None`` when not running.
        self.api_key: str | None = None
        #: Actionable crash/launch detail for the UI (plan §10).
        self.last_error: str | None = None
        self._proc: _ProcessHandle | None = None
        self._lock = asyncio.Lock()
        self._last_used: float = 0.0
        self._key_file: Path | None = None
        self._idle_task: asyncio.Task[None] | None = None

    # -- public API -----------------------------------------------------------

    async def ensure_running(self) -> None:
        """Idempotently bring the sidecar up; refreshes idle tracking."""
        if self.state is ServerState.UNINSTALLED:
            raise InferenceUnavailableError(
                f"runtime not installed for profile {self._profile.profile_id!r}"
            )
        async with self._lock:
            if self.state is ServerState.RUNNING:
                # Detect a crash that happened while idle (no push channel).
                if self._proc is not None and self._proc.returncode is not None:
                    await self._record_crash_locked()
                    raise InferenceUnavailableError(self.last_error or "server crashed")
                self._last_used = self._clock()
                return
            if self.state is ServerState.ERROR:
                raise InferenceUnavailableError(
                    f"server in ERROR state: {self.last_error}; call retry() to restart"
                )
            await self._start_locked()

    async def retry(self) -> None:
        """Explicit user-initiated recovery from ERROR (no auto-restart)."""
        async with self._lock:
            if self.state is not ServerState.ERROR:
                return
            self.last_error = None
            await self._cleanup_locked()
            await self._start_locked()

    async def shutdown(self) -> None:
        """Graceful stop; only ever stops a process this manager spawned."""
        async with self._lock:
            if self.state is not ServerState.RUNNING or self._proc is None:
                return
            self.state = ServerState.STOPPING
            try:
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=10.0)
            except TimeoutError, OSError:
                pass  # best effort; stale-socket cleanup covers the rest
            finally:
                await self._cleanup_locked()
                self.state = ServerState.READY

    def start_idle_monitor(self, interval: float = 30.0) -> None:
        """Background task unloading an idle sidecar (plan §10: five minutes)."""
        if self._idle_task is not None and not self._idle_task.done():
            return
        self._idle_task = asyncio.create_task(self._idle_loop(interval))

    async def stop_idle_monitor(self) -> None:
        if self._idle_task is not None:
            self._idle_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._idle_task
            self._idle_task = None

    async def _idle_tick(self) -> bool:
        """One idle check; returns True if it stopped the server. Test seam."""
        if self.state is not ServerState.RUNNING:
            return False
        if self._clock() - self._last_used <= self._idle_timeout:
            return False
        await self.shutdown()
        return True

    async def _idle_loop(self, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await self._idle_tick()
            except Exception as exc:  # never let the monitor die silently
                self.last_error = f"idle monitor error: {exc}"

    # -- internals ------------------------------------------------------------

    def _build_args(self, api_key_file: Path) -> list[str]:
        """Fixed argv — no shell interpolation (plan §10). The key travels in
        a 0600 file referenced by path, never on the command line."""
        return [
            str(self._profile.binary_path),
            "-m",
            str(self._profile.model_path),
            "--host",
            str(self.socket_path),
            "-c",
            str(self._profile.ctx_size),
            "-ngl",
            str(self._profile.ngl_layers),
            "--jinja",  # GGUF chat template; required for chat_template_kwargs
            "--api-key-file",
            str(api_key_file),
        ]

    async def _start_locked(self) -> None:
        self.state = ServerState.STARTING
        api_key = secrets.token_urlsafe(32)
        self.api_key = api_key
        # Orphan recovery: a stale socket from a crashed run blocks bind.
        self.socket_path.unlink(missing_ok=True)
        key_file = _write_key_file(api_key)
        self._key_file = key_file
        log_path = self.socket_path.with_suffix(".log")
        try:
            self._proc = await self._spawn(self._build_args(key_file), log_path)
        except (OSError, ValueError) as exc:
            self.state = ServerState.ERROR
            self.last_error = f"failed to spawn llama-server: {exc}"
            await self._cleanup_locked()
            raise InferenceUnavailableError(self.last_error) from exc

        deadline = self._clock() + self._start_timeout
        while self._clock() < deadline:
            if self._proc.returncode is not None:
                self.state = ServerState.ERROR
                self.last_error = (
                    f"llama-server exited during startup "
                    f"(code {self._proc.returncode}); see {log_path}"
                )
                await self._cleanup_locked()
                raise InferenceUnavailableError(self.last_error)
            if await self._probe(self.socket_path):
                self.state = ServerState.RUNNING
                self._last_used = self._clock()
                return
            await asyncio.sleep(self._probe_interval)

        self.state = ServerState.ERROR
        self.last_error = f"llama-server not healthy within {self._start_timeout}s; see {log_path}"
        with contextlib.suppress(OSError):
            self._proc.terminate()
        await self._cleanup_locked()
        raise InferenceUnavailableError(self.last_error)

    async def _record_crash_locked(self) -> None:
        code = self._proc.returncode if self._proc is not None else None
        self.state = ServerState.ERROR
        self.last_error = f"llama-server crashed (exit {code})"
        await self._cleanup_locked()

    async def _cleanup_locked(self) -> None:
        self.socket_path.unlink(missing_ok=True)
        if self._key_file is not None:
            with contextlib.suppress(OSError):
                self._key_file.unlink(missing_ok=True)
            self._key_file = None
        self.api_key = None
        self._proc = None
