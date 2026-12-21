"""RPi5 mock ingress tests; no broker, serial device, or Matter execution."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from rpi5.app.trace_ingress import TraceIngress  # noqa: E402
from rpi5.mocks.trace_source import MockTraceSource  # noqa: E402
from trace.recorder import SQLiteTraceRecorder, TraceTransport  # noqa: E402

SCHEMA = ROOT / "configs" / "rpi5" / "internal-schema-v0.1.sql"
EXAMPLE = ROOT / "docs" / "handoff" / "examples" / "trace-case.json"
FIXED_ID = UUID("00000000-0000-4000-8000-0000000000ab")
FIXED_TIME = datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc)


class TraceIngressTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ingress.sqlite3"

    def query(self, sql: str):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(sql).fetchall()

    def test_mock_ack_occurs_after_raw_commit_before_assessment(self) -> None:
        payload = EXAMPLE.read_bytes()
        acks: list[UUID] = []
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            ingress = TraceIngress(
                recorder, clock=lambda: FIXED_TIME, id_factory=lambda: FIXED_ID
            )

            def on_persisted(receipt_id: UUID) -> None:
                self.assertEqual(self.query("SELECT payload FROM raw_receipts"), [(payload,)])
                self.assertEqual(self.query("SELECT COUNT(*) FROM receipt_assessments"), [(0,)])
                acks.append(receipt_id)

            ids = MockTraceSource(ingress).replay([payload], on_persisted=on_persisted)
            self.assertEqual(ids, [FIXED_ID])
            self.assertEqual(acks, [FIXED_ID])
            self.assertEqual(recorder.process_pending(), 1)
            self.assertEqual(recorder.get_assessment(FIXED_ID).sequence_status, "first")
        self.assertEqual(
            self.query("SELECT received_at_utc, transport FROM raw_receipts"),
            [("2026-10-09T12:00:00.000Z", "mock")],
        )

    def test_malformed_bytes_are_stored_then_rejected_without_ack_loss(self) -> None:
        payload = b"\x00bad json"
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            receipt_id = TraceIngress(recorder).accept(payload, TraceTransport.MOCK)
            self.assertIsNone(recorder.get_assessment(receipt_id))
            recorder.process_pending()
            self.assertEqual(recorder.get_assessment(receipt_id).rejection_code,
                             "invalid_trace_profile")
        self.assertEqual(self.query("SELECT payload FROM raw_receipts"), [(payload,)])

    def test_storage_failure_produces_no_ack(self) -> None:
        class FailingStore:
            def save_raw(self, _receipt):
                raise sqlite3.OperationalError("disk full")

        acknowledgements = []
        source = MockTraceSource(TraceIngress(FailingStore()))
        with self.assertRaises(sqlite3.OperationalError):
            source.replay([b"one", b"two"], on_persisted=acknowledgements.append)
        self.assertEqual(acknowledgements, [])

    def test_pending_mock_receipt_is_assessed_on_restart(self) -> None:
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            receipt_id = TraceIngress(recorder).accept(EXAMPLE.read_bytes(), TraceTransport.MOCK)
            self.assertIsNone(recorder.get_assessment(receipt_id))
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            self.assertEqual(recorder.get_assessment(receipt_id).sequence_status, "first")


if __name__ == "__main__":
    unittest.main()
