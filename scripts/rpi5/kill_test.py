"""Source Attribution Kill Test (P0): A -> B -> A repeated, compare sent vs received Source.

    sudo systemctl stop gonogo-hub      # the test owns chip-tool and MQTT while it runs
    python scripts/rpi5/kill_test.py --config /etc/gonogo/hub.toml --cycles 30 \
        --mirror /dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_<mac>-if00

For every Command a Controller sends, exactly one CASE Trace must arrive whose
``fabric_context`` + ``case_peer_node_id`` match *that* Controller. Pass =
misattributed 0 and missing 0 (baseline section 7). The JSON report keeps
every raw Trace so the result can be audited; it does not change any config.
Setting ``runtime.source_attribution = "p0_verified"`` stays a human decision
recorded in the experiment ledger.

Contract 6.4 also compares the ESP's own USB mirror (``TRACE {json}`` lines,
contract 5.1.8) with what arrived over MQTT, keyed by ``(device_id, boot_id,
seq)``: a Trace the device printed but MQTT never delivered is a loss the
MQTT side alone cannot see. Without ``--mirror`` the report says
``contract_6_4 = "mqtt_only"``.

Agreed alternative to the USB mirror (issue #15): ``--device-counters`` compares the
light's own status counters before and after the run. Its ``last_seq`` must advance by
exactly the Traces that arrived, ``trace_dropped`` must not move, ``boot_id`` must
not change, and ``button_presses`` must advance by exactly the LOCAL Traces. With
``--local-count N`` the run ends with a LOCAL phase: someone presses the wall
switch N times while the tool waits (contract 6.5).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from matter.automations import CommandIntent  # noqa: E402
from matter.controllers import CommandOutcome  # noqa: E402
from trace.ingest import TraceValidationError, parse_esp_trace  # noqa: E402

Send = Callable[[str, str], CommandOutcome]
Collect = Callable[[float], list[tuple[float, bytes]]]
MIRROR_PREFIX = b"TRACE "
MIRROR_FIELDS = ("source_class", "fabric", "peer", "command")


@dataclass
class Step:
    index: int
    cycle: int
    controller: str
    command: str
    sent_at: float
    accepted: bool
    send_error: str | None
    traces: list[dict] = field(default_factory=list)
    verdict: str = "pending"


def _trace_view(arrived: float, payload: bytes) -> dict:
    view = {"arrived_s": round(arrived, 3), "hex": payload.hex()}
    try:
        trace = parse_esp_trace(payload)
    except TraceValidationError as exc:
        view["invalid"] = str(exc)
        return view
    f = trace.fields
    view.update(source_class=f["source_class"], fabric=f["fabric_context"],
                peer=f.get("case_peer_node_id"), command=f["command_kind"],
                device=trace.device_id, boot=trace.boot_id, seq=trace.seq)
    return view


def mirror_payloads(lines: Iterable[bytes]) -> list[bytes]:
    """Trace JSON from ESP USB console lines; other log lines are skipped."""

    out = []
    for line in lines:
        at = line.find(MIRROR_PREFIX)
        if at >= 0:
            out.append(line[at + len(MIRROR_PREFIX):].strip())
    return out


class LineSplitter:
    """Bytes in, complete lines out (the console splits writes arbitrarily)."""

    def __init__(self, limit: int = 8192) -> None:
        self._buffer = b""
        self._limit = limit
        self.overflows = 0

    def feed(self, data: bytes) -> list[bytes]:
        self._buffer += data
        *lines, self._buffer = self._buffer.split(b"\n")
        if len(self._buffer) > self._limit:  # no newline in sight: drop it, but count it
            self._buffer = b""
            self.overflows += 1
        return [line.rstrip(b"\r") for line in lines]


class MirrorReader:
    """Read the ESP USB console on a thread; keep complete lines until drained."""

    def __init__(self, transport) -> None:
        self._transport = transport
        self.splitter = LineSplitter()
        self._lines: list[bytes] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="kill-test-mirror", daemon=True)
        self.error: str | None = None

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                data = self._transport.read(0.2)
            except OSError as exc:
                self.error = f"{exc.__class__.__name__}: {exc}"
                return
            if data:
                lines = self.splitter.feed(data)
                with self._lock:
                    self._lines.extend(lines)

    def drain(self) -> list[bytes]:
        with self._lock:
            lines, self._lines = self._lines, []
        return lines

    def stop(self) -> list[bytes]:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(2.0)
        return self.drain()


def compare_mirror(received: list[dict], printed: list[bytes]) -> dict:
    """Contract 6.4: the device's USB mirror and MQTT must hold the same Traces and Sources."""

    device: dict[tuple, dict] = {}
    invalid = 0
    for payload in printed:
        view = _trace_view(0.0, payload)
        if "invalid" in view:
            invalid += 1
            continue
        device.setdefault((view["device"], view["boot"], view["seq"]), view)
    mqtt = {(v["device"], v["boot"], v["seq"]): v for v in received if "invalid" not in v}
    missing_in_mqtt = sorted(device.keys() - mqtt.keys())
    missing_in_mirror = sorted(mqtt.keys() - device.keys())
    mismatched = sorted(k for k in device.keys() & mqtt.keys()
                        if any(device[k][f] != mqtt[k][f] for f in MIRROR_FIELDS))
    # A seq hole in what the device itself printed: lost before either path.
    seqs: dict[tuple, list[int]] = {}
    for dev, boot, seq in device:
        seqs.setdefault((dev, boot), []).append(seq)
    device_gaps = sum(max(v) - min(v) + 1 - len(v) for v in seqs.values())
    return {
        "checked": True,
        "passed": not (missing_in_mqtt or missing_in_mirror or mismatched or invalid
                       or device_gaps),
        "mirror_traces": len(device),
        "mqtt_traces": len(mqtt),
        "missing_in_mqtt": [list(k) for k in missing_in_mqtt],
        "missing_in_mirror": [list(k) for k in missing_in_mirror],
        "source_mismatch": [list(k) for k in mismatched],
        "mirror_invalid": invalid,
        "device_seq_gaps": device_gaps,
    }


def compare_counters(start: dict | None, end: dict | None, received: list[dict],
                     local_expected: int | None = None) -> dict:
    """Device-side counters vs what arrived (alternative to the USB mirror, issue #15).

    ``start``/``end``: the light's status documents before and after the run.
    ``received``: unique Trace views that arrived over MQTT during the run.
    """

    if not start or not end:
        return {"checked": True, "passed": False, "error": "no status from the light before or after"}
    boot = start.get("boot_id")
    mine = [v for v in received if "invalid" not in v and v.get("boot") == (boot or "").lower()]
    local = sum(v.get("source_class") == "LOCAL" for v in mine)
    out = {"checked": True, "device": start.get("device_id"), "boot_same": end.get("boot_id") == boot,
           "seq_delta": None, "traces_received": len(mine), "dropped_delta": None,
           "button_delta": None, "local_received": local, "local_expected": local_expected}
    if type(start.get("last_seq")) is int and type(end.get("last_seq")) is int:
        out["seq_delta"] = end["last_seq"] - start["last_seq"]
    if type(start.get("trace_dropped")) is int and type(end.get("trace_dropped")) is int:
        out["dropped_delta"] = end["trace_dropped"] - start["trace_dropped"]
    if type(start.get("button_presses")) is int and type(end.get("button_presses")) is int:
        out["button_delta"] = end["button_presses"] - start["button_presses"]
    out["passed"] = bool(
        out["boot_same"] and out["seq_delta"] == len(mine) and out["dropped_delta"] == 0
        and (out["button_delta"] is None or out["button_delta"] == local)
        and (local_expected is None or local >= local_expected))
    return out


def run_kill_test(
    *, send: Send, collect: Collect, expected: dict[str, tuple[str, str]], cycles: int,
    gap_s: float, clock: Callable[[], float] = time.monotonic,
    pattern: tuple[tuple[str, str], ...] = (("A", "ON"), ("B", "OFF"), ("A", "ON")),
    alias_to_controller: dict[str, str] | None = None,
    mirror: Callable[[], list[bytes]] | None = None,
) -> dict:
    """Send the pattern ``cycles`` times; assign Traces arriving in each gap to that Command.

    ``mirror`` returns the ESP USB console lines seen during the run (contract 6.4).
    """

    names = alias_to_controller or {"A": "alpha", "B": "beta"}
    steps: list[Step] = []
    other: list[dict] = []
    seen_keys: set[tuple] = set()
    received: list[dict] = []
    duplicates = 0
    index = 0
    for cycle in range(1, cycles + 1):
        for alias, command in pattern:
            controller = names[alias]
            started = clock()
            outcome = send(controller, command)
            step = Step(index, cycle, controller, command, started, outcome.accepted, outcome.error)
            index += 1
            for arrived, payload in collect(gap_s):
                view = _trace_view(arrived, payload)
                key = (view.get("device"), view.get("boot"), view.get("seq"))
                if None not in key and key in seen_keys:
                    duplicates += 1
                    continue
                seen_keys.add(key)
                received.append(view)
                if view.get("source_class") == "CASE":
                    step.traces.append(view)
                else:
                    other.append(view)
            fabric, peer = expected[controller]
            if not step.traces:
                step.verdict = "missing"
            elif len(step.traces) > 1:
                step.verdict = "extra"
            elif (step.traces[0]["fabric"], step.traces[0]["peer"]) != (fabric, peer):
                step.verdict = "misattributed"
            elif step.traces[0]["command"] != command:
                step.verdict = "wrong_command"
            else:
                step.verdict = "ok"
            steps.append(step)

    verdicts = {v: sum(s.verdict == v for s in steps) for v in
                ("ok", "missing", "misattributed", "extra", "wrong_command")}
    usb = (compare_mirror(received, mirror_payloads(mirror())) if mirror is not None
           else {"checked": False})
    return {
        "passed": verdicts["misattributed"] == 0 and verdicts["missing"] == 0
                  and verdicts["extra"] == 0 and verdicts["wrong_command"] == 0
                  and all(s.accepted for s in steps) and usb.get("passed", True),
        "contract_6_4": "mqtt+usb" if usb["checked"] else "mqtt_only",
        "mirror": usb,
        "commands": len(steps),
        "verdicts": verdicts,
        "send_failures": sum(not s.accepted for s in steps),
        "duplicates_ignored": duplicates,
        "non_case_traces": len(other),
        "steps": [asdict(s) for s in steps],
        "other_traces": other,
    }


def main(argv: list[str] | None = None) -> int:
    from matter.controllers import ChipToolSession, ControllerIdentity
    from rpi5.app.config import load_settings
    from rpi5.app.mqtt_input import MosquittoSubscriber, topic_matches

    parser = argparse.ArgumentParser(description="Source Attribution Kill Test (A->B->A)")
    parser.add_argument("--config", required=True)
    parser.add_argument("--cycles", type=int, default=30)
    parser.add_argument("--gap", type=float, default=2.0, help="seconds to wait after each Command")
    parser.add_argument("--out", help="report path (default: <state_dir>/p0/kill-test-<utc>.json)")
    parser.add_argument("--mirror", help="ESP USB console for contract 6.4 (/dev/serial/by-id/...)")
    parser.add_argument("--mirror-baud", type=int, default=115200)
    parser.add_argument("--device-counters", action="store_true",
                        help="compare the light's status counters (agreed alternative to --mirror)")
    parser.add_argument("--local-count", type=int, help="LOCAL phase: wall switch presses to expect")
    parser.add_argument("--local-wait", type=float, default=120.0, help="LOCAL phase time limit (s)")
    args = parser.parse_args(argv)

    settings = load_settings(args.config)
    expected = {}
    for c in settings.controllers:
        if not c.fabric_context:
            print(f"controller {c.name}: fabric_context is empty; fill it from commissioning first")
            return 2
        expected[c.name] = (c.fabric_context.upper(), c.peer_node_hex)
    state = Path(settings.runtime.state_dir)
    sessions = {}
    for c in settings.controllers:
        identity = ControllerIdentity(c.name, c.controller_node_id, c.light_node_id, c.endpoint,
                                      str(state / c.storage_dir) if c.storage_dir else None)
        session = ChipToolSession(identity, binary=settings.matter.chip_tool,
                                  command_timeout_s=settings.matter.command_timeout_s)
        session.start()
        sessions[c.name] = session
    topics = [settings.mqtt.trace_topic]
    if args.device_counters:
        topics.append(settings.mqtt.status_topic)
    subscriber = MosquittoSubscriber(settings.mqtt, topics)
    statuses: dict[str, tuple[float, dict]] = {}  # device -> (arrived, latest status)

    def drain_traces() -> list[tuple[float, bytes]]:
        out = []
        for m in subscriber.drain():
            if topic_matches(settings.mqtt.trace_topic, m.topic):
                out.append((time.monotonic(), m.payload))
            elif args.device_counters and topic_matches(settings.mqtt.status_topic, m.topic):
                try:
                    doc = json.loads(m.payload.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if isinstance(doc, dict) and len(m.topic.split("/")) >= 3:
                    statuses[m.topic.split("/")[2]] = (time.monotonic(), doc)
        return out
    subscriber.start()
    reader = None
    if args.mirror:
        from model.clients.serial_posix import PosixSerialTransport

        port = PosixSerialTransport(args.mirror, baud=args.mirror_baud, lower_modem_lines=True)
        print(f"mirror {args.mirror}: DTR/RTS lowered={port.modem_lines_lowered}")
        reader = MirrorReader(port)
        reader.start()
    time.sleep(2.0)  # let sessions, the subscriber, and the mirror settle
    drain_traces()  # discard old Traces; keep the retained status as the start counters
    start_statuses = {d: doc for d, (_, doc) in statuses.items()}
    if reader is not None:
        reader.drain()

    def mirror() -> list[bytes]:
        time.sleep(0.5)  # the last Trace's USB line may trail its MQTT publish
        return reader.stop()

    def send(controller: str, command: str) -> CommandOutcome:
        alias = next(c.alias for c in settings.controllers if c.name == controller)
        intent = CommandIntent(uuid4(), alias, controller, command, 0.0, time.monotonic())
        return sessions[controller].send(intent, time.monotonic())

    def collect(gap: float) -> list[tuple[float, bytes]]:
        time.sleep(gap)
        return drain_traces()

    names = {c.alias: c.name for c in settings.controllers}
    try:
        result = run_kill_test(send=send, collect=collect, expected=expected, cycles=args.cycles,
                               gap_s=args.gap, alias_to_controller=names,
                               mirror=mirror if reader is not None else None)
        received = [t for s in result["steps"] for t in s["traces"]] + list(result["other_traces"])
        seen = {(v.get("device"), v.get("boot"), v.get("seq")) for v in received}

        def take(gap: float) -> int:
            """Collect for ``gap`` s; keep every new Trace (none may be dropped). LOCAL count."""

            local_new = 0
            for arrived, payload in collect(gap):
                view = _trace_view(arrived, payload)
                key = (view.get("device"), view.get("boot"), view.get("seq"))
                if None not in key and key in seen:
                    result["duplicates_ignored"] += 1
                    continue
                seen.add(key)
                received.append(view)
                result["other_traces"].append(view)
                local_new += view.get("source_class") == "LOCAL"
            return local_new

        if args.local_count:
            print(f"LOCAL phase: press the wall switch {args.local_count} times now "
                  f"(waiting up to {args.local_wait:.0f} s)", flush=True)
            deadline = time.monotonic() + args.local_wait
            local = 0
            while time.monotonic() < deadline and local < args.local_count:
                local += take(1.0)
            print(f"LOCAL phase: {local} LOCAL Traces (extra presses after this still count)",
                  flush=True)
        if args.device_counters:
            device = next((v["device"] for v in received if v.get("device")), None)
            ended = time.monotonic()
            # Wait for a status sent after the run (every 10 s on the light).
            while time.monotonic() - ended < 25 and not (
                    device in statuses and statuses[device][0] > ended + 0.5):
                take(1.0)  # Traces still arriving (e.g. an 11th press) are counted, not dropped
            end_status = statuses.get(device, (0.0, None))[1] if device else None
            counters = compare_counters(start_statuses.get(device), end_status, received,
                                        args.local_count)
            result["device_counters"] = counters
            result["passed"] = bool(result["passed"] and counters["passed"])
            if not result["mirror"]["checked"]:
                result["contract_6_4"] = "mqtt+device_counters"
        if args.local_count:
            local_total = sum(v.get("source_class") == "LOCAL" for v in received)
            result["local"] = {"expected_at_least": args.local_count, "received": local_total}
            result["passed"] = bool(result["passed"] and local_total >= args.local_count)
        result["non_case_traces"] = len(result["other_traces"])
    finally:
        subscriber.stop()
        if reader is not None:
            reader.stop()
        for session in sessions.values():
            session.stop()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path(args.out) if args.out else state / "p0" / f"kill-test-{stamp}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    result["meta"] = {
        "utc": stamp, "cycles": args.cycles, "gap_s": args.gap,
        "config_sha256": hashlib.sha256(Path(args.config).read_bytes()).hexdigest(),
        "expected": {k: {"fabric": v[0], "peer": v[1]} for k, v in expected.items()},
        "note": "Evidence candidate for the experiment ledger; does not change any config.",
    }
    if reader is not None:
        result["meta"]["mirror"] = {"device": args.mirror, "error": reader.error,
                                    "modem_lines_lowered": port.modem_lines_lowered,
                                    "line_overflows": reader.splitter.overflows}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{'PASS' if result['passed'] else 'FAIL'}  commands={result['commands']}  "
          f"verdicts={result['verdicts']}  send_failures={result['send_failures']}  "
          f"6.4={result['contract_6_4']}  report={out}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
