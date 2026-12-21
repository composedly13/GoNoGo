"""Measure the demo sensors and propose automation thresholds (PR #11 S11).

Run on the Pi next to the live hub (it is a second, read-only MQTT subscriber).
Collect each phase while the room is held in that state, then ask for a proposal:

    python scripts/rpi5/calibrate_sensors.py --config ~/gonogo/config/hub.toml --sensor lux --label off
    python scripts/rpi5/calibrate_sensors.py --config ~/gonogo/config/hub.toml --sensor lux --label on
    python scripts/rpi5/calibrate_sensors.py --config ~/gonogo/config/hub.toml --sensor pressure --label empty
    python scripts/rpi5/calibrate_sensors.py --config ~/gonogo/config/hub.toml --sensor pressure --label lying
    python scripts/rpi5/calibrate_sensors.py --config ~/gonogo/config/hub.toml --propose

Only usable values count (``parse_sensor_reading``); null, malformed and out-of-range
messages are counted separately. Results go to ``<state_dir>/calibration/sensors.json``.
The proposal is printed as a ``[automation]`` snippet; nothing changes ``hub.toml``.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

PHASES = {"lux": ("off", "on"), "pressure": ("empty", "lying")}
MIN_SAMPLES = 20  # 4 s at 5 Hz


def summarize(values: list[float]) -> dict:
    ordered = sorted(values)

    def pct(p: float) -> float:
        return ordered[min(len(ordered) - 1, max(0, round(p * (len(ordered) - 1))))]

    return {"n": len(ordered), "min": ordered[0], "p05": pct(0.05), "median": statistics.median(ordered),
            "p95": pct(0.95), "max": ordered[-1]}


def _nice(value: float) -> float:
    """Round a threshold to a readable step (1, 5, 10, 50 ...) without crossing far."""

    step = 1 if value < 50 else 5 if value < 200 else 10 if value < 1000 else 50
    return float(round(value / step) * step)


def propose(phases: dict[str, dict]) -> dict:
    """Thresholds from measured phases; refuses when the two states overlap.

    Lux (automation A, dark -> ON): low = p95 of "off", high = p05 of "on".
      dark_at_or_below = low + 25 % of the gap, bright_at_or_above = low + 50 %.
      The light-to-lux check needs a change of at least 30 % of (on median - off median).
    Pressure (automation B, lying -> OFF): low = max of "empty" (spikes included),
      high = p05 of "lying". up_at_or_below = low + 25 % of the gap,
      lying_at_or_above = low + 50 %.
    Hysteresis keeps a band between the two thresholds; settle/debounce stay as configured.
    """

    out: dict = {"ok": True, "notes": []}
    lux_off, lux_on = phases.get("lux:off"), phases.get("lux:on")
    if lux_off and lux_on:
        low, high = lux_off["p95"], lux_on["p05"]
        gap = high - low
        if gap <= 0:
            out["ok"] = False
            out["notes"].append(f"lux: off p95 {low} >= on p05 {high}; move the sensor or shade the box")
        else:
            out["dark_at_or_below_lux"] = _nice(low + 0.25 * gap)
            out["bright_at_or_above_lux"] = _nice(low + 0.50 * gap)
            out["light_check_min_delta_lux"] = _nice(0.3 * (lux_on["median"] - lux_off["median"]))
            if gap < 50:
                out["notes"].append(f"lux: gap only {gap:.0f} lux; small shadows may flip it")
    else:
        out["notes"].append("lux: measure both 'off' and 'on'")
    empty, lying = phases.get("pressure:empty"), phases.get("pressure:lying")
    if empty and lying:
        low, high = empty["max"], lying["p05"]
        gap = high - low
        if gap <= 0:
            out["ok"] = False
            out["notes"].append(f"pressure: empty max {low} >= lying p05 {high}; "
                                "check the doll position or the divider resistor")
        else:
            out["up_at_or_below"] = _nice(low + 0.25 * gap)
            out["lying_at_or_above"] = _nice(low + 0.50 * gap)
            if high >= 4095:
                out["notes"].append("pressure: lying saturates the ADC; a larger divider gives headroom")
    else:
        out["notes"].append("pressure: measure both 'empty' and 'lying'")
    return out


def snippet(proposal: dict) -> str:
    keys = ("dark_at_or_below_lux", "bright_at_or_above_lux", "lying_at_or_above", "up_at_or_below")
    lines = ["[automation]  # proposed from calibration; review before use"]
    lines += [f"{k} = {proposal[k]}" for k in keys if k in proposal]
    return "\n".join(lines)


def collect(settings, sensor: str, seconds: float) -> tuple[list[float], dict]:
    from rpi5.app.mqtt_input import MosquittoSubscriber, parse_sensor_reading, topic_matches

    topic = settings.mqtt.lux_topic if sensor == "lux" else settings.mqtt.pressure_topic
    subscriber = MosquittoSubscriber(settings.mqtt, [topic])
    subscriber.start()
    values: list[float] = []
    problems: dict[str, int] = {}
    deadline = time.monotonic() + seconds
    try:
        while time.monotonic() < deadline:
            time.sleep(0.2)
            for message in subscriber.drain():
                if not topic_matches(topic, message.topic):
                    continue
                reading = parse_sensor_reading(message.payload, sensor)
                if reading.value is not None:
                    values.append(reading.value)
                else:
                    problems[reading.problem] = problems.get(reading.problem, 0) + 1
    finally:
        subscriber.stop()
    return values, problems


def main(argv: list[str] | None = None) -> int:
    from rpi5.app.config import load_settings

    parser = argparse.ArgumentParser(description="Sensor calibration for automations A/B")
    parser.add_argument("--config", required=True)
    parser.add_argument("--sensor", choices=sorted(PHASES))
    parser.add_argument("--label", help="phase: lux off|on, pressure empty|lying")
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--propose", action="store_true")
    args = parser.parse_args(argv)

    settings = load_settings(args.config)
    report_path = Path(settings.runtime.state_dir) / "calibration" / "sensors.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {"phases": {}}

    if not args.propose:
        if args.sensor is None or args.label not in PHASES[args.sensor]:
            parser.error("give --sensor and a --label from: "
                         + "; ".join(f"{k} {'|'.join(v)}" for k, v in PHASES.items()))
        print(f"collecting {args.sensor}:{args.label} for {args.seconds:.0f} s - hold the room in that state")
        values, problems = collect(settings, args.sensor, args.seconds)
        if len(values) < MIN_SAMPLES:
            print(f"only {len(values)} usable values (problems {problems}); is the board publishing?")
            return 1
        stats = summarize(values)
        stats.update(problems=problems, utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        report["phases"][f"{args.sensor}:{args.label}"] = stats
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(stats))
        return 0

    for name, stats in sorted(report["phases"].items()):
        print(f"{name:16} n={stats['n']:4} min={stats['min']:.1f} p05={stats['p05']:.1f} "
              f"median={stats['median']:.1f} p95={stats['p95']:.1f} max={stats['max']:.1f} "
              f"problems={stats.get('problems') or {}}")
    proposal = propose(report["phases"])
    report["proposal"] = proposal
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    for note in proposal["notes"]:
        print("note:", note)
    print(snippet(proposal))
    return 0 if proposal["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
