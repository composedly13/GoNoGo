from dataclasses import dataclass
from .schema import validate_episode

POLICY_NAME = "future-repeat-experiment-v1"
INPUT_FIELDS = ("source_kind", "fabric_context", "peer_node_id", "command",
                "state_before", "state_after")


@dataclass(frozen=True)
class LabelPolicy:
    horizon_ms: int = 6000
    max_gap_ms: int = 2500

    def __post_init__(self):
        if any(type(value) is not int or value <= 0
               for value in (self.horizon_ms, self.max_gap_ms)):
            raise ValueError("label intervals must be positive integer milliseconds")


def source_key(event):
    return event["fabric_context"], event["peer_node_id"]


def label_at(episode, index, policy):
    """Future observational outcome, not Go/No-Go/Hold or confidence."""
    errors = validate_episode(episode)
    if errors:
        raise ValueError("; ".join(errors))
    events = episode["events"]
    if type(index) is not int or not 0 <= index < len(events):
        raise ValueError("anchor index outside episode")
    anchor = events[index]["mono_ms"]
    deadline = anchor + policy.horizon_ms
    cutoff = episode["intervention_ms"]
    if cutoff is not None and cutoff <= anchor:
        return {"value": None, "reason": "after_intervention"}
    changes = []
    unknown_source = False
    for event in events[index:]:
        time_ms = event["mono_ms"]
        if time_ms > deadline or (cutoff is not None and time_ms >= cutoff):
            break
        kind = event["source_kind"]
        if kind != "CASE_UNICAST":
            changes.clear()
            unknown_source |= kind == "UNKNOWN"
            continue
        if event["state_before"] == event["state_after"]:
            continue
        if changes and time_ms - changes[-1]["mono_ms"] > policy.max_gap_ms:
            changes.clear()
        changes.append(event)
        changes = changes[-3:]
        if len(changes) == 3:
            x, y, z = changes
            if (source_key(x) == source_key(z) != source_key(y) and
                    x["state_after"] == z["state_after"] != y["state_after"] and
                    time_ms > anchor):
                return {"value": 1, "reason": "observed_repeat"}
    if unknown_source:
        return {"value": None, "reason": "unknown_source"}
    if cutoff is not None and cutoff <= deadline:
        return {"value": None, "reason": "intervention"}
    if episode["observed_until_ms"] < deadline:
        return {"value": None, "reason": "incomplete_future"}
    return {"value": 0, "reason": "observed_nonrepeat"}


def make_sample(episode, index, policy):
    target = label_at(episode, index, policy)
    anchor = episode["events"][index]["mono_ms"]
    history = [{**{key: event[key] for key in INPUT_FIELDS},
                "age_ms": anchor - event["mono_ms"]}
               for event in episode["events"][:index + 1]]
    return {"sample_id": f"{episode['episode_id']}:{index + 1}",
            "episode_id": episode["episode_id"], "group_id": episode["group_id"],
            "origin": episode["origin"], "anchor_seq": index + 1,
            "label_policy": POLICY_NAME, "input": history, "target": target}
