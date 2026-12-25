"""M0 model benchmark harness (plan §4, §13-M0, §14, §16).

For each pinned official GGUF profile:

1. Launch the pinned llama-server binary on a loopback port with the model.
2. Wait for health, probe structured-output mode support (json_schema first,
   json_object compatibility fallback — plan §9).
3. Run lookup-appropriate seed evaluation cases through the real application
   pipeline (PromptEngine + LlamaServerProvider), one request at a time.
4. Record schema compliance, latency, throughput, peak RSS and sample outputs.

Results are written as JSON under ``docs/evaluation-results/`` and must be
summarised into ``docs/model-evaluation.md`` before any model is recommended.
Never invent numbers: everything recorded here is measured on this machine.

Run from the repo root (module invocation keeps package imports resolvable):
    uv run python -m scripts.evaluate_models
    uv run python -m scripts.evaluate_models --only qwen3-4b-q4km
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import socket
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict

from ai_dictionary.application.prompts import PromptEngine
from ai_dictionary.domain.enums import Language
from ai_dictionary.domain.errors import InvalidModelOutputError, ProviderError
from ai_dictionary.domain.models import GenerationRequest, ModelLookupDraft
from ai_dictionary.infrastructure.inference.provider import (
    LlamaServerProvider,
    StructuredMode,
)
from scripts.download_models import PROFILES, ModelProfile, verify

REPO_ROOT = Path(__file__).resolve().parent.parent
LLAMA_SERVER = REPO_ROOT / "tools" / "llama-b13698" / "llama-server"
CASES_PATH = REPO_ROOT / "tests" / "evaluation" / "cases_seed.jsonl"
RESULTS_DIR = REPO_ROOT / "docs" / "evaluation-results"

# Benchmark settings from plan §4: 4096 context for quick lookup, low
# temperature for factual lookup, one simultaneous request (sequential loop).
CTX_SIZE = 4096
TEMPERATURE = 0.1
NGl_LAYERS = 99  # full Metal offload on the reference machine; recorded in results
HEALTH_TIMEOUT_SECONDS = 180.0
REQUEST_TIMEOUT_SECONDS = 120.0

#: Categories exercised by the word-lookup prompt pipeline; sentence
#: translation is an M1 view and is skipped here (recorded in results).
SKIPPED_CATEGORIES = frozenset({"sentence_translation"})

#: Per-profile generation configuration (plan §4 — use each model's supported
#: non-thinking setting, verified empirically, not a universal parameter).
#:
#: All candidates are hybrid thinking models whose GGUF chat templates expose
#: ``enable_thinking`` (verified via llama-server /props on 2026-12-25 for the
#: Qwen3/Qwen3.5 family). With thinking left enabled, Qwen3.5-4B returned EMPTY
#: message.content for every request (all output went to the reasoning channel)
#: — measured failure mode, recorded in docs/model-evaluation.md.
PROFILE_CHAT_KWARGS: dict[str, dict[str, bool]] = {
    "qwen3-4b-q4km": {"enable_thinking": False},
    "qwen3.5-4b-q4km": {"enable_thinking": False},
    "qwen3-1.7b-q8_0": {"enable_thinking": False},
    # Eval-only community candidates (same Qwen3 base → same template flag):
    "eval-qwen3-4b-ud-iq1s": {"enable_thinking": False},
    "eval-qwen3-4b-ud-iq2m": {"enable_thinking": False},
    "qwen3-4b-ud-q3kxl": {"enable_thinking": False},  # confirmed M3 bundle
}


@dataclass(frozen=True, slots=True)
class SeedCase:
    case_id: str
    category: str
    query: str
    source_language: Language
    target_language: Language


@dataclass(slots=True)
class CaseResult:
    case_id: str
    category: str
    query: str
    ok: bool
    latency_ms: float
    senses_count: int | None = None
    examples_count: int | None = None
    completion_tokens: int | None = None
    error: str | None = None
    output_excerpt: str | None = None


@dataclass(slots=True)
class ProfileResult:
    profile_id: str
    model_file: str
    launch_args: list[str]
    chat_template_kwargs: dict[str, bool]
    structured_mode: StructuredMode
    temperature: float
    ctx_size: int
    cases_run: int = 0
    schema_compliance_rate: float | None = None
    latency_ms_p50: float | None = None
    latency_ms_p95: float | None = None
    latency_ms_min: float | None = None
    latency_ms_max: float | None = None
    tokens_per_second: float | None = None
    peak_rss_mb: float | None = None
    senses_produced_cases: int = 0
    # Typed generic alias as factory: bare `list` trips pyright strict
    # inference, while ruff rejects `lambda: []`; `list[CaseResult]()` is
    # callable at runtime and fully typed for both checkers.
    cases: list[CaseResult] = field(default_factory=list[CaseResult])


class _SeedCaseRaw(BaseModel):
    """Strict validation boundary for untrusted JSONL lines (plan §6)."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    case_id: str
    category: str
    query: str
    # Validated as plain strings first (strict mode forbids str→enum coercion),
    # then converted to Language explicitly below.
    source_language: str
    target_language: str
    notes: str = ""


def load_cases() -> list[SeedCase]:
    """Load seed evaluation cases, skipping categories outside M0 scope."""
    cases: list[SeedCase] = []
    for line in CASES_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = _SeedCaseRaw.model_validate(json.loads(line))
        try:
            source_language = Language(raw.source_language)
            target_language = Language(raw.target_language)
        except ValueError as exc:
            raise ValueError(f"{raw.case_id}: unsupported language direction") from exc
        case = SeedCase(
            case_id=raw.case_id,
            category=raw.category,
            query=raw.query,
            source_language=source_language,
            target_language=target_language,
        )
        if case.category not in SKIPPED_CATEGORIES:
            cases.append(case)
    return cases


# -- server process management --------------------------------------------------


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


class RssSampler:
    """Polls ``ps`` for a process's RSS and records the peak (KB)."""

    def __init__(self, pid: int) -> None:
        self._pid = pid
        self._stop = threading.Event()
        self.peak_kb = 0
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                out = subprocess.run(
                    ["ps", "-o", "rss=", "-p", str(self._pid)],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                value = out.stdout.strip()
                if value.isdigit():
                    self.peak_kb = max(self.peak_kb, int(value))
            except subprocess.TimeoutExpired:
                pass
            self._stop.wait(0.5)

    def __enter__(self) -> RssSampler:
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


def build_server_args(model_path: Path, port: int) -> list[str]:
    """Fixed argv (no shell interpolation — plan §10)."""
    return [
        str(LLAMA_SERVER),
        "-m",
        str(model_path),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "-c",
        str(CTX_SIZE),
        "-ngl",
        str(NGl_LAYERS),
        "--jinja",  # GGUF chat template; required for chat_template_kwargs
    ]


def start_server(
    model_path: Path, log_path: Path
) -> tuple[subprocess.Popen[bytes], int, list[str]]:
    port = _free_port()
    args = build_server_args(model_path, port)
    log_file = log_path.open("wb")
    proc = subprocess.Popen(args, stdout=log_file, stderr=subprocess.STDOUT)
    return proc, port, args


def wait_healthy(base_url: str, proc: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + HEALTH_TIMEOUT_SECONDS
    with httpx.Client(timeout=5.0) as client:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"llama-server exited early (code {proc.returncode})")
            try:
                response = client.get(f"{base_url}/health")
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(1.0)
    raise TimeoutError(f"llama-server not healthy after {HEALTH_TIMEOUT_SECONDS}s")


async def probe_structured_mode(provider: LlamaServerProvider) -> StructuredMode:
    """Verify json_schema support with a trivial request; fall back to json_object."""
    probe = GenerationRequest(
        system_prompt="Reply with JSON only.",
        user_prompt='Return {"headword": null, "senses": [], "examples": []}.',
        max_output_tokens=64,
    )
    try:
        await provider.generate(probe, ModelLookupDraft)
        return "json_schema"
    except ProviderError, InvalidModelOutputError:
        return "json_object"


# -- benchmark -------------------------------------------------------------------


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        raise ValueError("no values")
    index = min(len(sorted_values) - 1, round(fraction * (len(sorted_values) - 1)))
    return sorted_values[index]


async def benchmark_profile_async(
    profile: ModelProfile, model_path: Path, cases: list[SeedCase]
) -> ProfileResult:
    chat_kwargs = PROFILE_CHAT_KWARGS.get(profile.profile_id, {})
    log_dir = model_path.parent
    log_dir.mkdir(parents=True, exist_ok=True)

    print(f"[bench] {profile.profile_id}: starting llama-server …", flush=True)
    proc, port, args = start_server(model_path, log_dir / "server.log")
    base_url = f"http://127.0.0.1:{port}"
    result = ProfileResult(
        profile_id=profile.profile_id,
        model_file=str(model_path.relative_to(REPO_ROOT)),
        launch_args=[a if a != str(model_path) else "<model>" for a in args],
        chat_template_kwargs=dict(chat_kwargs),
        structured_mode="json_schema",
        temperature=TEMPERATURE,
        ctx_size=CTX_SIZE,
    )

    try:
        wait_healthy(base_url, proc)
        provider = LlamaServerProvider(
            base_url=base_url,
            temperature=TEMPERATURE,
            timeout_seconds=REQUEST_TIMEOUT_SECONDS,
            chat_template_kwargs=dict(chat_kwargs) or None,
        )
        mode = await probe_structured_mode(provider)
        if mode == "json_object":
            # Explicit compatibility path (plan §9): rebuild in json_object mode.
            await provider.close()
            result.structured_mode = mode
            provider = LlamaServerProvider(
                base_url=base_url,
                temperature=TEMPERATURE,
                timeout_seconds=REQUEST_TIMEOUT_SECONDS,
                structured_mode="json_object",
                chat_template_kwargs=dict(chat_kwargs) or None,
            )
        else:
            result.structured_mode = mode

        prompts = PromptEngine()
        latencies_ms: list[float] = []
        total_completion_tokens = 0
        with RssSampler(proc.pid) as sampler:
            for case in cases:
                request = prompts.render_lookup(
                    term=case.query,
                    source_language=case.source_language,
                    target_language=case.target_language,
                )
                started = time.monotonic()
                try:
                    draft, usage = await provider.generate_detailed(request, ModelLookupDraft)
                except (ProviderError, InvalidModelOutputError) as exc:
                    result.cases.append(
                        CaseResult(
                            case_id=case.case_id,
                            category=case.category,
                            query=case.query,
                            ok=False,
                            latency_ms=(time.monotonic() - started) * 1000,
                            error=f"{type(exc).__name__}: {exc}"[:300],
                        )
                    )
                    continue
                elapsed_ms = (time.monotonic() - started) * 1000
                latencies_ms.append(elapsed_ms)
                if usage.completion_tokens is not None:
                    total_completion_tokens += usage.completion_tokens
                if draft.senses:
                    result.senses_produced_cases += 1
                excerpt = json.dumps(draft.model_dump(mode="json"), ensure_ascii=False)[:400]
                result.cases.append(
                    CaseResult(
                        case_id=case.case_id,
                        category=case.category,
                        query=case.query,
                        ok=True,
                        latency_ms=elapsed_ms,
                        senses_count=len(draft.senses),
                        examples_count=len(draft.examples),
                        completion_tokens=usage.completion_tokens,
                        output_excerpt=excerpt,
                    )
                )

        result.peak_rss_mb = round(sampler.peak_kb / 1024, 1)
        result.cases_run = len(cases)
        ok_cases = [c for c in result.cases if c.ok]
        result.schema_compliance_rate = round(len(ok_cases) / len(cases), 4) if cases else None
        if latencies_ms:
            ordered = sorted(latencies_ms)
            result.latency_ms_p50 = round(_percentile(ordered, 0.5), 1)
            result.latency_ms_p95 = round(_percentile(ordered, 0.95), 1)
            result.latency_ms_min = round(ordered[0], 1)
            result.latency_ms_max = round(ordered[-1], 1)
        if total_completion_tokens and latencies_ms:
            seconds = sum(latencies_ms) / 1000
            result.tokens_per_second = (
                round(total_completion_tokens / seconds, 2) if seconds else None
            )

        await provider.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)

    return result


def _server_version() -> str:
    try:
        out = subprocess.run(
            [str(LLAMA_SERVER), "--version"], capture_output=True, text=True, timeout=15
        )
        first_line = (out.stdout or out.stderr).strip().splitlines()
        return first_line[0] if first_line else "unknown"
    except OSError, subprocess.SubprocessError:
        return "unknown"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M0 model benchmark harness")
    parser.add_argument("--only", nargs="*", metavar="PROFILE_ID")
    args = parser.parse_args(argv)

    profiles = PROFILES
    if args.only:
        wanted = set(args.only)
        unknown = wanted - {p.profile_id for p in profiles}
        if unknown:
            parser.error(f"unknown profile ids: {sorted(unknown)}")
        profiles = tuple(p for p in profiles if p.profile_id in wanted)

    if not LLAMA_SERVER.is_file():
        print(f"missing llama-server binary at {LLAMA_SERVER}", file=sys.stderr)
        return 2

    cases = load_cases()
    results: list[ProfileResult] = []
    for profile in profiles:
        model_path = REPO_ROOT / "models" / profile.profile_id / profile.filename
        if not verify(profile, model_path):
            print(
                f"[skip] {profile.profile_id}: model missing or failed verification "
                "(run `uv run python -m scripts.download_models`)",
                file=sys.stderr,
            )
            continue
        results.append(asyncio.run(benchmark_profile_async(profile, model_path, cases)))

    payload: dict[str, Any] = {
        "generated_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "llama_server_version": _server_version(),
        "settings": {
            "ctx_size": CTX_SIZE,
            "temperature": TEMPERATURE,
            "ngl": NGl_LAYERS,
            "jinja": True,
            "skipped_categories": sorted(SKIPPED_CATEGORIES),
            "cases_per_profile": len(cases),
        },
        "profiles": [asdict(r) for r in results],
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS_DIR / f"m0-benchmark-{datetime.now(UTC):%Y%m%d}.json"
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[done] results written to {out_path.relative_to(REPO_ROOT)}")

    for r in results:
        print(
            f"{r.profile_id}: compliance={r.schema_compliance_rate} "
            f"p50={r.latency_ms_p50}ms p95={r.latency_ms_p95}ms "
            f"tok/s={r.tokens_per_second} peakRSS={r.peak_rss_mb}MB mode={r.structured_mode}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
