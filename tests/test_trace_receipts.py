"""Internal receipt/assessment schema tests, using only static examples."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from trace.ingest import TraceSequenceTracker  # noqa: E402
from trace.recorder import (  # noqa: E402
    RawTraceReceipt,
    TraceTransport,
    TraceValidity,
    assess_receipt,
)

EXAMPLE = ROOT / "docs" / "handoff" / "examples" / "trace-case.json"
FIRST_ID = UUID("00000000-0000-4000-8000-000000000001")
SECOND_ID = UUID("00000000-0000-4000-8000-000000000002")
NOW = datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc)


def receipt(payload: bytes, receipt_id: UUID = FIRST_ID, transport=TraceTransport.MOCK):
    return RawTraceReceipt(receipt_id, NOW, transport, payload)


class ReceiptContractTests(unittest.TestCase):
    def test_time_must_be_aware_and_is_normalized_to_utc(self) -> None:
        with self.assertRaises(ValueError):
            RawTraceReceipt(FIRST_ID, datetime(2026, 10, 9), TraceTransport.MOCK, b"{}")
        local = NOW.astimezone(timezone(timedelta(hours=9)))
        self.assertEqual(
            RawTraceReceipt(FIRST_ID, local, TraceTransport.MOCK, b"{}").received_at,
            NOW,
        )

    def test_malformed_receipt_is_retained_but_not_sequenced(self) -> None:
        raw = receipt(b'{"source_class":"CASE","source_class":"LOCAL"}')
        tracker = TraceSequenceTracker()
        result = assess_receipt(raw, tracker)
        self.assertIs(raw.payload, raw.payload)
        self.assertEqual(result.receipt_id, raw.receipt_id)
        self.assertEqual(result.validity, TraceValidity.INVALID)
        self.assertEqual(result.rejection_code, "invalid_trace_profile")
        self.assertIsNone(result.seq)
        self.assertEqual(tracker.unresolved_gap_count("esp32s3-a1b2c3", "5e1f0a3c"), 0)

    def test_same_interaction_from_two_transports_keeps_both_receipts(self) -> None:
        payload = EXAMPLE.read_bytes()
        tracker = TraceSequenceTracker()
        first = assess_receipt(receipt(payload, FIRST_ID, TraceTransport.MQTT), tracker)
        second = assess_receipt(receipt(payload, SECOND_ID, TraceTransport.USB), tracker)
        self.assertEqual((first.validity, second.validity), (TraceValidity.VALID,) * 2)
        self.assertEqual((first.sequence_status, second.sequence_status), ("first", "duplicate"))
        self.assertNotEqual(first.receipt_id, second.receipt_id)
        self.assertEqual(first.source_evidence, "device_claim_only")
        self.assertEqual(second.source_evidence, "device_claim_only")

    def test_device_source_assertion_is_not_a_controller_label(self) -> None:
        fields = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        fields["controller_label"] = "A"
        raw = receipt(json.dumps(fields).encode("utf-8"))
        assessment = assess_receipt(raw, TraceSequenceTracker())
        self.assertEqual(assessment.validity, TraceValidity.INVALID)
        self.assertIsNone(assessment.device_id)


if __name__ == "__main__":
    unittest.main()
