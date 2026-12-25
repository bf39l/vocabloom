"""M2 translation benchmark: compare local candidate models on the app's REAL
translation prompt path (``PromptEngine.render_translation`` + ``TranslationDraft``),
so measured behaviour matches what ships.

Purpose: answer the M3 bundling question — which model gives the best EN<->ZH
translation at the smallest size / RSS. Complements the M0 lookup benchmark
(docs/model-evaluation.md); automatic checks catch catastrophic failures only
(script, emptiness) — fluency judgement is human, and full outputs are recorded
in the results JSON for side-by-side review.

Reuses the M0 harness machinery (server launch, health wait, RSS sampling,
structured-mode probe) from scripts/evaluate_models.py. Models must already be
downloaded via scripts/download_models.py; nothing here fetches anything.

Run from the repo root (module invocation keeps package imports resolvable):
    uv run python -m scripts.evaluate_translation [--only PROFILE_ID ...]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ai_dictionary.application.prompts import PromptEngine
from ai_dictionary.domain.enums import Language
from ai_dictionary.domain.errors import InvalidModelOutputError, ProviderError
from ai_dictionary.domain.models import TranslationDraft
from ai_dictionary.infrastructure.inference.provider import LlamaServerProvider
from scripts.evaluate_models import (
    PROFILE_CHAT_KWARGS,
    REPO_ROOT,
    REQUEST_TIMEOUT_SECONDS,
    TEMPERATURE,
    RssSampler,
    probe_structured_mode,
    start_server,
    wait_healthy,
)


def _percentile(sorted_values: list[float], fraction: float) -> float:
    """Local copy of the M0 harness helper (kept private there by design)."""
    if not sorted_values:
        raise ValueError("no values")
    index = min(len(sorted_values) - 1, round(fraction * (len(sorted_values) - 1)))
    return sorted_values[index]


CASES_PATH = REPO_ROOT / "tests" / "evaluation" / "cases_translation.jsonl"
RESULTS_DIR = REPO_ROOT / "docs" / "evaluation-results"

#: Local artifacts for the three benchmarked profiles (gitignored dev downloads).
LOCAL_MODELS: dict[str, Path] = {
    "qwen3.5-4b-q4km": REPO_ROOT / "models/qwen3.5-4b-q4km/Qwen3.5-4B-Q4_K_M.gguf",
    "qwen3-4b-q4km": REPO_ROOT / "models/qwen3-4b-q4km/Qwen3-4B-Q4_K_M.gguf",
    "qwen3-1.7b-q8_0": REPO_ROOT / "models/qwen3-1.7b-q8_0/Qwen3-1.7B-Q8_0.gguf",
    # Eval-only community candidates (M3 bundling investigation; official-only
    # policy withdrawn 2026-12-25). Same Qwen3 base as the fallback profile.
    "eval-qwen3-4b-ud-iq1s": REPO_ROOT / "models/eval-qwen3-4b-ud-iq1s/Qwen3-4B-UD-IQ1_S.gguf",
    "eval-qwen3-4b-ud-iq2m": REPO_ROOT / "models/eval-qwen3-4b-ud-iq2m/Qwen3-4B-UD-IQ2_M.gguf",
    # Confirmed M3 bundle model (renamed from the eval- probe id).
    "qwen3-4b-ud-q3kxl": REPO_ROOT / "models/qwen3-4b-ud-q3kxl/Qwen3-4B-UD-Q3_K_XL.gguf",
}

DIRECTIONS: dict[str, tuple[Language, Language]] = {
    "en_zh": (Language.EN, Language.ZH_HANS),
    "zh_en": (Language.ZH_HANS, Language.EN),
}


@dataclass
class TranslationCase:
    case_id: str
    direction: str  # "en_zh" | "zh_en"
    category: str
    text: str
    notes: str = ""


@dataclass
class CaseOutcome:
    case_id: str
    direction: str
    category: str
    source_text: str
    ok: bool  # TranslationDraft schema compliance
    latency_ms: float | None = None
    error: str | None = None
    translation: str | None = None
    note: str | None = None
    cjk_ratio: float | None = None
    latin_ratio: float | None = None
    sanity_pass: bool | None = None  # script-presence heuristic only
    completion_tokens: int | None = None


@dataclass
class ProfileOutcome:
    profile_id: str
    model_file: str
    structured_mode: str
    temperature: float
    cases_run: int = 0
    compliant_cases: int = 0
    sanity_passed_cases: int = 0
    latency_ms_p50: float | None = None
    latency_ms_p95: float | None = None
    latency_ms_min: float | None = None
    latency_ms_max: float | None = None
    peak_rss_mb: float | None = None
    tokens_per_second: float | None = None
    outcomes: list[CaseOutcome] = field(default_factory=list[CaseOutcome])


def load_cases() -> list[TranslationCase]:
    cases: list[TranslationCase] = []
    for line in CASES_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        raw = json.loads(line)
        case = TranslationCase(**raw)
        if case.direction not in DIRECTIONS:
            raise ValueError(f"unknown direction {case.direction!r} in {case.case_id}")
        cases.append(case)
    if not cases:
        raise ValueError(f"no cases loaded from {CASES_PATH}")
    return cases


def _cjk_ratio(text: str) -> float:
    if not text:
        return 0.0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return cjk / len(text)


def _latin_ratio(text: str) -> float:
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return 0.0
    latin = sum(1 for ch in letters if "a" <= ch.lower() <= "z")
    return latin / len(letters)


@dataclass(frozen=True)
class SanityResult:
    cjk_ratio: float
    latin_ratio: float
    passed: bool


def sanity_check(direction: str, translation: str | None) -> SanityResult:
    """Script-presence heuristic — catches wrong-language/empty output only.

    en_zh expects predominantly CJK (proper nouns/numbers may stay Latin);
    zh_en expects predominantly Latin letters. NOT a fluency judgement.
    """
    if not translation:
        return SanityResult(cjk_ratio=0.0, latin_ratio=0.0, passed=False)
    cjk = _cjk_ratio(translation)
    latin = _latin_ratio(translation)
    ok = cjk >= 0.3 if direction == "en_zh" else latin >= 0.6
    return SanityResult(cjk_ratio=round(cjk, 3), latin_ratio=round(latin, 3), passed=bool(ok))


async def benchmark_profile_async(
    profile_id: str, model_path: Path, cases: list[TranslationCase]
) -> ProfileOutcome:
    chat_kwargs = PROFILE_CHAT_KWARGS.get(profile_id, {})
    log_dir = model_path.parent

    print(f"[trans-bench] {profile_id}: starting llama-server …", flush=True)
    proc, port, _args = start_server(model_path, log_dir / "server.log")
    base_url = f"http://127.0.0.1:{port}"
    result = ProfileOutcome(
        profile_id=profile_id,
        model_file=str(model_path.relative_to(REPO_ROOT)),
        structured_mode="json_schema",
        temperature=TEMPERATURE,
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
                source_language, target_language = DIRECTIONS[case.direction]
                request = prompts.render_translation(
                    text=case.text,
                    source_language=source_language,
                    target_language=target_language,
                )
                started = time.monotonic()
                try:
                    draft, usage = await provider.generate_detailed(request, TranslationDraft)
                except (ProviderError, InvalidModelOutputError) as exc:
                    result.cases_run += 1
                    result.outcomes.append(
                        CaseOutcome(
                            case_id=case.case_id,
                            direction=case.direction,
                            category=case.category,
                            source_text=case.text,
                            ok=False,
                            latency_ms=(time.monotonic() - started) * 1000,
                            error=f"{type(exc).__name__}: {exc}"[:300],
                        )
                    )
                    continue

                elapsed_ms = (time.monotonic() - started) * 1000
                latencies_ms.append(elapsed_ms)
                result.cases_run += 1
                result.compliant_cases += 1
                if usage.completion_tokens is not None:
                    total_completion_tokens += usage.completion_tokens
                sanity = sanity_check(case.direction, draft.translation)
                if sanity.passed:
                    result.sanity_passed_cases += 1
                result.outcomes.append(
                    CaseOutcome(
                        case_id=case.case_id,
                        direction=case.direction,
                        category=case.category,
                        source_text=case.text,
                        ok=True,
                        latency_ms=round(elapsed_ms, 1),
                        translation=draft.translation,
                        note=draft.note,
                        cjk_ratio=sanity.cjk_ratio,
                        latin_ratio=sanity.latin_ratio,
                        sanity_pass=sanity.passed,
                        completion_tokens=usage.completion_tokens,
                    )
                )

        result.peak_rss_mb = round(sampler.peak_kb / 1024, 1)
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M2 translation benchmark harness")
    parser.add_argument("--only", nargs="*", metavar="PROFILE_ID")
    parser.add_argument(
        "--tag",
        default=None,
        help="suffix for the results filename (keeps runs from overwriting each other)",
    )
    args = parser.parse_args(argv)

    profile_ids = list(LOCAL_MODELS)
    if args.only:
        unknown = set(args.only) - set(profile_ids)
        if unknown:
            parser.error(f"unknown profile ids: {sorted(unknown)}")
        profile_ids = [p for p in profile_ids if p in set(args.only)]

    missing = [p for p in profile_ids if not LOCAL_MODELS[p].exists()]
    if missing:
        parser.error(f"model files missing (run scripts/download_models.py): {missing}")

    cases = load_cases()
    print(f"[trans-bench] {len(cases)} cases × {len(profile_ids)} profiles", flush=True)

    outcomes: list[ProfileOutcome] = []
    for profile_id in profile_ids:
        outcomes.append(
            asyncio.run(benchmark_profile_async(profile_id, LOCAL_MODELS[profile_id], cases))
        )

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    tag_suffix = f"-{args.tag}" if args.tag else ""
    results_path = (
        RESULTS_DIR / f"m2-translation-benchmark-{datetime.now(UTC):%Y%m%d}{tag_suffix}.json"
    )
    payload = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "harness": "scripts/evaluate_translation.py (M0 machinery, translation prompt path)",
        "cases_file": str(CASES_PATH.relative_to(REPO_ROOT)),
        "note": (
            "sanity_pass is a script-presence heuristic only; fluency judgement "
            "is human — review `translation` fields side by side."
        ),
        "profiles": [asdict(o) for o in outcomes],
    }
    results_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== summary ===", flush=True)
    header = (
        f"{'profile':<20} {'compliance':>10} {'sanity':>8} "
        f"{'p50 ms':>8} {'p95 ms':>8} {'RSS MB':>8}"
    )
    print(header)
    for o in outcomes:
        compliance = f"{o.compliant_cases}/{o.cases_run}"
        sanity = f"{o.sanity_passed_cases}/{o.cases_run}"
        p50 = f"{o.latency_ms_p50:.0f}" if o.latency_ms_p50 is not None else "-"
        p95 = f"{o.latency_ms_p95:.0f}" if o.latency_ms_p95 is not None else "-"
        rss = f"{o.peak_rss_mb:.0f}" if o.peak_rss_mb is not None else "-"
        print(f"{o.profile_id:<20} {compliance:>10} {sanity:>8} {p50:>8} {p95:>8} {rss:>8}")
    print(f"\nresults: {results_path.relative_to(REPO_ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
