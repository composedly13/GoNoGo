"""Laptop smoke tests: fuzzed inputs, injected faults, restart, long runs.

Every case asserts that the hub keeps running and records what happened.
Mock devices only; nothing here is a hardware or Matter result.
"""

from __future__ import annotations

import io
import json
import queue
import random
import sqlite3
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from datetime import timedelta
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from agent import HoldRequest, HoldResolutionStatus, HoldService, InteractionEvidence  # noqa: E402
from gate import DEMO_HOLD_ACTIONS, HoldAction  # noqa: E402
from matter.automations import CommandIntent  # noqa: E402
from matter.controllers import ControllerIdentity  # noqa: E402
from model.clients import FrameDecoder, NrfInferenceClient  # noqa: E402
from rpi5.app import simulate  # noqa: E402
from rpi5.app.config import parse_settings  # noqa: E402
from rpi5.app.live import AsyncCommandSender, LiveFactories, build_live  # noqa: E402
from rpi5.app.mqtt_input import MqttMessage, parse_line, parse_sensor_value  # noqa: E402
from rpi5.app.runtime import EventBus, HubLoop, OperatorCommand  # noqa: E402
from rpi5.app.serve import build_mock_loop  # noqa: E402
from rpi5.dashboard.server import make_server  # noqa: E402
from rpi5.mocks.clock import VirtualClock  # noqa: E402
from rpi5.mocks.demo_room import MOCK_EPOCH, MOCK_FABRICS, MockLight  # noqa: E402
from rpi5.mocks.llm import ScriptedLlmBackend, run_now  # noqa: E402
from rpi5.mocks.nrf_device import MockNrfBehavior, MockNrfTransport  # noqa: E402

RNG = random.Random(20261009)
SCRATCH = ROOT / "tmp"


def random_bytes(n: int) -> bytes:
    return bytes(RNG.getrandbits(8) for _ in range(n))


class FuzzTests(unittest.TestCase):
    def setUp(self) -> None:
        SCRATCH.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(self.tmp.cleanup)

    def test_hub_survives_garbage_traces_and_records_every_receipt(self) -> None:
        clock, recorder, hub, room = simulate.build(str(Path(self.tmp.name) / "f.sqlite3"),
                                                    ai=True, llm=True)
        self.addCleanup(recorder.close)
        valid = json.loads(room.light.apply("alpha", "ON"))
        payloads = [random_bytes(RNG.randint(0, 300)) for _ in range(150)]
        for _ in range(150):  # structurally close to valid, one field broken
            doc = dict(valid)
            key = RNG.choice(list(doc))
            doc[key] = RNG.choice([None, -1, "x" * 50, 1e309, [], {}, True])
            payloads.append(json.dumps(doc).encode())
        payloads.append(b"{" * 10_000)  # deep nesting
        payloads.append(b" " * 20_000)  # oversize
        from trace.ingest import TraceValidationError, parse_esp_trace

        parseable = 0
        for payload in payloads:
            try:
                parse_esp_trace(payload)
                parseable += 1  # a mutation can hit an optional field and stay valid
            except TraceValidationError:
                pass
            hub.on_trace(payload)
        with closing(sqlite3.connect(str(Path(self.tmp.name) / "f.sqlite3"))) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM raw_receipts").fetchone()[0],
                             len(payloads))
        decisions = sum(e.kind == "decision" for e in hub.events)
        self.assertLessEqual(decisions, parseable)  # never judges an invalid payload
        self.assertLessEqual(decisions, 1)  # mutated copies share one seq: one canonical Trace

    def test_parsers_never_raise_on_garbage(self) -> None:
        decoder = FrameDecoder()
        for _ in range(300):
            decoder.feed(random_bytes(RNG.randint(0, 64)) + b"\xa5" + random_bytes(10))
            line = random_bytes(RNG.randint(0, 80)).decode("latin-1")
            self.assertIsInstance(parse_line(line), (MqttMessage, type(None)))
            self.assertIsInstance(parse_sensor_value(random_bytes(12)), (float, type(None)))

    def test_random_llm_answers_resolve_to_wait_or_allowed(self) -> None:
        clock = VirtualClock(10.0)
        answers = ['{"pattern": "one_change", "action": "pause"}', "", "null", "[]",
                   '{"pattern": "' + "가" * 500 + '", "action": "wait"}',
                   '{"action": "notify", "reason": "free text"}',
                   '{"pattern": "back_and_forth", "action": "notify"}'] + [
                       random_bytes(40).decode("latin-1") for _ in range(30)]
        for answer in answers:
            service = HoldService(ScriptedLlmBackend(clock, answer, delay_s=0.1), clock=clock,
                                  spawn=run_now)
            evidence = (InteractionEvidence(uuid4(), "CASE", "case:x", "OFF", True, False, 30.0),)
            request = HoldRequest(uuid4(), uuid4(), uuid4(), evidence, DEMO_HOLD_ACTIONS,
                                  clock(), clock() + 2.5, demo_scope=True)
            service.submit(request)
            result = service.poll(request.request_id, current_episode_id=request.episode_id,
                                  rule_no_go=False)
            self.assertIn(result.action, DEMO_HOLD_ACTIONS)
            self.assertNotEqual(result.action, HoldAction.PAUSE)
            if result.status is HoldResolutionStatus.ACCEPTED:
                # Only a known pattern with an allowed action is ever applied.
                self.assertIn('"pattern": "back_and_forth"', answer)

    def test_nrf_noise_on_the_line_never_crashes_the_client(self) -> None:
        clock = VirtualClock(0.0)
        behavior = MockNrfBehavior()
        transport = MockNrfTransport(clock, behavior)
        client = NrfInferenceClient(transport, clock=clock)
        self.assertTrue(client.handshake())
        original = transport.read

        def noisy(timeout):
            return random_bytes(RNG.randint(0, 20)) + original(timeout)

        transport.read = noisy
        for _ in range(50):
            result = client.infer(bytes(68))
            self.assertIn(result.ai_source.value, ("nrf", "unavailable"))


class FaultInjectionTests(unittest.TestCase):
    def test_listener_failure_does_not_stop_judging(self) -> None:
        SCRATCH.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            clock, recorder, hub, room = simulate.build(str(Path(tmp) / "l.sqlite3"), ai=False, llm=False)

            def broken(_event):
                raise OSError("disk full")

            hub.subscribe(broken)
            simulate.run_demo(room)
            recorder.close()
        self.assertEqual(hub.decision_counts["No-Go"], 3)
        self.assertGreater(hub.listener_errors, 0)

    def test_event_buffer_is_bounded(self) -> None:
        SCRATCH.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            clock, recorder, hub, room = simulate.build(str(Path(tmp) / "b.sqlite3"), ai=False, llm=False)
            for i in range(6000):
                hub.note("input_status", source="test", state="tick", detail=str(i))
            recorder.close()
        self.assertEqual(len(hub.events), 5000)
        self.assertEqual(hub.events[-1].seq, 6000)

    def test_restart_on_the_same_database_keeps_working(self) -> None:
        SCRATCH.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            db = str(Path(tmp) / "r.sqlite3")
            clock, recorder, hub, room = simulate.build(db, ai=False, llm=False)
            simulate.run_demo(room)
            recorder.close()
            clock, recorder, hub, room = simulate.build(db, ai=False, llm=False)  # same DB
            room.light.boot_id = "0badc0de"  # the ESP rebooted too: new boot, seq from 1
            simulate.run_demo(room)
            with closing(sqlite3.connect(db)) as conn:
                bindings = conn.execute("SELECT COUNT(*) FROM source_bindings").fetchone()[0]
                episodes = conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
            recorder.close()
        # build() re-registers the same mock bindings; the schema keeps them unique.
        self.assertEqual(bindings, 2)
        self.assertEqual(episodes, 8)
        self.assertEqual(hub.decision_counts["Hold"], 1)

    def test_replayed_old_boot_after_restart_is_recorded_but_not_judged(self) -> None:
        SCRATCH.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            db = str(Path(tmp) / "o.sqlite3")
            clock, recorder, hub, room = simulate.build(db, ai=False, llm=False)
            simulate.run_demo(room)
            first_max_seq = room.light.seq
            recorder.close()
            clock, recorder, hub, room = simulate.build(db, ai=False, llm=False)
            simulate.run_demo(room)  # same boot_id and seq numbers again
            recorder.close()
        skipped = [e for e in hub.events if e.kind == "trace_not_judged"]
        self.assertEqual(len(skipped), first_max_seq)  # every reused seq: recorded, not judged
        self.assertTrue({e.data["sequence_status"] for e in skipped} <= {"duplicate", "conflict"})
        judged = [e.data["seq"] for e in hub.events if e.kind == "trace"]
        self.assertTrue(all(seq > first_max_seq for seq in judged))

    def test_command_worker_survives_a_crashing_sink(self) -> None:
        class Flaky:
            identity = ControllerIdentity("alpha", 0xA001, 0x1001)

            def __init__(self):
                self.calls = 0

            def send(self, intent, now):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("boom")
                from matter.controllers import CommandOutcome
                return CommandOutcome(intent.intent_id, "alpha", intent.command, True, now, now)

        sender = AsyncCommandSender(Flaky(), time.monotonic)
        self.addCleanup(sender.stop)
        for _ in range(2):
            now = time.monotonic()
            sender.submit(CommandIntent(uuid4(), "A", "alpha", "ON", now, now))
        first = sender.outcomes.get(timeout=2)
        second = sender.outcomes.get(timeout=2)
        self.assertEqual((first.accepted, first.error), (False, "internal:RuntimeError"))
        self.assertTrue(second.accepted)

    def test_timed_out_operator_command_is_not_applied_later(self) -> None:
        SCRATCH.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            loop, bus, recorder, room = build_mock_loop(str(Path(tmp) / "c.sqlite3"), ai=False, llm=False)
            result = loop.submit(OperatorCommand("scene", {"scene": "B"}), timeout_s=0.05)
            self.assertEqual(result["error"], "hub_busy_not_applied")
            loop.run_once(0.0)  # the loop catches up after the timeout
            recorder.close()
        self.assertIsNone(loop.hub.scene)

    def test_ai_switch_rejects_non_boolean(self) -> None:
        SCRATCH.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            loop, bus, recorder, room = build_mock_loop(str(Path(tmp) / "a.sqlite3"), ai=True, llm=False)
            command = OperatorCommand("ai", {"enabled": "false"})
            threading.Timer(0.05, lambda: loop.run_once(0.0)).start()
            result = loop.submit(command, timeout_s=2)
            recorder.close()
        self.assertFalse(result["ok"])
        self.assertTrue(loop.hub.ai_enabled)


class FakeMqttProc:
    def __init__(self):
        self.stdout = io.StringIO("")

    def wait(self):
        time.sleep(0.05)
        return 0

    def poll(self):
        return 0

    def terminate(self):
        pass


class LiveFaultTests(unittest.TestCase):
    def setUp(self) -> None:
        SCRATCH.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        doc = tomllib.loads((ROOT / "configs" / "rpi5" / "hub.example.toml").read_text(encoding="utf-8"))
        doc["runtime"]["state_dir"] = self.tmp.name
        doc["runtime"]["ai_enabled"] = True
        doc["mqtt"]["username"] = ""
        doc["mqtt"]["password_file"] = ""
        doc["matter"]["session"] = "per_command"
        doc["matter"]["light_view"] = "trace"
        for name in ("alpha", "beta"):
            doc["controllers"][name]["fabric_context"] = MOCK_FABRICS[name][0]
        self.settings = parse_settings(doc)
        self.clock = VirtualClock(50.0)
        self.plugged = False
        self.behavior = MockNrfBehavior()

        def serial(device, baud):
            if not self.plugged:
                raise FileNotFoundError(device)
            return MockNrfTransport(self.clock, self.behavior)

        self.live = build_live(self.settings, LiveFactories(
            popen=lambda argv, **kw: FakeMqttProc(), chip_tool_runner=lambda a, t: (0, ""),
            serial=serial), clock=self.clock)
        self.live.hub._utc = lambda: MOCK_EPOCH + timedelta(seconds=self.clock())
        self.addCleanup(self.cleanup)

    def cleanup(self) -> None:
        self.live.close()
        self.tmp.cleanup()

    def test_one_bad_message_does_not_drop_the_rest_of_the_batch(self) -> None:
        light = MockLight(self.clock, on=True)
        good = light.apply("LOCAL", "OFF")
        original = self.live.router.route

        def route(message):
            if message.payload == b"BOOM":
                raise RuntimeError("router fault")
            return original(message)

        self.live.router.route = route
        for payload in (b"BOOM", good):
            self.live.subscriber.messages.put(MqttMessage("gonogo/v1/esp32s3-a1b2c3/trace", payload))
        self.live.step(0.0)
        self.assertEqual(self.live.input_errors, 1)
        self.assertEqual(sum(e.kind == "decision" for e in self.live.hub.events), 1)

    def test_nrf_plugged_in_late_then_unplugged_then_back(self) -> None:
        self.assertIsNone(self.live.nrf)
        self.clock.advance(6)
        self.live.step(0.0)  # still absent
        self.plugged = True
        self.clock.advance(6)
        self.live.step(0.0)
        self.assertTrue(self.live.nrf.ready)
        self.assertTrue(self.live.hub.ai_enabled)
        self.behavior.offline = True  # unplug
        self.assertEqual(self.live.nrf.infer(bytes(68)).failure, "io_error")
        self.behavior.offline = False
        self.clock.advance(6)
        self.live.step(0.0)  # reopen + handshake
        self.assertTrue(self.live.nrf.ready)
        states = [e.data["state"] for e in self.live.hub.events
                  if e.kind == "input_status" and e.data.get("source") == "nrf"]
        self.assertEqual(states[:1], ["unavailable"])
        self.assertIn("ready", states)

    def test_esp_status_and_device_health_reach_the_snapshot(self) -> None:
        self.live.subscriber.messages.put(MqttMessage("gonogo/v1/esp32s3-a1b2c3/status", b'{"online": false}'))
        self.live.subscriber.messages.put(MqttMessage("gonogo/v1/esp32s3-ffffff/status", b"garbage"))
        self.live.step(0.0)
        devices = self.live.hub.snapshot()["devices"]
        heard = [r for r in devices["esp"] if r["device_id"] == "esp32s3-a1b2c3"]
        self.assertEqual([r["health"] for r in heard], ["offline"])
        self.assertNotIn("esp32s3-ffffff", [r["device_id"] for r in devices["esp"]])  # garbage
        self.assertIn("mqtt", devices)


class DashboardFaultTests(unittest.TestCase):
    def setUp(self) -> None:
        SCRATCH.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        ready = threading.Event()

        def run_hub():
            self.loop, self.bus, self.recorder, self.room = build_mock_loop(
                str(Path(self.tmp.name) / "d.sqlite3"), ai=True, llm=True)
            ready.set()
            try:
                self.loop.run()
            finally:
                self.recorder.close()

        self.runner = threading.Thread(target=run_hub, daemon=True)
        self.runner.start()
        ready.wait(5)
        self.server = make_server(self.loop, self.bus, host="127.0.0.1", port=0,
                                  operator_token="tok", mock_controls=True)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.loop.stop()
        self.runner.join(timeout=2)
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def post_raw(self, data: bytes, headers: dict) -> int:
        request = urllib.request.Request(self.base + "/api/command", data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status
        except urllib.error.HTTPError as err:
            return err.code

    def test_hostile_requests_get_4xx_and_the_hub_keeps_running(self) -> None:
        h = {"X-Operator-Token": "tok", "Content-Type": "application/json"}
        cases = [b"", b"not json", b"[]", b'{"name": 5}', b'{"args": {}}',
                 b'{"name": "scene", "args": []}', b'{"name": "scene", "args": {"scene": null}}',
                 b"x" * 5000, json.dumps({"name": "ai", "args": {"enabled": 1}}).encode(),
                 "{\"name\": \"é\"}".encode()]
        for body in cases:
            with self.subTest(body=body[:30]):
                status = self.post_raw(body, h) if body else self.post_raw(b"{}", {**h, "Content-Length": "0"})
                self.assertGreaterEqual(status, 400)
                self.assertLess(status, 500)
        self.assertEqual(self.post_raw(b'{"name":"scene","args":{"scene":"A"}}', h), 200)
        with urllib.request.urlopen(self.base + "/api/state", timeout=3) as response:
            self.assertEqual(json.loads(response.read())["scene"], "A")
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(self.base + "/../../etc/passwd", timeout=3)
        self.assertEqual(err.exception.code, 404)

    def test_slow_viewer_is_dropped_and_others_keep_streaming(self) -> None:
        bus = self.bus
        slow, _ = bus.subscribe()
        for i in range(1100):  # overflow the slow client's queue
            bus.publish({"type": "event", "event": {"kind": "tick", "i": i}})
        self.assertFalse(bus.is_subscribed(slow))
        fast, replay = bus.subscribe()
        self.assertLessEqual(len(replay), 300)
        bus.publish({"type": "state", "state": {}})
        self.assertEqual(fast.get(timeout=1)["type"], "state")

    def test_many_viewers_at_once(self) -> None:
        streams = [urllib.request.urlopen(self.base + "/events", timeout=3) for _ in range(12)]
        try:
            for stream in streams:
                self.assertTrue(stream.readline().startswith(b"data: "))
        finally:
            for stream in streams:
                stream.close()


if __name__ == "__main__":
    unittest.main()
