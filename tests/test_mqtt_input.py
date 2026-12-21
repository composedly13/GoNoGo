"""MQTT input tests with a fake ``mosquitto_sub`` process (no broker)."""

from __future__ import annotations

import io
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from rpi5.app.config import MqttSettings  # noqa: E402
from rpi5.app.mqtt_input import (  # noqa: E402
    MosquittoSubscriber,
    MqttMessage,
    MqttRouter,
    build_argv,
    parse_line,
    parse_sensor_value,
    topic_matches,
)

SETTINGS = MqttSettings()
TRACE = b'{"seq":1}'


class FakeProc:
    def __init__(self, lines: list[str], code: int = 0) -> None:
        self.stdout = io.StringIO("".join(lines))
        self._code = code

    def wait(self) -> int:
        return self._code

    def poll(self):
        return self._code

    def terminate(self) -> None:
        pass


class MqttParsingTests(unittest.TestCase):
    def test_hex_lines_are_binary_safe(self) -> None:
        payload = b'{"a":"x y"}\n\x00'
        message = parse_line(f"gonogo/v1/esp32s3-a1b2c3/trace {payload.hex()}\n")
        self.assertEqual(message, MqttMessage("gonogo/v1/esp32s3-a1b2c3/trace", payload))
        for bad in ("", "nospace", "topic zz", "gonogo/+/x 00"):
            self.assertIsNone(parse_line(bad))

    def test_topic_matching(self) -> None:
        self.assertTrue(topic_matches("gonogo/v1/+/trace", "gonogo/v1/esp32s3-a1b2c3/trace"))
        self.assertFalse(topic_matches("gonogo/v1/+/trace", "gonogo/v1/esp/status"))
        self.assertFalse(topic_matches("gonogo/v1/+/trace", "gonogo/v1/a/b/trace"))
        self.assertTrue(topic_matches("gonogo/#", "gonogo/v1/a/b"))

    def test_sensor_payloads(self) -> None:
        self.assertEqual(parse_sensor_value(b'{"value": 0.8}'), 0.8)
        self.assertEqual(parse_sensor_value(b"12"), 12.0)
        for bad in (b'{"value": "x"}', b"NaN", b"\xff", b'{"v": 1}'):
            self.assertIsNone(parse_sensor_value(bad))

    def test_sensor_readings_say_why_a_value_is_unusable(self) -> None:
        from rpi5.app.mqtt_input import parse_sensor_reading

        ok = parse_sensor_reading(b'{"schema":"lux/1","seq":7,"value":1033.3}', "lux")
        self.assertEqual((ok.value, ok.seq, ok.problem), (1033.3, 7, None))
        cases = {b'{"seq":8,"value":null}': "sensor_null", b'{"value":5000}': "out_of_range",
                 b'{"value":-1}': "out_of_range", b'{"value":"x"}': "bad_format",
                 bytes([255]): "bad_format", b'{"v":1}': "bad_format"}
        for payload, problem in cases.items():
            with self.subTest(payload=payload):
                self.assertEqual(parse_sensor_reading(payload, "pressure").problem, problem)
        self.assertEqual(parse_sensor_reading(b'{"value":5000}', "lux").value, 5000.0)
        self.assertEqual(parse_sensor_reading(b'{"boot_id":"46a54e7f","value":1}', "lux").boot_id, "46a54e7f")

    def test_argv_never_contains_a_password(self) -> None:
        argv = build_argv(MqttSettings(username="hub", password_file="/etc/gonogo/mqtt.pw"),
                          ["gonogo/v1/+/trace"])
        self.assertIn("%t %x", argv)
        self.assertNotIn("-P", argv)
        self.assertNotIn("-u", argv)


class SubscriberTests(unittest.TestCase):
    def test_reads_lines_and_restarts_after_exit(self) -> None:
        starts = []
        statuses = []

        def popen(argv, **kwargs):
            starts.append(argv)
            lines = [f"gonogo/v1/esp32s3-a1b2c3/trace {TRACE.hex()}\n", "garbage\n"]
            return FakeProc(lines if len(starts) == 1 else [], code=1)

        sub = MosquittoSubscriber(SETTINGS, ["gonogo/v1/+/trace"], popen=popen,
                                  on_status=lambda s, d: statuses.append(s), backoff_s=(0.01,))
        sub.start()
        deadline = time.monotonic() + 2
        while len(starts) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        sub.stop()
        self.assertGreaterEqual(len(starts), 2)
        self.assertEqual(sub.drain(), [MqttMessage("gonogo/v1/esp32s3-a1b2c3/trace", TRACE)])
        self.assertEqual(sub.malformed, 1)
        self.assertIn("disconnected", statuses)
        self.assertEqual(statuses[-1], "stopped")

    def test_missing_binary_is_reported_not_raised(self) -> None:
        statuses = []

        def popen(argv, **kwargs):
            raise FileNotFoundError("mosquitto_sub")

        sub = MosquittoSubscriber(SETTINGS, ["t"], popen=popen,
                                  on_status=lambda s, d: statuses.append((s, d)), backoff_s=(0.01,))
        sub.start()
        time.sleep(0.05)
        sub.stop()
        self.assertTrue(any(s == "disconnected" and "start failed" in d for s, d in statuses))


    def test_reader_fault_is_reported_and_restarted(self) -> None:
        statuses = []

        class Broken:
            def __iter__(self):
                raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte")

        def popen(argv, **kwargs):
            proc = FakeProc([], code=0)
            proc.stdout = Broken()
            return proc

        sub = MosquittoSubscriber(SETTINGS, ["t"], popen=popen,
                                  on_status=lambda s, d: statuses.append((s, d)), backoff_s=(0.01,))
        sub.start()
        time.sleep(0.05)
        sub.stop()
        self.assertIn(("disconnected", "reader error: UnicodeDecodeError"), statuses)
        self.assertGreater(sum(s == "connected" for s, _ in statuses), 1)  # it kept restarting


class RouterTests(unittest.TestCase):
    def test_routes_by_topic(self) -> None:
        got = {"trace": [], "pressure": [], "lux": []}
        router = MqttRouter(SETTINGS, on_trace=got["trace"].append,
                            on_pressure=got["pressure"].append, on_lux=got["lux"].append)
        self.assertEqual(router.route(MqttMessage("gonogo/v1/esp32s3-a1b2c3/trace", TRACE)), "trace")
        self.assertEqual(router.route(MqttMessage("gonogo/v1/esp32s3-ffffff/pressure", b'{"value":0.9}')), "pressure")
        self.assertEqual(router.route(MqttMessage("gonogo/v1/esp32s3-eeeeee/lux", b"12.5")), "lux")
        self.assertEqual(router.route(MqttMessage("gonogo/v1/esp32s3-eeeeee/lux", b"bad")), "ignored")
        self.assertEqual(router.route(MqttMessage("other/topic", b"1")), "ignored")
        self.assertEqual(got, {"trace": [TRACE], "pressure": [0.9], "lux": [12.5]})


if __name__ == "__main__":
    unittest.main()
