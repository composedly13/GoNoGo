"""Synthetic applied-command trajectories, never live Matter observations."""
import hashlib
import random

from .schema import SCHEMA

FAMILIES = ("single_on", "repeated_same_command", "local_toggle", "single_controller_toggle",
            "slow_opposition", "opposing_pair", "delayed_opposing_pair", "local_interrupt",
            "truncated_loop", "paused_loop")


def _episode(rows, family, group, variant, split, identities, until, intervention=None):
    state = True
    events = []
    for seq, (time_ms, actor, command) in enumerate(rows, 1):
        fabric, node = identities.get(actor, (None, None))
        after = command == "ON"
        events.append({"seq": seq, "boot_id": f"sim-boot-{group}-{variant}",
                       "mono_ms": time_ms,
                       "source_kind": "LOCAL" if actor == "LOCAL" else "CASE_UNICAST",
                       "fabric_context": fabric, "peer_node_id": node,
                       "command": command, "state_before": state, "state_after": after})
        state = after
    return {"schema": SCHEMA, "episode_id": f"{group}-{variant}", "group_id": group,
            "split": split, "origin": "synthetic", "scenario_family": family,
            "observed_until_ms": until, "intervention_ms": intervention, "events": events}


def _family(rng, family, group, split):
    identities = {actor: (f"sim-fabric-{rng.getrandbits(64):016x}", str(rng.randrange(1, 65536)))
                  for actor in ("A", "B")}
    if rng.random() < 0.5:
        identities["B"] = identities["B"][0], identities["A"][1]
    start = rng.randrange(5001)
    first_gap = rng.randint(1100, 2100)
    rows = [(start, "LOCAL", "OFF"), (start + first_gap, "A", "ON")]
    count = rng.randint(6, 12)
    cutoff = None
    if family in ("opposing_pair", "delayed_opposing_pair", "truncated_loop", "paused_loop"):
        gap = rng.randint(32000, 45000) if family == "delayed_opposing_pair" else rng.randint(1100, 2100)
        rows.append((rows[-1][0] + gap, "B", "OFF"))
        prefix = list(rows)
        if family == "paused_loop":
            cutoff = rows[-1][0] + rng.randint(100, 500)
        else:
            for i in range(count):
                actor, command = ("A", "ON") if i % 2 == 0 else ("B", "OFF")
                rows.append((rows[-1][0] + rng.randint(1100, 2100), actor, command))
        until = rows[-1][0] + (rng.randint(100, 900) if family == "truncated_loop" else 20000)
        result = [_episode(rows, family, group, "continue", split, identities, until, cutoff)]
        if family in ("opposing_pair", "delayed_opposing_pair"):
            result.append(_episode(prefix, family, group, "settle", split, identities, until))
        return result
    if family == "local_interrupt":
        for actor, command in [("B", "OFF"), ("LOCAL", "ON"), ("A", "ON"), ("B", "OFF")]:
            rows.append((rows[-1][0] + rng.randint(1100, 2100), actor, command))
    elif family != "single_on":
        for i in range(count):
            command = "OFF" if i % 2 == 0 else "ON"
            actor = "B" if i % 2 == 0 else "A"
            gap = rng.randint(1100, 2100)
            if family == "repeated_same_command":
                command = "ON"
            elif family == "local_toggle":
                actor = "LOCAL"
            elif family == "single_controller_toggle":
                actor = "A"
            elif family == "slow_opposition":
                gap = rng.randint(10000, 30000)
            rows.append((rows[-1][0] + gap, actor, command))
    return [_episode(rows, family, group, "run", split, identities, rows[-1][0] + 20000)]


def generate_episodes(seed, per_family):
    if type(seed) is not int or type(per_family) is not int or per_family < 10 or per_family % 10:
        raise ValueError("seed must be integer; per-family must be a positive multiple of 10")
    episodes = []
    for family in FAMILIES:
        split_names = (["train"] * (per_family * 8 // 10) +
                       ["validation"] * (per_family // 10) + ["test"] * (per_family // 10))
        random.Random(f"{seed}:{family}:split").shuffle(split_names)
        for i, split in enumerate(split_names):
            key = f"{seed}:{family}:{i}"
            group = "g-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
            episodes.extend(_family(random.Random(key), family, group, split))
    return episodes


def demo_examples():
    identities = {"A": ("sim-demo-fabric-A", "1"), "B": ("sim-demo-fabric-B", "1")}
    start = [(0, "LOCAL", "OFF"), (1500, "A", "ON")]
    short = start + [(3000, "B", "OFF"), (4500, "A", "ON"), (6000, "B", "OFF")]
    delayed = start + [(40000, "B", "OFF"), (41500, "A", "ON"), (43000, "B", "OFF")]
    # These are illustrative unmitigated continuations. No actual Gate or LLM runs.
    return [
        _episode(start, "demo_single_on", "demo-go", "example", "test", identities, 14000),
        _episode(short, "demo_short_loop_unmitigated", "demo-short", "example", "test", identities, 18000),
        _episode(delayed, "demo_delayed_loop_unmitigated", "demo-long", "example", "test", identities, 50000),
    ]
