"""Offline persistence tests; no Matter hardware, broker, or dataset."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from trace.recorder import (  # noqa: E402
    RawTraceReceipt,
    SQLiteTraceRecorder,
    TraceTransport,
    TraceValidity,
)

SCHEMA = ROOT / "configs" / "rpi5" / "internal-schema-v0.1.sql"
EXAMPLE = ROOT / "docs" / "handoff" / "examples" / "trace-case.json"


class SQLiteTraceRecorderTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "receipts.sqlite3"
        self.example = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def receipt(self, payload: bytes, transport: TraceTransport = TraceTransport.MOCK):
        return RawTraceReceipt(
            uuid4(), datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc), transport, payload
        )

    def packet(self, seq: int, **updates: object) -> bytes:
        fields = {**self.example, "seq": seq, **updates}
        return json.dumps(fields, separators=(",", ":")).encode("utf-8")

    def query(self, sql: str, parameters: tuple = ()):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(sql, parameters).fetchall()

    def test_odd_payloads_never_block_later_traces(self) -> None:
        # Each of these once raised out of assessment and blocked every later receipt.
        odd = [self.packet(2**70), self.packet(3, mono_ms=2**64), b"[" * 5000 + b"]" * 5000]
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            for payload in odd:
                self.assertEqual(recorder.record(self.receipt(payload)).validity,
                                 TraceValidity.INVALID)
            self.assertTrue(recorder.record(self.receipt(self.packet(4))).is_new_interaction)

    def test_unexpected_assessment_fault_sets_only_that_receipt_aside(self) -> None:
        from trace.recorder import sqlite_store

        real = sqlite_store.parse_esp_trace
        calls = {"n": 0}

        def flaky(payload):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("parser bug")
            return real(payload)

        stuck = self.receipt(self.packet(1))
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            with patch.object(sqlite_store, "parse_esp_trace", flaky):
                with self.assertRaises(RuntimeError):  # reported once to the caller
                    recorder.record(stuck)
                second = recorder.record(self.receipt(self.packet(2)))
            self.assertTrue(second.is_new_interaction)
            self.assertIsNone(recorder.get_assessment(stuck.receipt_id))
            self.assertEqual(recorder.deferred, 1)
        # A restart retries it; a receipt that still fails does not stop the open.
        with patch.object(sqlite_store, "parse_esp_trace", side_effect=RuntimeError("bug")):
            with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
                self.assertEqual(recorder.deferred, 1)
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            self.assertIsNotNone(recorder.get_assessment(stuck.receipt_id))

    def test_storage_fault_leaves_the_receipt_pending(self) -> None:
        from trace.recorder import sqlite_store

        def locked(_payload):
            raise sqlite3.OperationalError("database is locked")

        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            receipt = self.receipt(self.packet(1))
            recorder.save_raw(receipt)
            with patch.object(sqlite_store, "parse_esp_trace", locked):
                with self.assertRaises(sqlite3.OperationalError):
                    recorder.process_pending()
            self.assertEqual(recorder.process_pending(), 1)  # retried, now assessed
            self.assertTrue(recorder.get_assessment(receipt.receipt_id).is_new_interaction)

    def test_original_bytes_and_invalid_payload_are_retained(self) -> None:
        good = self.receipt(EXAMPLE.read_bytes(), TraceTransport.MQTT)
        bad = self.receipt(b'not a valid trace\x00', TraceTransport.USB)
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            good_result = recorder.record(good)
            bad_result = recorder.record(bad)
        self.assertEqual(good_result.validity, TraceValidity.VALID)
        self.assertTrue(good_result.is_new_interaction)
        self.assertEqual(bad_result.validity, TraceValidity.INVALID)
        self.assertIsNone(bad_result.interaction_id)
        self.assertEqual(bad_result.rejection_code, "invalid_trace_profile")
        self.assertEqual(
            self.query("SELECT receipt_id, payload FROM raw_receipts ORDER BY rowid"),
            [(str(good.receipt_id), good.payload), (str(bad.receipt_id), bad.payload)],
        )
        self.assertEqual(self.query("SELECT COUNT(*) FROM interaction_traces"), [(1,)])

    def test_duplicate_and_conflict_keep_receipts_but_not_new_interactions(self) -> None:
        first = self.receipt(self.packet(42), TraceTransport.MQTT)
        same = self.receipt(self.packet(42), TraceTransport.USB)
        changed = self.receipt(self.packet(42, result="OTHER"), TraceTransport.MQTT)
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            results = [recorder.record(item) for item in (first, same, changed)]
        self.assertEqual([item.sequence_status for item in results],
                         ["first", "duplicate", "conflict"])
        self.assertEqual(len({item.interaction_id for item in results}), 1)
        self.assertEqual([item.is_new_interaction for item in results], [True, False, False])
        self.assertEqual(self.query("SELECT COUNT(*) FROM raw_receipts"), [(3,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM interaction_traces"), [(1,)])
        self.assertEqual({item.source_evidence for item in results}, {"device_claim_only"})

    def test_gap_late_fill_and_restart_use_persisted_history(self) -> None:
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            first = recorder.record(self.receipt(self.packet(42)))
            gap = recorder.record(self.receipt(self.packet(44)))
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            fill = recorder.record(self.receipt(self.packet(43)))
            next_one = recorder.record(self.receipt(self.packet(45)))
        self.assertEqual(
            [(r.sequence_status, r.unresolved_gap_count) for r in (first, gap, fill, next_one)],
            [("first", 0), ("gap", 1), ("late_fill", 0), ("in_order", 0)],
        )

    def test_failed_assessment_leaves_committed_raw_receipt_for_recovery(self) -> None:
        incoming = self.receipt(self.packet(42))
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            with patch("trace.recorder.sqlite_store.parse_esp_trace", side_effect=RuntimeError("fail")):
                with self.assertRaises(RuntimeError):
                    recorder.record(incoming)
            self.assertIsNone(recorder.get_assessment(incoming.receipt_id))
        self.assertEqual(self.query("SELECT payload FROM raw_receipts"), [(incoming.payload,)])
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            recovered = recorder.get_assessment(incoming.receipt_id)
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.sequence_status, "first")
        self.assertEqual(self.query("SELECT COUNT(*) FROM receipt_assessments"), [(1,)])

    def test_partial_interaction_is_rolled_back_but_raw_receipt_survives(self) -> None:
        incoming = self.receipt(self.packet(42))
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            with patch.object(recorder, "_gap_count", side_effect=RuntimeError("interrupted")):
                with self.assertRaises(RuntimeError):
                    recorder.record(incoming)
        self.assertEqual(self.query("SELECT COUNT(*) FROM raw_receipts"), [(1,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM interaction_traces"), [(0,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM receipt_assessments"), [(0,)])
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            self.assertEqual(recorder.get_assessment(incoming.receipt_id).sequence_status, "first")

    def test_receipt_id_collision_never_overwrites_original_bytes(self) -> None:
        first = self.receipt(self.packet(42))
        other = RawTraceReceipt(first.receipt_id, first.received_at_utc, first.transport, b"other")
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            recorder.record(first)
            with self.assertRaises(sqlite3.IntegrityError):
                recorder.record(other)
        self.assertEqual(self.query("SELECT payload FROM raw_receipts"), [(first.payload,)])

    def test_version_1_database_is_upgraded_in_place_without_touching_rows(self) -> None:
        first = self.receipt(self.packet(7))
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            recorder.record(first)
        fresh = self.query("PRAGMA table_info(feature_vectors)")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("DROP TABLE feature_vectors")
            db.execute("PRAGMA user_version = 1")
            db.commit()
        with SQLiteTraceRecorder(self.path, SCHEMA):
            pass
        self.assertEqual(self.query("PRAGMA user_version"), [(2,)])
        self.assertEqual(self.query("PRAGMA table_info(feature_vectors)"), fresh)
        self.assertEqual(self.query("SELECT receipt_id FROM raw_receipts"),
                         [(str(first.receipt_id),)])

    def test_unknown_schema_is_not_overwritten(self) -> None:
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE unrelated (value TEXT)")
            db.execute("INSERT INTO unrelated VALUES ('keep')")
            db.commit()
        with self.assertRaises(ValueError):
            SQLiteTraceRecorder(self.path, SCHEMA)
        self.assertEqual(self.query("SELECT value FROM unrelated"), [("keep",)])


if __name__ == "__main__":
    unittest.main()
