"""Offline tests for the proposed ESP trace/1 profile, without hardware or MQTT."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from trace.ingest import TraceSequenceTracker, TraceValidationError, parse_esp_trace  # noqa: E402

EXAMPLES = ROOT / "docs" / "handoff" / "examples"


def example(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def encode(fields: dict) -> bytes:
    return json.dumps(fields, ensure_ascii=False).encode("utf-8")


class EspTraceValidationTests(unittest.TestCase):
    def test_three_source_classes_are_structurally_valid(self) -> None:
        for name, source_class in (
            ("trace-case.json", "CASE"),
            ("trace-local.json", "LOCAL"),
            ("trace-group.json", "GROUP"),
        ):
            with self.subTest(name=name):
                raw = (EXAMPLES / name).read_bytes()
                parsed = parse_esp_trace(raw)
                self.assertEqual(parsed.raw, raw)
                self.assertEqual(parsed.fields["source_class"], source_class)
                self.assertNotIn("controller_label", parsed.fields)

    def test_missing_baseline_or_profile_fields_rejected(self) -> None:
        for key in ("timestamp", "fabric_context", "result", "device_id", "boot_id", "seq"):
            with self.subTest(key=key):
                fields = example("trace-case.json")
                del fields[key]
                with self.assertRaises(TraceValidationError):
                    parse_esp_trace(encode(fields))

    def test_malformed_input_is_rejected(self) -> None:
        for raw in (
            b"\xff",
            b"[]",
            b'{"seq": 1, "seq": 2}',
            b"{" + b" " * (16 * 1024) + b"}",
        ):
            with self.subTest(raw=raw[:16]):
                with self.assertRaises(TraceValidationError):
                    parse_esp_trace(raw)

    def test_rejects_invalid_numbers_time_and_labels(self) -> None:
        changes = (
            {"seq": True},
            {"seq": 0},
            {"mono_ms": -1},
            {"delta_t": -1},
            {"delta_t": float("nan")},
            {"timestamp": "2026-02-30T05:12:33.120Z"},
            {"time_synced": 1},
            {"schema_version": "trace/2"},
            {"controller_label": "A"},
            {"decision": "No-Go"},
        )
        for change in changes:
            with self.subTest(change=change):
                fields = example("trace-case.json")
                fields.update(change)
                with self.assertRaises(TraceValidationError):
                    parse_esp_trace(encode(fields))

    def test_identity_classes_cannot_be_collapsed(self) -> None:
        case = example("trace-case.json")
        local = example("trace-local.json")
        group = example("trace-group.json")
        changes = (
            (case, {"case_peer_node_id": None}),
            (case, {"fabric_context": "0000000000000000"}),
            (case, {"auth_mode": "GROUP"}),
            (local, {"case_peer_node_id": "000000000000A001"}),
            (local, {"source_token": case["source_token"]}),
            (group, {"case_peer_node_id": case["case_peer_node_id"]}),
            (group, {"group_id": None}),
        )
        for original, change in changes:
            with self.subTest(source=original["source_class"], change=change):
                fields = original.copy()
                fields.update(change)
                with self.assertRaises(TraceValidationError):
                    parse_esp_trace(encode(fields))


class SequenceTrackerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tracker = TraceSequenceTracker()
        self.template = example("trace-case.json")

    def trace(self, seq: int, *, device: str | None = None, boot: str | None = None):
        fields = self.template.copy()
        fields["seq"] = seq
        if device is not None:
            fields["device_id"] = device
        if boot is not None:
            fields["boot_id"] = boot
        return parse_esp_trace(encode(fields))

    def test_duplicate_gap_late_fill_and_independent_devices(self) -> None:
        self.assertEqual(self.tracker.observe(self.trace(42)).status, "first")
        self.assertEqual(self.tracker.observe(self.trace(42)).status, "duplicate")
        gap = self.tracker.observe(self.trace(45))
        self.assertEqual((gap.status, gap.missing_count), ("gap", 2))
        late = self.tracker.observe(self.trace(43))
        self.assertEqual((late.status, late.missing_count), ("late_fill", 1))
        self.assertEqual(self.tracker.observe(self.trace(44)).missing_count, 0)
        self.assertEqual(self.tracker.observe(self.trace(46)).status, "in_order")
        self.assertEqual(
            self.tracker.observe(self.trace(42, device="esp32s3-abcdef")).status, "first"
        )

    def test_reused_sequence_with_different_content_is_conflict(self) -> None:
        self.tracker.observe(self.trace(42))
        fields = self.template.copy()
        fields["post_state"] = False
        conflict = self.tracker.observe(parse_esp_trace(encode(fields)))
        self.assertEqual(conflict.status, "conflict")

    def test_state_unchanged_case_command_is_still_a_trace(self) -> None:
        fields = self.template.copy()
        fields["pre_state"] = True
        fields["post_state"] = True
        self.assertEqual(parse_esp_trace(encode(fields)).fields["command_kind"], "ON")

    def test_boot_change_does_not_merge_old_and_new_sequences(self) -> None:
        self.tracker.observe(self.trace(42))
        self.assertEqual(self.tracker.observe(self.trace(1, boot="abcd1234")).status, "boot_change")
        self.assertEqual(self.tracker.observe(self.trace(43)).status, "older_boot")
        self.assertEqual(self.tracker.observe(self.trace(2, boot="abcd1234")).status, "in_order")

    def test_large_gap_is_counted_without_allocating_each_missing_number(self) -> None:
        self.tracker.observe(self.trace(1))
        gap = self.tracker.observe(self.trace(1_000_000_000))
        self.assertEqual((gap.status, gap.missing_count), ("gap", 999_999_998))
        self.assertEqual(self.tracker.observe(self.trace(2)).status, "late_fill")
        self.assertEqual(
            self.tracker.unresolved_gap_count(self.template["device_id"], self.template["boot_id"]),
            999_999_997,
        )


if __name__ == "__main__":
    unittest.main()
