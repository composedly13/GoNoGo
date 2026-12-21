"""Summarize a hub event journal into the demo checks (V4/V6/V7/V8 and more).

    python scripts/rpi5/report.py /var/lib/gonogo/journal/events-20261012.jsonl

Reads only. A journal written in mock mode is labelled MOCK and must not be
reported as a measurement. Median/max follow demo-sync v1.1's V table.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from rpi5.app.journal import read_journal  # noqa: E402


def _stats(values: list[float]) -> str:
    if not values:
        return "n=0"
    return f"n={len(values)} median={statistics.median(values):.3f} max={max(values):.3f}"


def summarize(events: list[dict]) -> dict:
    modes = sorted({e.get("mode", "?") for e in events})
    decisions = defaultdict(Counter)
    llm_calls = Counter()
    pause_latency: list[float] = []
    hold_elapsed: list[float] = []
    hold_status = Counter()
    command_latency = defaultdict(list)
    command_failures = Counter()
    nrf_rtt: list[float] = []
    ai_sources = Counter()
    a_on_during_pause = 0
    pause_until: float | None = None

    for e in events:
        kind, d, scene = e.get("kind"), e.get("data", {}), e.get("scene") or "-"
        at = e.get("at_mono_s", 0.0)
        if pause_until is not None and at >= pause_until:
            pause_until = None
        if kind == "decision":
            decisions[scene][d["decision"]] += 1
            ai = d.get("ai") or {}
            ai_sources[ai.get("ai_source", "off")] += 1
            if ai.get("ai_source") == "nrf" and ai.get("rtt_ms") is not None:
                nrf_rtt.append(float(ai["rtt_ms"]))
        elif kind == "a_paused":
            pause_latency.append(float(d["latency_s"]))
            pause_until = float(d["until_mono_s"])
        elif kind == "a_released":
            pause_until = None
        elif kind == "hold_requested" and d.get("llm_called"):
            llm_calls[scene] += 1
        elif kind == "hold_resolved":
            # A Hold that never reached the model (down, busy, disabled) is not an LLM timeout.
            called = d.get("llm_called", True)
            hold_status[d["status"] if called else f"not_called:{d.get('error')}"] += 1
            if d.get("elapsed_s") is not None:
                hold_elapsed.append(float(d["elapsed_s"]))
        elif kind == "command_outcome":
            command_latency[d["controller"]].append(float(d["latency_s"]))
            if not d["accepted"]:
                command_failures[d["controller"]] += 1
        elif kind == "command_intent" and d.get("routine") == "A" and pause_until is not None:
            a_on_during_pause += 1
        elif kind == "trace" and pause_until is not None and d.get("candidate") == "A" \
                and d.get("command") == "ON":
            a_on_during_pause += 1

    return {
        "modes": modes,
        "decisions": {k: dict(v) for k, v in decisions.items()},
        "llm_calls": dict(llm_calls),
        "V6_pause_latency_s": _stats(pause_latency),
        "V6_a_on_while_paused": a_on_during_pause,
        "V7_ai_sources": dict(ai_sources),
        "V7_nrf_rtt_ms": _stats(nrf_rtt),
        "V8_hold_elapsed_s": _stats(hold_elapsed),
        "V8_hold_status": dict(hold_status),
        "command_latency_s": {k: _stats(v) for k, v in command_latency.items()},
        "command_failures": dict(command_failures),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("journal", nargs="+")
    args = parser.parse_args(argv)
    events: list[dict] = []
    for path in args.journal:
        events.extend(read_journal(path))
    summary = summarize(events)
    if "mock" in summary["modes"]:
        print("MOCK journal — 모의 실행 기록입니다. 측정값으로 보고하지 마세요.")
    print(f"source: {', '.join(args.journal)}  ({len(events)} events, modes={summary['modes']})")
    for key, value in summary.items():
        if key != "modes":
            print(f"{key:24} {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
