"""Benchmark a running llama-server with the real Hold prompt (V8, model choice, accuracy).

    llama-server --host 127.0.0.1 --port 8080 -m LFM2.5-1.2B-Instruct-Q4_K_M.gguf -t 4 -c 2048
    python scripts/rpi5/llm_bench.py --model-id lfm2.5-1.2b-q4_k_m

Uses the same prompt, JSON schema, and validation as the hub (``agent``).

Accuracy:
* The answer key is Hold spec v2 (``agent.prompt.reference_answer``), on 33
  balanced synthetic Hold situations (18 wait, 15 notify).
* With ``temperature 0`` the same prompt gives the same answer, so accuracy
  comes from more cases, not repeated runs; ``--passes`` only adds latency
  samples.
* Reported per class: ``notify`` recall (missed notices) and ``wait`` recall
  (needless notices).

Pass: every answer valid, action accuracy >= 0.90, every call under 2.5 s.
The scene-C budget (1.5 s) share is reported. Results count as measurements
only when produced on the Pi; record them in the experiment ledger with the
prompt fingerprint and never edit them by hand.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from agent import (  # noqa: E402
    BackendError,
    HoldRequest,
    HoldResolutionStatus,
    HoldResponse,
    InteractionEvidence,
    LlamaServerBackend,
    parse_answer,
    resolve_hold,
)
from agent.prompt import (  # noqa: E402
    HOLD_SPEC_VERSION,
    PROMPT_VERSION,
    prompt_fingerprint,
    reference_answer,
)
from gate import DEMO_HOLD_ACTIONS  # noqa: E402

A = "case:3A9F0C21B7D45E10:000000000000A001"
B = "case:7C11D0E4A2B39F05:000000000000B001"
LOCAL = "local:button0"
SCENE_C_BUDGET_S = 1.5
HOLD_DEADLINE_S = 2.5
ACCURACY_GATE = 0.90


def _rows(steps, light_on: bool):
    """(class, token, command, delta_t) -> evidence rows with coherent OnOff states."""

    rows = []
    for cls, token, command, delta in steps:
        post = command == "ON"
        rows.append((cls, token, command, light_on, post, delta))
        light_on = post
    return rows


def hold_cases() -> dict[str, list[tuple]]:
    """Synthetic Hold situations the Rule Gate can produce (last reversal 5-120 s).

    Each case is 1-3 reversals between automations, with or without a person's
    LOCAL input first, and a last gap of 8, 30, or 90 s. All are design examples,
    not recordings.
    """

    cases: dict[str, list[tuple]] = {}
    for gap in (8.0, 30.0, 90.0):
        bases = {
            "rev1_A_on_B_off": ([("CASE", A, "ON", 1.5), ("CASE", B, "OFF", gap)], False),
            "rev1_B_off_A_on": ([("CASE", B, "OFF", 1.5), ("CASE", A, "ON", gap)], True),
            "rev1_after_repeat": ([("CASE", A, "ON", 1.5), ("CASE", A, "ON", 10.0),
                                   ("CASE", B, "OFF", gap)], False),
            "rev2_A_B_A": ([("CASE", A, "ON", 0.0), ("CASE", B, "OFF", 45.0),
                            ("CASE", A, "ON", gap)], False),
            "rev2_B_A_B": ([("CASE", B, "OFF", 0.0), ("CASE", A, "ON", 40.0),
                            ("CASE", B, "OFF", gap)], True),
        }
        for name, (steps, light_on) in bases.items():
            cases[f"{name}_g{int(gap)}"] = _rows(steps, light_on)
            local_command = "OFF" if steps[0][2] == "ON" else "ON"
            with_local = [("LOCAL", LOCAL, local_command, 0.0), *steps]
            if len(with_local) <= 4:  # the hub sends the last 4 records
                cases[f"{name}_local_g{int(gap)}"] = _rows(with_local, local_command == "OFF")
        cases[f"rev3_A_B_A_B_g{int(gap)}"] = _rows(
            [("CASE", A, "ON", 0.0), ("CASE", B, "OFF", 40.0), ("CASE", A, "ON", 30.0),
             ("CASE", B, "OFF", gap)], False)
    return cases


CASES = hold_cases()


def make_request(rows, now: float) -> HoldRequest:
    evidence = tuple(InteractionEvidence(uuid4(), c, t, cmd, pre, post, dt)
                     for c, t, cmd, pre, post, dt in rows)
    return HoldRequest(uuid4(), uuid4(), uuid4(), evidence, DEMO_HOLD_ACTIONS,
                       now, now + HOLD_DEADLINE_S, demo_scope=True)


def run_bench(backend, passes: int = 1, clock=time.monotonic, cases=None,
              prefix_cache: bool = True) -> dict:
    cases = cases or CASES
    prefix_ready = False
    if prefix_cache and hasattr(backend, "prepare"):
        prefix_ready = backend.prepare()  # the hub's supervisor does the same at warm-up
    processed: list[int] = []
    latencies: list[float] = []
    statuses: Counter = Counter()
    actions: Counter = Counter()
    errors: Counter = Counter()
    per_class = {"wait": [0, 0], "notify": [0, 0]}  # [correct, total]
    pattern_ok = 0
    mistakes: list[dict] = []
    cold = None
    warm_up = make_request(next(iter(cases.values())), clock())
    try:
        start = clock()
        backend.complete(warm_up, HOLD_DEADLINE_S + 5)
        cold = clock() - start
    except BackendError as exc:
        errors[f"warmup:{exc}"] += 1
    for _ in range(passes):
        for name, rows in cases.items():
            start = clock()
            request = make_request(rows, start)
            want_pattern, want_action = reference_answer(request)
            per_class[want_action][1] += 1
            try:
                answer = backend.complete(request, HOLD_DEADLINE_S + 5)
            except BackendError as exc:
                errors[str(exc)] += 1
                continue
            received = clock()
            latencies.append(received - start)
            timings = getattr(backend, "last_timings", None) or {}
            if isinstance(timings.get("prompt_n"), int):
                processed.append(timings["prompt_n"])
            parsed = parse_answer(answer.text)
            action, reason = parsed if parsed else ("<malformed>", "")
            resolution = resolve_hold(
                request,
                HoldResponse(request.request_id, request.episode_id, action, reason, received),
                current_episode_id=request.episode_id, now_mono_s=received, rule_no_go=False,
            )
            statuses[resolution.status.value] += 1
            if resolution.status is HoldResolutionStatus.ACCEPTED:
                actions[resolution.action.value] += 1
            if resolution.status is HoldResolutionStatus.ACCEPTED \
                    and resolution.action.value == want_action:
                per_class[want_action][0] += 1
            elif len(mistakes) < 10:
                mistakes.append({"case": name, "want": want_action, "raw": answer.text[:120]})
            pattern_ok += f'"{want_pattern}"' in answer.text.replace(" ", "")
    total = sum(t for _, t in per_class.values())
    correct = sum(c for c, _ in per_class.values())
    accuracy = correct / total if total else 0.0
    return {
        "model_id": getattr(backend, "model_id", None),
        "hold_spec": HOLD_SPEC_VERSION,
        "prompt": f"{PROMPT_VERSION}#{prompt_fingerprint()}",
        "cases": len(cases), "passes": passes,
        "prefix_cache": prefix_ready,
        "prefix_error": getattr(backend, "prefix_error", None),
        "processed_prompt_tokens_median": statistics.median(processed) if processed else None,
        "cold_s": round(cold, 3) if cold is not None else None,
        "warm_median_s": round(statistics.median(latencies), 3) if latencies else None,
        "warm_max_s": round(max(latencies), 3) if latencies else None,
        "within_scene_c_budget": f"{sum(t < SCENE_C_BUDGET_S for t in latencies)}/{len(latencies)}",
        "within_hold_deadline": f"{sum(t < HOLD_DEADLINE_S for t in latencies)}/{len(latencies)}",
        "statuses": dict(statuses),
        "actions": dict(actions),
        "action_accuracy": round(accuracy, 3),
        "pattern_accuracy": round(pattern_ok / total, 3) if total else 0.0,
        "recall": {k: f"{c}/{t}" for k, (c, t) in per_class.items()},
        "accuracy_gate": ACCURACY_GATE,
        "passed": bool(total) and statuses.get("accepted", 0) == total
        and accuracy >= ACCURACY_GATE and len(latencies) == total
        and all(t < HOLD_DEADLINE_S for t in latencies),
        "backend_errors": dict(errors),
        "mistakes": mistakes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark llama-server with the Hold prompt")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8080")
    parser.add_argument("--model-id", required=True, help="label stored with the result")
    parser.add_argument("--passes", type=int, default=1,
                        help="passes over the case set (more latency samples, same answers)")
    parser.add_argument("--no-prefix-cache", action="store_true",
                        help="skip the saved fixed-prompt state (compare with the slow path)")
    parser.add_argument("--out", help="write the JSON result here")
    args = parser.parse_args(argv)
    result = run_bench(LlamaServerBackend(args.endpoint, model_id=args.model_id), args.passes,
                       prefix_cache=not args.no_prefix_cache)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
