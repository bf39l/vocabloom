"""Integration-style degradation proof (plan §13 low-memory failure behavior,
§14 zero-unprompted-requests gate).

Wires REAL ServerManager + ManagedProvider + LookupCoordinator together with
fake process seams simulating the low-memory signature: the sidecar dies during
startup because the bundle model cannot load on constrained RAM. Proves the
whole chain degrades honestly — lexicon lookups keep working, AI paths return
honest not-found results (never invented content), ERROR latches without
restart thrash, explicit retry() is the only recovery, and retrieval makes zero
network attempts while consent is off (§8 default). UI rendering of these
states is covered by the existing offscreen Qt tests.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from ai_dictionary.application.lookup import LookupCoordinator
from ai_dictionary.application.retrieval import RetrievalPolicy
from ai_dictionary.domain.enums import EvidenceKind, Language, LookupStatus
from ai_dictionary.domain.errors import InferenceUnavailableError
from ai_dictionary.domain.models import FetchDictionaryEvidenceRequest
from ai_dictionary.infrastructure.runtime.managed_provider import ManagedProvider
from ai_dictionary.infrastructure.runtime.server_manager import (
    ServerManager,
    ServerProfile,
    ServerState,
)
from ai_dictionary.testing.fakes import DEMO_ENTRIES, InMemoryLexiconRepository


class _FakeProc:
    """_ProcessHandle double; returncode flips to simulate an OOM-killed sidecar."""

    def __init__(self, *, die_immediately: bool) -> None:
        self._returncode: int | None = 1 if die_immediately else None
        self.terminated = False

    @property
    def returncode(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self.terminated = True
        if self._returncode is None:
            self._returncode = 0

    async def wait(self) -> int:
        return self._returncode or 0


class _Seams:
    """Injectable spawn/probe pair simulating constrained-memory failure.

    ``healthy=False`` reproduces the low-memory signature: the process exits
    during startup before the health probe can ever pass. Flip to True to
    simulate a machine that can now load the model (explicit-retry recovery).
    """

    def __init__(self) -> None:
        self.spawn_calls: list[list[str]] = []
        self.proc: _FakeProc | None = None
        self.healthy = False

    async def spawn(self, args: Sequence[str], log_path: Path) -> _FakeProc:
        self.spawn_calls.append([str(a) for a in args])
        self.proc = _FakeProc(die_immediately=not self.healthy)
        return self.proc

    async def probe(self, socket_path: Path) -> bool:
        return self.healthy


def _profile(tmp_path: Path) -> ServerProfile:
    binary = tmp_path / "llama-server"
    model = tmp_path / "model.gguf"
    binary.write_bytes(b"")
    model.write_bytes(b"")
    return ServerProfile(profile_id="test-lowmem", binary_path=binary, model_path=model)


def _stack(
    tmp_path: Path,
    seams: _Seams,
    *,
    retrieval_policy: RetrievalPolicy | None = None,
    fetcher: Any | None = None,
) -> tuple[ServerManager, ManagedProvider, LookupCoordinator]:
    manager = ServerManager(
        _profile(tmp_path),
        socket_path=tmp_path / "sidecar.sock",
        start_timeout=2.0,
        probe_interval=0.05,
        spawn=seams.spawn,
        probe=seams.probe,
    )
    provider = ManagedProvider(manager)
    coordinator = LookupCoordinator(
        lexicon=InMemoryLexiconRepository(entries=DEMO_ENTRIES),
        provider=provider,
        retrieval_policy=retrieval_policy,
        fetcher=fetcher,  # type: ignore[arg-type]
    )
    return manager, provider, coordinator


async def test_known_word_still_works_when_sidecar_cannot_load(
    tmp_path: Path,
) -> None:
    """§13 pure-offline guarantee: lexicon lookups never depend on the model."""
    seams = _Seams()  # healthy=False → sidecar dies during startup
    manager, _provider, coordinator = _stack(tmp_path, seams)

    result = await coordinator.lookup(
        "resilient", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert result.status is LookupStatus.FOUND
    assert {origin.kind for origin in result.origins} == {EvidenceKind.LEXICON}
    # The sidecar is NEVER started for a verified lexicon hit — ordinary
    # lookups carry zero engine latency and zero failure surface (§8), even
    # on a machine where the model cannot load at all.
    assert seams.spawn_calls == []
    assert manager.state is ServerState.READY


async def test_unknown_word_degrades_honestly_never_fabricates(
    tmp_path: Path,
) -> None:
    seams = _Seams()
    _manager, _provider, coordinator = _stack(tmp_path, seams)

    result = await coordinator.lookup(
        "zzznotaword", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert result.status is LookupStatus.NOT_FOUND
    # Nothing invented to fill the gap (§7 honesty discipline).
    assert result.senses == ()
    caveat = (result.caveat or "").lower()
    assert "unavailable" in caveat


async def test_error_latches_without_restart_thrash(tmp_path: Path) -> None:
    """A low-memory machine must not be crash-looped by repeated lookups."""
    seams = _Seams()
    manager, _provider, coordinator = _stack(tmp_path, seams)

    for term in ("zzzone", "zzztwo", "zzzthree"):
        await coordinator.lookup(
            term, source_language=Language.EN, target_language=Language.ZH_HANS
        )

    # One spawn attempt total — ERROR latches until an explicit retry().
    assert len(seams.spawn_calls) == 1
    assert manager.state is ServerState.ERROR
    assert manager.last_error is not None
    assert "exited during startup" in manager.last_error


async def test_explicit_retry_is_the_only_recovery(tmp_path: Path) -> None:
    seams = _Seams()
    manager, _provider, coordinator = _stack(tmp_path, seams)

    await coordinator.lookup(
        "zzzone", source_language=Language.EN, target_language=Language.ZH_HANS
    )
    assert manager.state is ServerState.ERROR

    # ensure_running in ERROR raises an actionable error — no silent restart.
    with pytest.raises(InferenceUnavailableError, match="ERROR state"):
        await manager.ensure_running()
    assert len(seams.spawn_calls) == 1

    # Explicit retry attempts a fresh start; it PROPAGATES the failure while
    # the machine still cannot load the model (latching back into ERROR).
    with pytest.raises(InferenceUnavailableError):
        await manager.retry()
    assert manager.state is ServerState.ERROR
    assert len(seams.spawn_calls) == 2

    # Recovery happens only when the machine can actually load the model now.
    seams.healthy = True
    await manager.retry()
    assert manager.state is ServerState.RUNNING
    assert manager.api_key is not None
    await manager.shutdown()


async def test_zero_external_requests_while_retrieval_disabled(
    tmp_path: Path,
) -> None:
    """§14 gate: zero unprompted external requests when online permission is off."""

    class _RecordingFetcher:
        """Structural EvidenceFetcher double; any call would fail the gate."""

        def __init__(self) -> None:
            self.source_id = "recording"
            self.calls: list[FetchDictionaryEvidenceRequest] = []

        async def fetch(self, request: FetchDictionaryEvidenceRequest) -> tuple[Any, ...]:
            self.calls.append(request)
            return ()  # pragma: no cover — must never run while consent is off

    fetcher = _RecordingFetcher()
    seams = _Seams()
    _manager, _provider, coordinator = _stack(
        tmp_path,
        seams,
        retrieval_policy=RetrievalPolicy(enabled=False),  # §8 default OFF
        fetcher=fetcher,
    )

    result = await coordinator.lookup(
        "zzznotaword", source_language=Language.EN, target_language=Language.ZH_HANS
    )

    assert result.status is LookupStatus.NOT_FOUND
    assert fetcher.calls == []  # the dead sidecar AND zero network traffic
