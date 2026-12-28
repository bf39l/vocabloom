# Tests drive _idle_tick as a documented seam; narrow exception per decisions.md.
# pyright: reportPrivateUsage=false
"""Unit tests for the managed llama-server lifecycle (plan §10).

Every case injects fake spawn/probe/clock seams: no binary is launched, no
socket or port is bound in CI. Coverage spans all state transitions
(UNINSTALLED/READY/STARTING/RUNNING/STOPPING/ERROR), crash detection and
recovery, idle unload, concurrency single-flight, secret hygiene (key never
in argv; 0600 key file) and orphan recovery (stale socket cleanup).
"""

from __future__ import annotations

import asyncio
import stat
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from vocabloom.domain.errors import InferenceUnavailableError
from vocabloom.infrastructure.runtime.server_manager import (
    ProbeFn,
    ServerManager,
    ServerProfile,
    ServerState,
)

# -- fakes --------------------------------------------------------------------


class FakeProcess:
    """Stand-in for asyncio.subprocess.Process with scripted behaviour."""

    def __init__(self) -> None:
        self._returncode: int | None = None
        self.terminate_calls = 0

    @property
    def returncode(self) -> int | None:
        return self._returncode

    def crash(self, code: int = 134) -> None:
        self._returncode = code

    def terminate(self) -> None:
        self.terminate_calls += 1
        if self._returncode is None:
            self._returncode = 0

    async def wait(self) -> int:
        for _ in range(100):  # bounded; terminate() always sets a code first
            if self._returncode is not None:
                return self._returncode
            await asyncio.sleep(0.01)
        raise AssertionError("process never terminated")


class SpawnRecorder:
    """Injectable spawn seam recording argv and handing out FakeProcesses."""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.calls: list[tuple[list[str], Path]] = []
        self.procs: list[FakeProcess] = []
        self._error = error

    async def __call__(self, args: Sequence[str], log_path: Path) -> FakeProcess:
        if self._error is not None:
            raise self._error
        proc = FakeProcess()
        self.calls.append((list(args), Path(log_path)))
        self.procs.append(proc)
        return proc


class ProbeScript:
    """Injectable health probe returning queued results (last one repeats)."""

    def __init__(self, results: list[bool]) -> None:
        self._results = results or [True]
        self.calls = 0

    async def __call__(self, path: Path) -> bool:
        index = min(self.calls, len(self._results) - 1)
        self.calls += 1
        return self._results[index]


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, delta: float) -> None:
        self.t += delta


# -- fixtures / helpers ---------------------------------------------------------


def make_profile(tmp_path: Path, *, installed: bool = True) -> ServerProfile:
    binary = tmp_path / "llama-server"
    model = tmp_path / "model.gguf"
    if installed:
        binary.touch()
        model.touch()
    return ServerProfile(profile_id="test-profile", binary_path=binary, model_path=model)


def make_manager(
    tmp_path: Path,
    *,
    installed: bool = True,
    spawn: SpawnRecorder | None = None,
    probe: ProbeFn | None = None,
    clock: Callable[[], float] | None = None,
    idle_timeout: float = 300.0,
    start_timeout: float = 60.0,
) -> tuple[ServerManager, SpawnRecorder]:
    recorder = spawn if spawn is not None else SpawnRecorder()
    manager = ServerManager(
        make_profile(tmp_path, installed=installed),
        socket_path=tmp_path / "test.sock",
        idle_timeout=idle_timeout,
        start_timeout=start_timeout,
        probe_interval=0.01,  # keep tests fast; production default is 0.5s
        spawn=recorder,
        probe=probe if probe is not None else ProbeScript([True]),
        clock=clock if clock is not None else FakeClock(),
    )
    return manager, recorder


# -- state machine ---------------------------------------------------------------


async def test_uninstalled_profile_is_honest(tmp_path: Path) -> None:
    manager, recorder = make_manager(tmp_path, installed=False)
    assert manager.state is ServerState.UNINSTALLED
    with pytest.raises(InferenceUnavailableError, match="not installed"):
        await manager.ensure_running()
    assert recorder.calls == []  # nothing spawned


@pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits are not enforced on Windows"
)
async def test_happy_path_reaches_running_with_secret_hygiene(tmp_path: Path) -> None:
    clock = FakeClock()
    manager, recorder = make_manager(tmp_path, clock=clock)
    assert manager.state is ServerState.READY

    await manager.ensure_running()

    assert manager.state is ServerState.RUNNING
    assert len(recorder.calls) == 1
    args, _log = recorder.calls[0]
    # Fixed argv: model, UDS host (no TCP port), context, Metal layers, jinja.
    assert "-m" in args
    assert "--host" in args
    assert str(manager.socket_path) in args
    assert "--jinja" in args
    assert not any(a.isdigit() and int(a) > 1024 for a in args if a.startswith("--port"))

    # API key: generated, never on the command line (ps visibility), stored
    # owner-only.
    assert manager.api_key is not None
    assert len(manager.api_key) >= 32
    assert all(manager.api_key not in arg for arg in args)
    key_file = Path(args[args.index("--api-key-file") + 1])
    assert key_file.is_file()
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600


async def test_stale_socket_is_unlinked_before_spawn(tmp_path: Path) -> None:
    manager, _recorder = make_manager(tmp_path)
    manager.socket_path.write_text("stale")  # orphan from a crashed run
    await manager.ensure_running()
    assert manager.state is ServerState.RUNNING
    # The fake spawn does not rebind; the unlink must have happened pre-spawn.
    assert not manager.socket_path.exists()


async def test_early_exit_during_startup_is_error(tmp_path: Path) -> None:
    recorder = SpawnRecorder()

    async def spawn_and_crash(args: Sequence[str], log_path: Path) -> FakeProcess:
        proc = await recorder(args, log_path)
        proc.crash(1)  # dies before the first health probe
        return proc

    manager = ServerManager(
        make_profile(tmp_path),
        socket_path=tmp_path / "test.sock",
        spawn=spawn_and_crash,
        probe=ProbeScript([False]),
        clock=FakeClock(),
        probe_interval=0.01,
    )
    with pytest.raises(InferenceUnavailableError, match="exited during startup"):
        await manager.ensure_running()
    assert manager.state is ServerState.ERROR
    assert manager.last_error is not None
    assert "code 1" in manager.last_error
    # Cleanup: no socket/key file left behind after a failed launch.
    assert not manager.socket_path.exists()
    assert manager.api_key is None


async def test_start_timeout_is_error(tmp_path: Path) -> None:
    clock = FakeClock()

    async def slow_probe(path: Path) -> bool:
        clock.advance(30.0)  # each probe burns half the 60s budget
        return False

    manager, recorder = make_manager(tmp_path, probe=slow_probe, clock=clock, start_timeout=60.0)
    with pytest.raises(InferenceUnavailableError, match="not healthy within"):
        await manager.ensure_running()
    assert manager.state is ServerState.ERROR
    assert len(recorder.calls) == 1
    # The timed-out process was terminated and cleaned up.
    assert recorder.procs[0].terminate_calls == 1


async def test_spawn_failure_is_honest_error(tmp_path: Path) -> None:
    boom = SpawnRecorder(error=OSError("no such file"))
    manager, _recorder = make_manager(tmp_path, spawn=boom)
    with pytest.raises(InferenceUnavailableError, match="failed to spawn"):
        await manager.ensure_running()
    assert manager.state is ServerState.ERROR
    assert manager.api_key is None  # key file cleaned up


# -- crash detection and recovery -------------------------------------------------


async def test_crash_while_running_detected_on_next_use(tmp_path: Path) -> None:
    manager, recorder = make_manager(tmp_path)
    await manager.ensure_running()
    recorder.procs[0].crash(134)

    with pytest.raises(InferenceUnavailableError, match="crashed"):
        await manager.ensure_running()
    assert manager.state is ServerState.ERROR
    assert len(recorder.calls) == 1  # detection does not respawn


async def test_error_state_blocks_until_explicit_retry(tmp_path: Path) -> None:
    manager, recorder = make_manager(tmp_path)
    await manager.ensure_running()
    first_key = manager.api_key
    recorder.procs[0].crash(134)

    # First use after the crash detects it (state RUNNING → ERROR).
    with pytest.raises(InferenceUnavailableError, match="crashed"):
        await manager.ensure_running()
    assert manager.state is ServerState.ERROR
    assert len(recorder.calls) == 1  # detection does not respawn

    # Subsequent uses are blocked until an explicit retry — no thrash loop.
    with pytest.raises(InferenceUnavailableError, match="call retry"):
        await manager.ensure_running()
    assert len(recorder.calls) == 1

    await manager.retry()
    assert manager.state is ServerState.RUNNING
    assert len(recorder.calls) == 2
    # Per-launch credential rotates on restart.
    assert manager.api_key is not None
    assert manager.api_key != first_key


async def test_retry_is_noop_when_not_in_error(tmp_path: Path) -> None:
    manager, recorder = make_manager(tmp_path)
    await manager.retry()  # READY → nothing happens
    assert recorder.calls == []
    await manager.ensure_running()
    await manager.retry()  # RUNNING → nothing happens
    assert len(recorder.calls) == 1


# -- shutdown and idle unload ------------------------------------------------------


async def test_shutdown_stops_only_the_owned_process(tmp_path: Path) -> None:
    manager, recorder = make_manager(tmp_path)
    await manager.ensure_running()
    proc = recorder.procs[0]

    await manager.shutdown()

    assert proc.terminate_calls == 1
    assert manager.state is ServerState.READY
    assert manager.api_key is None
    assert not manager.socket_path.exists()

    await manager.shutdown()  # idempotent
    assert proc.terminate_calls == 1


async def test_idle_tick_stops_expired_server(tmp_path: Path) -> None:
    clock = FakeClock()
    manager, _recorder = make_manager(tmp_path, clock=clock, idle_timeout=300.0)
    await manager.ensure_running()

    assert await manager._idle_tick() is False  # used recently (t == last_used)
    clock.advance(301.0)
    assert await manager._idle_tick() is True
    assert manager.state is ServerState.READY


async def test_ensure_running_refreshes_idle_tracking(tmp_path: Path) -> None:
    clock = FakeClock()
    manager, _recorder = make_manager(tmp_path, clock=clock, idle_timeout=300.0)
    await manager.ensure_running()  # last_used = t0

    clock.advance(200.0)
    await manager.ensure_running()  # refresh → last_used = t0+200
    assert await manager._idle_tick() is False  # zero time since the refresh

    clock.advance(150.0)  # 350s since start but 150s since last use
    assert await manager._idle_tick() is False
    clock.advance(200.0)  # now 350s past last use > 300 timeout
    assert await manager._idle_tick() is True


async def test_idle_monitor_task_unloads_server(tmp_path: Path) -> None:
    # Real clock with tiny timeouts; the monitor task must stop an idle server.
    manager, _recorder = make_manager(
        tmp_path,
        idle_timeout=0.05,
        probe=ProbeScript([True]),
        clock=time.monotonic,  # frozen FakeClock would never expire
    )
    await manager.ensure_running()
    manager.start_idle_monitor(interval=0.02)
    try:
        for _ in range(50):
            if manager.state is ServerState.READY:
                break
            await asyncio.sleep(0.02)
        assert manager.state is ServerState.READY  # unloaded while idle
    finally:
        await manager.stop_idle_monitor()


async def test_concurrent_ensure_running_spawns_once(tmp_path: Path) -> None:
    manager, recorder = make_manager(tmp_path)
    await asyncio.gather(manager.ensure_running(), manager.ensure_running())
    assert len(recorder.calls) == 1
    assert manager.state is ServerState.RUNNING
