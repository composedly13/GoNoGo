"""Hub event catalog: the hub's single output contract.

Every ``HubEvent`` goes to three places: the dashboard (SSE), the journal
(JSONL), and the offline tools (``report.py``, training export). This table
lists each kind and its ``data`` keys. Tests drive the hub through its
scenarios and check every emitted event against it. They also check that
the dashboard, the report, and the export read only kinds listed here.
Change a field here first, then producers and consumers.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# kind -> (required keys, optional keys)
EVENT_FIELDS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    # judging path (Hub.on_trace)
    "trace": (frozenset({
        "receipt_id", "seq", "source_class", "source", "candidate", "source_evidence",
        "quality", "command", "pre", "post", "delta_t_s", "sequence_status"}),
              frozenset({"replay"})),
    "trace_not_judged": (frozenset({"receipt_id", "rejection"}),
                         frozenset({"validity", "sequence_status"})),
    "decision": (frozenset({
        "decision_id", "receipt_id", "decision", "reason", "gap_s", "reversal_chain", "policy",
        "involved", "ai", "llm_called", "safety_blocked", "safety_policy"}), frozenset()),
    "a_paused": (frozenset({"decision_id", "until_mono_s", "latency_s"}), frozenset()),
    "a_pause_expired": (frozenset({"expired_at_mono_s"}), frozenset()),
    "notify": (frozenset({"decision_id", "origin", "message"}), frozenset()),
    "hold_requested": (frozenset({
        "decision_id", "request_id", "allowed", "llm_enabled", "llm_called", "error",
        "calls_scene", "calls_total"}), frozenset()),
    "hold_resolved": (frozenset({
        "decision_id", "request_id", "status", "action", "applied", "reason", "model_id",
        "error", "llm_called", "elapsed_s"}), frozenset()),
    # operator and lifecycle
    "scene_reset": (frozenset({"episode_id", "note", "a_paused"}), frozenset()),
    "a_released": (frozenset({"released", "note", "window_restarted"}), frozenset()),
    "ai_toggled": (frozenset({"enabled"}), frozenset()),
    "shutdown": (frozenset({"episode_id"}), frozenset()),
    # adapters (Hub.note from the live assembly)
    "startup": (frozenset({"mode", "bindings", "ai", "ai_requested", "llm", "light_view",
                           "matter_session", "p0_evidence"}), frozenset()),
    "input_status": (frozenset({"source", "state", "detail"}), frozenset()),
    "input_error": (frozenset({"topic", "error", "detail"}), frozenset()),
    "command_intent": (frozenset({"routine", "controller", "command"}), frozenset()),
    "command_outcome": (frozenset({"controller", "command", "accepted", "latency_s", "error"}),
                        frozenset()),
    # an automation's sensor condition flipped (context only; never reaches the Gate)
    "sensor_state": (frozenset({"sensor", "automation", "state", "value"}),
                     frozenset({"threshold", "peak"})),
}

# Kinds only the hub itself may emit; adapters use the rest through Hub.note.
HUB_ONLY_KINDS = frozenset({
    "trace", "trace_not_judged", "decision", "a_paused", "a_pause_expired", "notify",
    "hold_requested", "hold_resolved", "scene_reset", "a_released", "ai_toggled", "shutdown",
})


def event_problems(kind: str, data: Mapping[str, Any]) -> list[str]:
    """Empty when ``data`` matches the catalog; otherwise what is wrong."""

    if kind not in EVENT_FIELDS:
        return [f"unknown kind {kind!r}"]
    required, optional = EVENT_FIELDS[kind]
    keys = set(data)
    problems = [f"{kind}: missing {name}" for name in sorted(required - keys)]
    problems += [f"{kind}: unexpected {name}" for name in sorted(keys - required - optional)]
    return problems
