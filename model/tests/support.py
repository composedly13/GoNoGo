from traceprep.schema import SCHEMA


def episode(rows, until=20000, intervention=None):
    """Fixture rows are explicit (time_ms, source X/Y/LOCAL/UNKNOWN, ON/OFF)."""
    events = []
    state = True
    for seq, (time_ms, source, command) in enumerate(rows, 1):
        case = source not in ("LOCAL", "UNKNOWN")
        target = command == "ON"
        events.append({
            "seq": seq, "boot_id": "sim-boot", "mono_ms": time_ms,
            "source_kind": "CASE_UNICAST" if case else source,
            "fabric_context": f"sim-fabric-{source}" if case else None,
            "peer_node_id": "1" if case else None,
            "command": command, "state_before": state, "state_after": target,
        })
        state = target
    return {"schema": SCHEMA, "episode_id": "example", "group_id": "group",
            "split": "train", "origin": "synthetic", "scenario_family": "fixture",
            "observed_until_ms": until, "intervention_ms": intervention,
            "events": events}
