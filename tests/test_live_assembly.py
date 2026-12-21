"""Live assembly on a laptop: fake mosquitto_sub, fake chip-tool, no nRF/LLM.

Proves the wiring (MQTT -> hub, sensors -> automations, intents -> chip-tool
argv on worker threads, unverified Source never pauses A). Not a device test.
"""

from __future__ import annotations

import io
import sys
import tempfile
import time
import tomllib
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from rpi5.app.config import parse_settings  # noqa: E402
from rpi5.app.live import LiveFactories, build_live  # noqa: E402
from rpi5.app.mqtt_input import MqttMessage  # noqa: E402
from rpi5.mocks.chip_tool import MockChipToolFactory, SharedMockLight  # noqa: E402
from rpi5.mocks.clock import VirtualClock  # noqa: E402
from rpi5.mocks.demo_room import MOCK_EPOCH, MOCK_FABRICS, MockLight  # noqa: E402

TRACE_TOPIC = "gonogo/v1/esp32s3-a1b2c3/trace"


class FakeProc:
    def __init__(self, lines):
        self.stdout = io.StringIO("".join(lines))

    def wait(self):
        time.sleep(0.05)
        return 0

    def poll(self):
        return 0

    def terminate(self):
        pass


class LiveAssemblyTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=scratch)
        doc = tomllib.loads((ROOT / "configs" / "rpi5" / "hub.example.toml").read_text(encoding="utf-8"))
        doc["runtime"]["state_dir"] = self.tmp.name
        doc["mqtt"]["username"] = ""
        doc["mqtt"]["password_file"] = ""
        doc["automation"]["sensor_stale_after_s"] = 1000.0
        doc["controllers"]["alpha"]["fabric_context"] = MOCK_FABRICS["alpha"][0]
        doc["controllers"]["beta"]["fabric_context"] = MOCK_FABRICS["beta"][0]
        doc["matter"]["session"] = "per_command"   # this test covers the fallback path
        doc["matter"]["light_view"] = "trace"
        self.settings = parse_settings(doc)
        self.clock = VirtualClock(100.0)
        self.calls: list[list[str]] = []
        light = MockLight(self.clock, on=True)
        self.light = light
        first = light.apply("LOCAL", "OFF")
        self.popen_calls = 0

        def popen(argv, **kwargs):
            self.popen_calls += 1
            self.mqtt_argv = argv
            return FakeProc([f"{TRACE_TOPIC} {first.hex()}\n"] if self.popen_calls == 1 else [])

        def runner(argv, timeout):
            self.calls.append(list(argv))
            return 0, ""

        self.live = build_live(self.settings, LiveFactories(popen=popen, chip_tool_runner=runner),
                               clock=self.clock)
        # Freshness and mock traces must use the same virtual UTC, on any date.
        self.live.hub._utc = lambda: MOCK_EPOCH + timedelta(seconds=self.clock())
        self.addCleanup(self.cleanup)

    def cleanup(self) -> None:
        self.live.close()
        self.tmp.cleanup()

    def run_for(self, seconds: float) -> None:
        for _ in range(int(round(seconds / 0.1))):
            self.clock.advance(0.1)
            self.live.step(0.1)
            time.sleep(0.002)

    def wait_for(self, predicate, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.live.step(0.0)
            time.sleep(0.01)
        self.assertTrue(predicate())

    def kinds(self, kind: str):
        return [e for e in self.live.hub.events if e.kind == kind]

    def test_mqtt_trace_reaches_the_hub_and_bindings_are_registered(self) -> None:
        self.wait_for(lambda: self.kinds("decision"))
        self.assertEqual(self.kinds("decision")[0].data["reason"], "local_input")
        self.assertIn("%t %x", self.mqtt_argv)
        startup = self.kinds("startup")[0].data
        self.assertEqual(sorted(startup["bindings"]), ["A", "B"])
        self.assertFalse(startup["ai"])
        self.assertEqual(self.live.hub.events[-1].mode, "live")

    def test_sensor_condition_flips_reach_the_timeline(self) -> None:
        topic = "gonogo/v1/esp32s3-4712d0/pressure"
        for value in (3000, 3000, 3000, 3000, 3000, 3000, 3000):
            self.live.subscriber.messages.put(MqttMessage(topic, b'{"value": %d}' % value))
            self.clock.advance(0.1)
            self.live.step(0.1)
        states = [(e.data["sensor"], e.data["state"]) for e in self.kinds("sensor_state")]
        self.assertIn(("pressure", "lying"), states)
        lying = next(e.data for e in self.kinds("sensor_state") if e.data["state"] == "lying")
        self.assertEqual((lying["automation"], lying["value"]), ("B", 3000.0))

    def test_unusable_sensor_values_never_reach_automations_and_are_journaled(self) -> None:
        topic = "gonogo/v1/esp32s3-4712d0/pressure"
        seen = []
        original = self.live.automation_b.on_pressure
        self.live.automation_b.on_pressure = lambda v, now: (seen.append(v), original(v, now))
        for payload in (b'{"seq":1,"value":9000}', b'{"seq":2,"value":null}', b'{"seq":3,"value":120}'):
            self.live.subscriber.messages.put(MqttMessage(topic, payload))
        self.live.step(0.0)
        self.assertEqual(seen, [120.0])  # out of range and null are kept out of automation B
        states = [(e.data["state"], e.data["detail"]) for e in self.kinds("input_status")
                  if e.data["source"] == "esp:esp32s3-4712d0"]
        self.assertEqual(states, [("sensor_fault", "pressure: out_of_range"), ("sensor_ok", "pressure")])
        row = next(r for r in self.live.status()["esp"] if r["role"] == "pressure")
        self.assertEqual(row["problems"], {"out_of_range": 1, "sensor_null": 1})

    def test_esp_status_reaches_the_screen_and_drops_are_journaled(self) -> None:
        topic = "gonogo/v1/esp32s3-a1b2c3/status"
        doc = (b'{"online": true, "boot_id": "5e1f0a3c", "rssi": -61, "last_seq": 9,'
               b' "trace_dropped": %d, "fabrics": 2}')
        self.live.router.route(MqttMessage(topic, doc % 0))
        self.live.router.route(MqttMessage(topic, doc % 2))
        self.live.step(0.0)
        esp = next(r for r in self.live.status()["esp"] if r["device_id"] == "esp32s3-a1b2c3")
        self.assertEqual((esp["rssi"], esp["last_seq"], esp["trace_dropped"]), (-61, 9, 2))
        notes = [(e.data["state"], e.data["detail"]) for e in self.kinds("input_status")
                 if e.data["source"] == "esp:esp32s3-a1b2c3"]
        self.assertEqual(notes, [("online", ""), ("trace_dropped", "2")])

    def test_sensors_drive_automations_to_chip_tool_and_unverified_source_never_pauses(self) -> None:
        self.wait_for(lambda: self.kinds("decision"))  # LOCAL OFF processed: light OFF
        self.live.router.route(MqttMessage("gonogo/v1/esp32s3-eeeeee/lux", b'{"value": 5}'))
        self.run_for(1.6)
        self.wait_for(lambda: any(c[2] == "on" for c in self.calls))
        on_call = next(c for c in self.calls if c[2] == "on")
        self.assertIn("alpha", on_call)
        self.wait_for(lambda: any(e.data["accepted"] for e in self.kinds("command_outcome")))

        # The ESP reports the A ON it executed; B sees sleep and turns it OFF.
        self.live.router.route(MqttMessage(TRACE_TOPIC, self.light.apply("alpha", "ON")))
        self.live.router.route(MqttMessage("gonogo/v1/esp32s3-ffffff/pressure", b'{"value": 3000}'))
        self.run_for(0.6)
        self.live.router.route(MqttMessage("gonogo/v1/esp32s3-ffffff/pressure", b'{"value": 3000}'))
        self.run_for(1.6)
        self.wait_for(lambda: any(c[2] == "off" and "beta" in c for c in self.calls))
        self.live.router.route(MqttMessage(TRACE_TOPIC, self.light.apply("beta", "OFF")))
        self.live.step(0.0)

        decisions = [e.data for e in self.kinds("decision")]
        self.assertEqual([d["decision"] for d in decisions], ["Go", "Go", "No-Go"])
        self.assertIn("source_unverified", decisions[-1]["safety_blocked"])
        self.assertEqual(self.kinds("a_paused"), [])
        self.assertFalse(self.live.automation_a.routine.paused)
        # Live adapter events (startup, input_status, command_*) follow the catalog too.
        from rpi5.app.events import event_problems
        self.assertEqual([p for e in self.live.hub.events for p in event_problems(e.kind, e.data)],
                         [])

    def test_one_failing_adapter_stage_does_not_skip_hold_polling(self) -> None:
        polled = []
        self.live.hub.tick = lambda: polled.append(True)

        def broken(*_args):
            raise RuntimeError("session fault")

        self.live._check_sessions = broken
        self.live._next_ping = 0.0
        self.live._maintain_nrf = broken
        self.live.step(0.0)
        self.assertEqual(polled, [True])
        errors = [e.data["topic"] for e in self.kinds("input_error")]
        self.assertEqual(errors, ["chip-tool", "nrf"])
        self.assertEqual(self.live.input_errors, 2)


class InteractiveSessionAssemblyTests(unittest.TestCase):
    """Default config: one chip-tool interactive session per Controller."""

    def setUp(self) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=scratch)
        doc = tomllib.loads((ROOT / "configs" / "rpi5" / "hub.example.toml").read_text(encoding="utf-8"))
        doc["runtime"]["state_dir"] = self.tmp.name
        doc["mqtt"]["username"] = ""
        doc["mqtt"]["password_file"] = ""
        doc["automation"]["sensor_stale_after_s"] = 1000.0
        doc["controllers"]["alpha"]["fabric_context"] = MOCK_FABRICS["alpha"][0]
        doc["controllers"]["beta"]["fabric_context"] = MOCK_FABRICS["beta"][0]
        settings = parse_settings(doc)
        self.assertEqual((settings.matter.session, settings.matter.light_view),
                         ("interactive", "subscription"))
        self.clock = VirtualClock(100.0)
        self.esp = MockLight(self.clock, on=True)
        self.shared = SharedMockLight(on=False)
        self.reported: list[bytes] = []
        # The ESP reports every executed Command as a Trace (queued; the hub
        # itself is only touched from this test thread).
        self.shared.on_command = lambda alias, cmd: self.reported.append(self.esp.apply(alias, cmd))
        first = self.esp.apply("LOCAL", "OFF")
        self.live = build_live(
            settings,
            LiveFactories(popen=lambda argv, **kw: FakeProc([f"{TRACE_TOPIC} {first.hex()}\n"]),
                          chip_popen=MockChipToolFactory(self.shared)),
            clock=self.clock,
        )
        self.live.hub._utc = lambda: MOCK_EPOCH + timedelta(seconds=self.clock())
        self.addCleanup(self.cleanup)

    def cleanup(self) -> None:
        self.live.close()
        self.tmp.cleanup()

    def tick(self, seconds: float) -> None:
        for _ in range(int(round(seconds / 0.1))):
            self.clock.advance(0.1)
            time.sleep(0.003)  # let worker/reader threads deliver
            while self.reported:
                self.live.router.route(MqttMessage(TRACE_TOPIC, self.reported.pop(0)))
            self.live.step(0.1)

    def settle(self, predicate, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            time.sleep(0.01)
            while self.reported:
                self.live.router.route(MqttMessage(TRACE_TOPIC, self.reported.pop(0)))
            self.live.step(0.0)
        self.assertTrue(predicate())

    def test_automations_use_their_own_subscription_and_reproduce_the_loop(self) -> None:
        self.settle(lambda: self.live.sessions["alpha"].light_on is False
                    and self.live.sessions["beta"].light_on is False)
        self.live.router.route(MqttMessage("gonogo/v1/esp32s3-eeeeee/lux", b'{"value": 5}'))
        self.tick(2.5)
        self.settle(lambda: self.shared.commands[:1] == [("alpha", "ON")]
                    and self.live.sessions["beta"].light_on is True)
        self.live.router.route(MqttMessage("gonogo/v1/esp32s3-ffffff/pressure", b'{"value": 3000}'))
        self.tick(0.6)
        self.live.router.route(MqttMessage("gonogo/v1/esp32s3-ffffff/pressure", b'{"value": 3000}'))
        self.tick(3.0)
        self.settle(lambda: self.shared.commands[:2] == [("alpha", "ON"), ("beta", "OFF")])
        self.settle(lambda: len([e for e in self.live.hub.events if e.kind == "decision"]) >= 3)
        decisions = [e.data["decision"] for e in self.live.hub.events if e.kind == "decision"]
        self.assertEqual(decisions[:3], ["Go", "Go", "No-Go"])
        outcomes = [e.data for e in self.live.hub.events if e.kind == "command_outcome"]
        self.assertTrue(all(o["accepted"] for o in outcomes))
        startup = next(e.data for e in self.live.hub.events if e.kind == "startup")
        self.assertEqual(startup["light_view"], "subscription")


class CommandQueueAgeTests(unittest.TestCase):
    def test_command_that_waited_behind_a_hung_one_is_not_sent(self) -> None:
        from types import SimpleNamespace
        from uuid import uuid4

        from matter.automations import CommandIntent
        from matter.controllers import CommandOutcome
        from rpi5.app.live import AsyncCommandSender

        sent = []

        class SlowSink:
            identity = SimpleNamespace(alias="alpha")

            def send(self, intent, now):
                sent.append(intent.command)
                time.sleep(0.3)  # chip-tool waiting for its timeout
                return CommandOutcome(intent.intent_id, "alpha", intent.command, True, now, now)

        sender = AsyncCommandSender(SlowSink(), time.monotonic, max_age_s=0.1)
        self.addCleanup(sender.stop)
        now = time.monotonic()
        for command in ("ON", "OFF"):
            sender.submit(CommandIntent(uuid4(), "A", "alpha", command, now, now))
        outcomes = [sender.outcomes.get(timeout=2) for _ in range(2)]
        self.assertEqual(sent, ["ON"])
        self.assertEqual([(o.command, o.accepted, o.error) for o in outcomes],
                         [("ON", True, None), ("OFF", False, "stale_not_sent")])


if __name__ == "__main__":
    unittest.main()
