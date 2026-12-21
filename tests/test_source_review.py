"""R3 offline boundary: Source claims and receipt quality are not P0 proof."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from trace.recorder import RawTraceReceipt, SQLiteTraceRecorder, TraceTransport  # noqa: E402
from trace.source_review import RecordQuality, SourceKind, review_source  # noqa: E402

SCHEMA = ROOT / "configs" / "rpi5" / "internal-schema-v0.1.sql"
EXAMPLES = ROOT / "docs" / "handoff" / "examples"
FABRIC = "3A9F0C21B7D45E10"
PEER = "000000000000A001"


class SourceReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "review.sqlite3"

    def payload(self, name: str, seq: int, **changes: object) -> bytes:
        fields = json.loads((EXAMPLES / name).read_text(encoding="utf-8"))
        fields.update(seq=seq, **changes)
        return json.dumps(fields, separators=(",", ":")).encode("utf-8")

    def receipt(self, payload: bytes) -> RawTraceReceipt:
        return RawTraceReceipt(
            uuid4(), datetime(2026, 10, 9, 12, tzinfo=timezone.utc),
            TraceTransport.MOCK, payload,
        )

    def review(self, recorder: SQLiteTraceRecorder, receipt: RawTraceReceipt):
        return review_source(
            recorder.get_source_observation(receipt.receipt_id),
            "demo-v1",
            recorder.list_bindings("demo-v1"),
        )

    def test_pending_invalid_and_noncanonical_receipts_never_get_alias(self) -> None:
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            recorder.register_pending_binding(
                registry_version="demo-v1", fabric_context=FABRIC,
                case_peer_node_id=PEER, controller_alias="A",
            )
            first = self.receipt(self.payload("trace-case.json", 42))
            recorder.save_raw(first)
            self.assertEqual(self.review(recorder, first).quality, RecordQuality.PENDING)
            recorder.process_pending()
            duplicate = self.receipt(self.payload("trace-case.json", 42))
            conflict = self.receipt(self.payload("trace-case.json", 42, result="OTHER"))
            invalid = self.receipt(b"bad")
            for item in (duplicate, conflict, invalid):
                recorder.record(item)
            for item, quality in (
                (duplicate, RecordQuality.DUPLICATE),
                (conflict, RecordQuality.CONFLICT),
                (invalid, RecordQuality.INVALID),
            ):
                with self.subTest(quality=quality):
                    result = self.review(recorder, item)
                    self.assertEqual(result.quality, quality)
                    self.assertIsNone(result.candidate_alias)
                    self.assertFalse(result.automatic_pause_eligible)
            with self.assertRaises(KeyError):
                recorder.get_source_observation(uuid4())

    def test_case_exact_pair_is_only_a_candidate_even_with_verified_db_flag(self) -> None:
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            binding_id = recorder.register_pending_binding(
                registry_version="demo-v1", fabric_context=FABRIC.lower(),
                case_peer_node_id=PEER.lower(), controller_alias="A",
            )
            first = self.receipt(self.payload("trace-case.json", 42))
            second = self.receipt(self.payload("trace-case.json", 43))
            recorder.record(first)
            recorder.record(second)
            self.assertEqual(self.review(recorder, first).quality, RecordQuality.HISTORY_ONLY)
            result = self.review(recorder, second)
            self.assertEqual(result.quality, RecordQuality.CONTIGUOUS_CLAIM)
            self.assertEqual(result.kind, SourceKind.CASE_CLAIM)
            self.assertEqual(result.candidate_alias, "A")
            self.assertEqual(result.candidate_binding_id, binding_id)
            self.assertFalse(result.automatic_pause_eligible)
            self.assertIsNone(review_source(
                recorder.get_source_observation(second.receipt_id),
                "other-version", recorder.list_bindings("demo-v1"),
            ).candidate_alias)
        # A database flag alone is not the actual authenticated CASE hook.
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE source_bindings SET evidence_status = 'p0_verified'")
            db.commit()
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            self.assertFalse(self.review(recorder, second).automatic_pause_eligible)

    def test_unknown_case_local_and_group_never_inherit_a_or_b(self) -> None:
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            recorder.register_pending_binding(
                registry_version="demo-v1", fabric_context=FABRIC,
                case_peer_node_id=PEER, controller_alias="A",
            )
            changed_peer = "000000000000A002"
            unknown = self.receipt(self.payload(
                "trace-case.json", 42,
                case_peer_node_id=changed_peer,
                source_token=f"case:{FABRIC}:{changed_peer}",
            ))
            changed_fabric = "3A9F0C21B7D45E11"
            other_fabric = self.receipt(self.payload(
                "trace-case.json", 45,
                fabric_context=changed_fabric,
                source_token=f"case:{changed_fabric}:{PEER}",
            ))
            local = self.receipt(self.payload("trace-local.json", 43))
            group = self.receipt(self.payload("trace-group.json", 44))
            for item in (unknown, local, group, other_fabric):
                recorder.record(item)
            for item, kind in (
                (unknown, SourceKind.CASE_CLAIM),
                (local, SourceKind.LOCAL_CLAIM),
                (group, SourceKind.GROUP_CLAIM),
                (other_fabric, SourceKind.CASE_CLAIM),
            ):
                with self.subTest(kind=kind):
                    result = self.review(recorder, item)
                    self.assertEqual(result.kind, kind)
                    self.assertIsNone(result.candidate_alias)
                    self.assertFalse(result.automatic_pause_eligible)

    def test_gap_and_unsynced_time_are_history_only(self) -> None:
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            recorder.register_pending_binding(
                registry_version="demo-v1", fabric_context=FABRIC,
                case_peer_node_id=PEER, controller_alias="A",
            )
            recorder.record(self.receipt(self.payload("trace-case.json", 42)))
            gap = self.receipt(self.payload("trace-case.json", 44))
            recorder.record(gap)
            self.assertEqual(self.review(recorder, gap).quality, RecordQuality.HISTORY_ONLY)
            late = self.receipt(self.payload("trace-case.json", 43))
            recorder.record(late)
            self.assertEqual(self.review(recorder, late).quality, RecordQuality.HISTORY_ONLY)
            unsynced = self.receipt(self.payload("trace-case.json", 45, time_synced=False))
            recorder.record(unsynced)
            self.assertEqual(self.review(recorder, unsynced).quality, RecordQuality.HISTORY_ONLY)

    def test_registry_accepts_only_explicit_case_identity_and_ab_alias(self) -> None:
        with SQLiteTraceRecorder(self.path, SCHEMA) as recorder:
            for kwargs in (
                {"registry_version": "", "fabric_context": FABRIC,
                 "case_peer_node_id": PEER, "controller_alias": "A"},
                {"registry_version": "v1", "fabric_context": "bad",
                 "case_peer_node_id": PEER, "controller_alias": "A"},
                {"registry_version": "v1", "fabric_context": FABRIC,
                 "case_peer_node_id": PEER, "controller_alias": "LOCAL"},
            ):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    recorder.register_pending_binding(**kwargs)
            self.assertEqual(recorder.list_bindings("v1"), ())


if __name__ == "__main__":
    unittest.main()
