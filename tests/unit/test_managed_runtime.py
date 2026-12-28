# Tests drive _idle_tick as a documented seam; narrow exception per decisions.md.
# pyright: reportPrivateUsage=false
"""Unit tests for the UDS transport and the managed provider (plan §10).

The "server" in these tests is a minimal in-process HTTP responder on an
AF_UNIX socket — no TCP port, no real binary. Coverage: endpoint validation,
end-to-end generation over UDS with auth + structured-output payload shape,
ManagedProvider lifecycle integration (start → idle unload → restart with
rotated credential), and honest degradation when nothing is installed.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

import pytest

from vocabloom.domain.errors import InferenceUnavailableError
from vocabloom.domain.models import GenerationRequest, ModelLookupDraft
from vocabloom.infrastructure.inference.provider import LlamaServerProvider
from vocabloom.infrastructure.runtime.managed_provider import ManagedProvider
from vocabloom.infrastructure.runtime.server_manager import (
    ServerManager,
    ServerProfile,
    ServerState,
)

_DRAFT_JSON = json.dumps(
    {
        "headword": "run",
        "senses": [{"meaning_zh": ["跑"], "definition_en": "to move quickly"}],
    }
)

_socket_counter = 0


def _new_socket_path() -> Path:
    """Unique socket path, short enough for macOS sun_path limits."""
    global _socket_counter
    _socket_counter += 1
    path = Path(tempfile.gettempdir()) / f"adk{os.getpid()}-{_socket_counter}.sock"
    path.unlink(missing_ok=True)
    return path


#: POSIX-only UDS bind used by the fake server below (Windows stubs lack it).
_start_unix_server = getattr(asyncio, "start_unix_server", None)


class FakeLlamaServer:
    """Minimal HTTP-over-UDS responder; records requests for assertions."""

    def __init__(self, sock_path: Path, *, content: str = _DRAFT_JSON) -> None:
        self._path = sock_path
        self._content = content
        self.requests: list[tuple[dict[str, str], bytes]] = []
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        # Mimic real server bind semantics: a stale file blocks the bind.
        self._path.unlink(missing_ok=True)
        if _start_unix_server is None:  # Windows stubs lack UDS; tests skip there
            raise RuntimeError("asyncio.start_unix_server unavailable")
        self._server = await _start_unix_server(self._handle, path=str(self._path))

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readline()  # request line
            headers: dict[str, str] = {}
            while True:
                line = await reader.readline()
                if line in (b"\r\n", b"\n", b""):
                    break
                name, _, value = line.decode("latin-1").partition(":")
                headers[name.strip().lower()] = value.strip()
            body = b""
            length = int(headers.get("content-length", "0"))
            while len(body) < length:
                chunk = await reader.read(length - len(body))
                if not chunk:
                    break
                body += chunk
            self.requests.append((headers, body))
            payload = json.dumps(
                {
                    "choices": [{"message": {"content": self._content}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 7},
                }
            ).encode()
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
                + payload
            )
            await writer.drain()
        except ConnectionResetError, BrokenPipeError:
            pass  # client hung up early; assertions use recorded requests
        finally:
            writer.close()


class _IdleProc:
    """Minimal process fake for the manager seam in integration tests."""

    def __init__(self) -> None:
        self._returncode: int | None = None
        self.terminate_calls = 0

    @property
    def returncode(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self.terminate_calls += 1
        if self._returncode is None:
            self._returncode = 0

    async def wait(self) -> int:
        while self._returncode is None:
            await asyncio.sleep(0.01)
        return self._returncode or 0


def _request() -> GenerationRequest:
    return GenerationRequest(system_prompt="sys", user_prompt="usr", max_output_tokens=64)


# -- provider endpoint validation -------------------------------------------------


def test_provider_requires_exactly_one_endpoint() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        LlamaServerProvider()
    with pytest.raises(ValueError, match="exactly one"):
        LlamaServerProvider(base_url="http://x", uds_path="/tmp/x.sock")


# -- UDS transport end-to-end -------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX UDS sidecar unsupported on Windows")
async def test_provider_uds_generation_end_to_end() -> None:
    sock = _new_socket_path()
    server = FakeLlamaServer(sock)
    await server.start()
    provider = LlamaServerProvider(
        uds_path=sock,
        api_key="secret-key",
        chat_template_kwargs={"enable_thinking": False},
    )
    try:
        draft = await provider.generate(_request(), ModelLookupDraft)

        assert draft.headword == "run"
        assert draft.senses[0].meaning_zh == ("跑",)

        headers, body = server.requests[0]
        assert headers["authorization"] == "Bearer secret-key"
        payload = json.loads(body)
        assert payload["response_format"]["type"] == "json_schema"
        assert payload["response_format"]["json_schema"]["strict"] is True
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    finally:
        await provider.close()
        await server.stop()
        sock.unlink(missing_ok=True)


# -- managed provider lifecycle integration ------------------------------------------


def _installed_profile(tmp_path: Path) -> ServerProfile:
    binary = tmp_path / "llama-server"
    model = tmp_path / "model.gguf"
    binary.touch()
    model.touch()
    return ServerProfile(profile_id="test", binary_path=binary, model_path=model)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX UDS sidecar unsupported on Windows")
async def test_managed_provider_full_lifecycle_with_key_rotation(
    tmp_path: Path,
) -> None:
    sock = _new_socket_path()
    server = FakeLlamaServer(sock)
    await server.start()
    procs: list[_IdleProc] = []

    async def spawn(args: Sequence[str], log_path: Path) -> _IdleProc:
        # A real llama-server binds the socket at launch; mimic that so
        # restarts after idle unload find a fresh listener.
        await server.restart()
        proc = _IdleProc()
        procs.append(proc)
        return proc

    manager = ServerManager(
        _installed_profile(tmp_path),
        socket_path=sock,
        idle_timeout=0.05,  # real clock; tiny timeout keeps the test fast
        probe_interval=0.01,
        spawn=spawn,
    )
    provider = ManagedProvider(manager, chat_template_kwargs={"enable_thinking": False})
    try:
        draft = await provider.generate(_request(), ModelLookupDraft)
        assert draft.headword == "run"
        first_key = manager.api_key
        assert first_key is not None
        assert len(first_key) >= 32

        headers0, body0 = server.requests[-1]
        assert headers0["authorization"] == f"Bearer {first_key}"
        assert json.loads(body0)["chat_template_kwargs"] == {"enable_thinking": False}

        # Idle unload (plan §10): the sidecar stops when unused.
        await asyncio.sleep(0.08)
        assert await manager._idle_tick() is True
        assert manager.state is ServerState.READY

        # Next generate restarts the server with a rotated credential;
        # ManagedProvider must rebuild its client around the new key.
        draft2 = await provider.generate(_request(), ModelLookupDraft)
        assert draft2.headword == "run"
        second_key = manager.api_key
        assert second_key is not None
        assert second_key != first_key
        headers1, _ = server.requests[-1]
        assert headers1["authorization"] == f"Bearer {second_key}"
        assert len(procs) == 2

        # close() releases the HTTP client only — lifecycle is app-owned.
        await provider.close()
        assert manager.state is ServerState.RUNNING
    finally:
        await server.stop()
        sock.unlink(missing_ok=True)


async def test_managed_provider_uninstalled_raises_honestly(tmp_path: Path) -> None:
    profile = ServerProfile(
        profile_id="missing",
        binary_path=tmp_path / "nope",
        model_path=tmp_path / "nada",
    )
    manager = ServerManager(profile, socket_path=tmp_path / "x.sock")
    provider = ManagedProvider(manager)

    # The coordinator degrades to dictionary-only on this error (plan §11).
    with pytest.raises(InferenceUnavailableError):
        await provider.generate(_request(), ModelLookupDraft)
