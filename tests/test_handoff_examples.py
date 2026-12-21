from __future__ import annotations

import json
import math
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from trace.schema import COMMAND_KINDS, REQUIRED_FIELDS, SOURCE_CLASSES  # noqa: E402

EXAMPLES = ROOT / "docs" / "handoff" / "examples"
TRACE_EXTENSIONS = ("schema_version", "device_id", "boot_id", "seq", "mono_ms", "time_synced")


def crc16_ccitt_false(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else crc << 1
            crc &= 0xFFFF
    return crc


class TraceExampleTests(unittest.TestCase):
    def load(self, name: str) -> dict:
        return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))

    def test_examples_satisfy_baseline_contract(self) -> None:
        for name in ("trace-case.json", "trace-local.json", "trace-group.json"):
            with self.subTest(name=name):
                trace = self.load(name)
                self.assertFalse(set(REQUIRED_FIELDS) - trace.keys())
                self.assertIn(trace["source_class"], SOURCE_CLASSES)
                self.assertIn(trace["command_kind"], COMMAND_KINDS)
                self.assertGreaterEqual(trace["delta_t"], 0)
                self.assertFalse(set(TRACE_EXTENSIONS) - trace.keys())

    def test_device_trace_carries_no_decision_or_ab_label(self) -> None:
        for name in ("trace-case.json", "trace-local.json", "trace-group.json"):
            with self.subTest(name=name):
                trace = self.load(name)
                for field in ("p_repeat", "confidence", "decision", "controller_label"):
                    self.assertNotIn(field, trace)

    def test_source_classes_are_kept_apart(self) -> None:
        case = self.load("trace-case.json")
        local = self.load("trace-local.json")
        group = self.load("trace-group.json")
        self.assertEqual(case["auth_mode"], "CASE")
        self.assertIsNotNone(case["case_peer_node_id"])
        self.assertIsNone(local["fabric_context"])
        self.assertEqual(group["source_class"], "GROUP")
        self.assertIsNone(group["case_peer_node_id"])


class InferenceFrameTests(unittest.TestCase):
    def test_example_frames_are_well_formed(self) -> None:
        spec = json.loads((EXAMPLES / "nrf54-frames.json").read_text(encoding="utf-8"))
        for frame in spec["frames"]:
            with self.subTest(name=frame["name"]):
                raw = bytes.fromhex(frame["hex"])
                self.assertEqual(raw[0], 0xA5)
                self.assertEqual(raw[1], 0x01)
                self.assertEqual(raw[2], frame["type"])
                req_id, length = struct.unpack_from("<HH", raw, 3)
                self.assertEqual(req_id, frame["req_id"])
                self.assertEqual(len(raw), 7 + length + 2)
                self.assertLessEqual(len(raw), 244)
                (crc,) = struct.unpack_from("<H", raw, len(raw) - 2)
                self.assertEqual(crc, crc16_ccitt_false(raw[1:-2]))

    def test_crc_matches_the_named_parameters(self) -> None:
        self.assertEqual(crc16_ccitt_false(b"123456789"), 0x29B1)

    def test_infer_responses_follow_contract_v1(self) -> None:
        spec = json.loads((EXAMPLES / "nrf54-frames.json").read_text(encoding="utf-8"))
        responses = [f for f in spec["frames"] if f["type"] == 0x81]
        self.assertTrue(responses)
        for frame in responses:
            with self.subTest(name=frame["name"]):
                payload = bytes.fromhex(frame["hex"])[7:-2]
                status, count = payload[0], payload[1]
                self.assertEqual(status, 0)
                self.assertEqual(len(payload), 2 + 8 * count)
                for offset in range(2, len(payload), 8):
                    engine, p_q, c_q, reserved, _infer_us = struct.unpack_from(
                        "<BBBBI", payload, offset
                    )
                    self.assertIn(engine, (1, 2))
                    self.assertEqual(reserved, 0)
                    self.assertEqual(c_q, abs(2 * p_q - 255))

    def test_error_examples_never_report_crc_failure(self) -> None:
        spec = json.loads((EXAMPLES / "nrf54-frames.json").read_text(encoding="utf-8"))
        for frame in (f for f in spec["frames"] if f["type"] == 0xEE):
            with self.subTest(name=frame["name"]):
                code = bytes.fromhex(frame["hex"])[7]
                self.assertNotEqual(code, 1)

    def test_integer_confidence_boundaries(self) -> None:
        for p_q, expected_c_q in ((0, 255), (127, 1), (128, 1), (255, 255)):
            with self.subTest(p_q=p_q):
                c_q = abs(2 * p_q - 255)
                self.assertEqual(c_q, expected_c_q)
                self.assertAlmostEqual(c_q / 255, abs(2 * (p_q / 255) - 1))
        self.assertEqual(min(abs(2 * p_q - 255) for p_q in range(256)), 1)

    def test_half_probability_is_not_zero_on_wire(self) -> None:
        p_q = min(255, math.floor(0.5 * 255 + 0.5))
        c_q = abs(2 * p_q - 255)
        self.assertEqual((p_q, c_q), (128, 1))
        self.assertAlmostEqual(c_q / 255, 1 / 255)

    def test_confidence_equality_requires_the_same_quantized_probability(self) -> None:
        fallback_p_q, nrf_p_q = 217, 153
        self.assertEqual(abs(2 * fallback_p_q - 255), 179)
        self.assertEqual(abs(2 * nrf_p_q - 255), 51)
        self.assertNotEqual(abs(2 * fallback_p_q - 255), abs(2 * nrf_p_q - 255))

    def test_scene_b_golden_feature_example_is_a_valid_request(self) -> None:
        doc = json.loads((EXAMPLES / "nrf54-features-scene-b.json").read_text(encoding="utf-8"))
        features = doc["features"]
        self.assertEqual(len(features), 68)
        self.assertTrue(all(type(v) is int and 0 <= v <= 127 for v in features))
        self.assertEqual(features[:40], [0] * 40)  # five zero-padded slots (F2)
        for slot, record in zip(range(5, 8), doc["records_oldest_first"]):
            flags = features[8 * slot:8 * slot + 3]
            self.assertEqual(flags.count(127), 1)  # exactly one of local/case/group
            self.assertEqual(flags.index(127), ("LOCAL", "CASE", "GROUP").index(record["source_class"]))
        raw = bytes.fromhex(doc["infer_req"]["hex"])
        self.assertEqual(raw[2], 0x01)
        req_id, length = struct.unpack_from("<HH", raw, 3)
        self.assertEqual((req_id, length), (doc["infer_req"]["req_id"], 71))
        self.assertEqual(raw[7:10], bytes([1, doc["infer_req"]["model_select"], 68]))
        self.assertEqual(list(raw[10:-2]), features)
        (crc,) = struct.unpack_from("<H", raw, len(raw) - 2)
        self.assertEqual(crc, crc16_ccitt_false(raw[1:-2]))


if __name__ == "__main__":
    unittest.main()
