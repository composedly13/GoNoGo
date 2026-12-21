SCHEMA = "gonogo-trace-prep-v1"
SPLITS = ("train", "validation", "test")
EVENT_FIELDS = ("seq", "boot_id", "mono_ms", "source_kind", "fabric_context",
                "peer_node_id", "command", "state_before", "state_after")
EPISODE_FIELDS = {"schema", "episode_id", "group_id", "split", "origin",
                  "scenario_family", "observed_until_ms", "intervention_ms", "events"}


def nonempty_text(value):
    return isinstance(value, str) and bool(value.strip())


def nonnegative_int(value):
    return type(value) is int and value >= 0


def validate_episode(episode):
    """Validate local synthetic episodes. Real acquisition needs its own adapter."""
    if not isinstance(episode, dict) or set(episode) != EPISODE_FIELDS:
        return ["episode fields do not match local schema"]
    errors = []
    if episode["schema"] != SCHEMA or episode["origin"] != "synthetic":
        errors.append("expected local synthetic schema/origin")
    for field in ("episode_id", "group_id", "scenario_family"):
        if not nonempty_text(episode[field]):
            errors.append(f"invalid {field}")
    if episode["split"] not in SPLITS:
        errors.append("invalid split")
    end = episode["observed_until_ms"]
    cutoff = episode["intervention_ms"]
    if not nonnegative_int(end):
        errors.append("invalid observed_until_ms")
    if cutoff is not None and (not nonnegative_int(cutoff) or
                               (nonnegative_int(end) and cutoff > end)):
        errors.append("invalid intervention_ms")
    events = episode["events"]
    if not isinstance(events, list) or not events:
        return errors + ["events must be a nonempty list"]
    previous = None
    boot = None
    for seq, event in enumerate(events, 1):
        prefix = f"event {seq}: "
        if not isinstance(event, dict) or set(event) != set(EVENT_FIELDS):
            errors.append(prefix + "fields do not match local schema")
            continue
        if type(event["seq"]) is not int or event["seq"] != seq:
            errors.append(prefix + "sequence gap or duplicate")
        time_ms = event["mono_ms"]
        if not nonnegative_int(time_ms):
            errors.append(prefix + "invalid mono_ms")
        elif nonnegative_int(end) and time_ms > end:
            errors.append(prefix + "event after observation end")
        if not nonempty_text(event["boot_id"]):
            errors.append(prefix + "invalid boot_id")
        if boot is None:
            boot = event["boot_id"]
        elif event["boot_id"] != boot:
            errors.append(prefix + "boot changed inside episode")
        for field in ("state_before", "state_after"):
            if type(event[field]) is not bool:
                errors.append(prefix + f"{field} must be boolean")
        if event["command"] not in ("ON", "OFF"):
            errors.append(prefix + "invalid command")
        elif event["state_after"] is not (event["command"] == "ON"):
            errors.append(prefix + "applied command and state_after disagree")
        kind = event["source_kind"]
        if kind == "CASE_UNICAST":
            if not all(nonempty_text(event[k]) for k in ("fabric_context", "peer_node_id")):
                errors.append(prefix + "CASE requires fabric context and peer node")
        elif kind in ("LOCAL", "UNKNOWN"):
            if event["fabric_context"] is not None or event["peer_node_id"] is not None:
                errors.append(prefix + "non-CASE source cannot assert CASE identity")
        else:
            errors.append(prefix + "unsupported source_kind")
        if previous is not None:
            if nonnegative_int(time_ms) and nonnegative_int(previous["mono_ms"]) and time_ms <= previous["mono_ms"]:
                errors.append(prefix + "time must increase strictly")
            if event["state_before"] is not previous["state_after"]:
                errors.append(prefix + "broken state continuity")
        previous = event
    return errors
