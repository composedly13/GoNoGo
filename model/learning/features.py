import math

from traceprep.labels import INPUT_FIELDS, source_key
from traceprep.schema import nonempty_text

FEATURE_VERSION = "trace-summary-experiment-v1"
NAMES = ("count_32", "span_log", "case_sources_4", "local_fraction", "unknown_fraction",
         "noop_fraction", "change_fraction", "cross_reversal_fraction", "fast_cross_fraction",
         "last_gap_log", "mean_gap_log", "last_local_age_log", "has_local", "last_is_case",
         "last_target_on", "last_changes_state", "fast_tail_8", "last_fast_opposition")
N_FEATURES = len(NAMES)
FAST_GAP_MS = 2500
TIME_CLIP_MS = 120000


def _validate(history):
    if not isinstance(history, list) or not history:
        raise ValueError("history must be a nonempty input list")
    previous = None
    for event in history:
        if not isinstance(event, dict) or set(event) != set(INPUT_FIELDS) | {"age_ms"}:
            raise ValueError("history contains missing or non-input fields")
        age = event["age_ms"]
        if type(age) is not int or age < 0:
            raise ValueError("age_ms must be a nonnegative integer")
        if event["command"] not in ("ON", "OFF"):
            raise ValueError("invalid command")
        if (type(event["state_before"]) is not bool or type(event["state_after"]) is not bool or
                event["state_after"] != (event["command"] == "ON")):
            raise ValueError("invalid command/state")
        kind = event["source_kind"]
        if kind == "CASE_UNICAST":
            if not all(nonempty_text(event[k]) for k in ("fabric_context", "peer_node_id")):
                raise ValueError("CASE requires both identity fields")
        elif kind in ("LOCAL", "UNKNOWN"):
            if any(event[k] is not None for k in ("fabric_context", "peer_node_id")):
                raise ValueError("non-CASE cannot assert CASE identity")
        else:
            raise ValueError("invalid source_kind")
        if previous is not None:
            if age >= previous["age_ms"] or event["state_before"] != previous["state_after"]:
                raise ValueError("history time/state continuity is invalid")
        previous = event
    if history[-1]["age_ms"] != 0:
        raise ValueError("final event must be the anchor (age_ms=0)")


def _time(value):
    return math.log1p(min(value, TIME_CLIP_MS)) / math.log1p(TIME_CLIP_MS)


def _opposed(a, b):
    return source_key(a) != source_key(b) and a["state_after"] != b["state_after"]


def _changes(history):
    case_changes, cross, fast, tail = [], 0, 0, 0
    for event in history:
        if event["source_kind"] != "CASE_UNICAST":
            case_changes.clear()
            tail = 0
            continue
        if event["state_before"] == event["state_after"]:
            continue
        previous = case_changes[-1] if case_changes else None
        opposed = previous is not None and _opposed(previous, event)
        is_fast = opposed and previous["age_ms"] - event["age_ms"] <= FAST_GAP_MS
        cross += int(opposed)
        fast += int(is_fast)
        tail = tail + 1 if is_fast else 1
        case_changes.append(event)
    if case_changes and case_changes[-1]["age_ms"] > FAST_GAP_MS:
        tail = 0
    return case_changes, cross, fast, tail


def extract(history):
    _validate(history)
    count = len(history)
    changes = sum(e["state_before"] != e["state_after"] for e in history)
    cases, cross, fast, tail = _changes(history)
    sources = {source_key(e) for e in history if e["source_kind"] == "CASE_UNICAST"}
    locals_ = [e for e in history if e["source_kind"] == "LOCAL"]
    gaps = [a["age_ms"] - b["age_ms"] for a, b in zip(history, history[1:])]
    last = history[-1]
    values = [min(count, 32) / 32, _time(history[0]["age_ms"]), min(len(sources), 4) / 4,
              len(locals_) / count, sum(e["source_kind"] == "UNKNOWN" for e in history) / count,
              (count - changes) / count, changes / count,
              cross / max(1, changes - 1), fast / max(1, changes - 1),
              _time(gaps[-1]) if gaps else 0, _time(sum(gaps) / len(gaps)) if gaps else 0,
              _time(locals_[-1]["age_ms"]) if locals_ else 1, bool(locals_),
              last["source_kind"] == "CASE_UNICAST", last["command"] == "ON",
              last["state_before"] != last["state_after"], min(tail, 8) / 8, tail >= 2]
    return [float(value) for value in values]


def rule_score(history):
    _validate(history)
    cases, _, _, tail = _changes(history)
    if tail < 3 or len(cases) < 3:
        return 0.0
    x, y, z = cases[-3:]
    return float(source_key(x) == source_key(z) != source_key(y))


def feature_spec():
    return {"version": FEATURE_VERSION, "names": list(NAMES), "count": N_FEATURES,
            "handoff_compatible": False, "experimental": True,
            "fast_gap_ms": FAST_GAP_MS, "time_clip_ms": TIME_CLIP_MS,
            "count_clip": 32, "source_count_clip": 4, "tail_clip": 8,
            "time_transform": "log1p(min(ms,120000))/log1p(120000)",
            "history": "all supplied past events; clipping does not discard old records",
            "identity": "Fabric context + peer Node equality only; never numeric identity magnitude"}
