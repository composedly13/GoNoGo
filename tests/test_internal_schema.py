"""Validate the proposed normalized SQLite schema in memory only."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DDL = ROOT / "configs" / "rpi5" / "internal-schema-v0.1.sql"

RECEIPT = "00000000-0000-4000-8000-000000000001"
SECOND_RECEIPT = "00000000-0000-4000-8000-000000000002"
INTERACTION = "00000000-0000-4000-8000-000000000003"
EPISODE = "00000000-0000-4000-8000-000000000004"
DECISION = "00000000-0000-4000-8000-000000000005"
REQUEST = "00000000-0000-4000-8000-000000000006"

EXPECTED_COLUMNS = {
    "raw_receipts": ("receipt_id", "received_at_utc", "transport", "payload"),
    "interaction_traces": (
        "interaction_id", "first_receipt_id", "device_id", "boot_id", "seq",
        "timestamp_utc", "mono_ms", "time_synced", "source_class", "source_token",
        "fabric_context", "case_peer_node_id", "group_id", "auth_mode", "command_kind",
        "resolved_target", "pre_state", "post_state", "result", "delta_t_s",
    ),
    "receipt_assessments": (
        "receipt_id", "interaction_id", "validity", "sequence_status",
        "unresolved_gap_count", "rejection_code", "source_evidence",
    ),
    "source_bindings": (
        "binding_id", "registry_version", "fabric_context", "case_peer_node_id",
        "controller_alias", "evidence_status",
    ),
    "episodes": ("episode_id", "scene_code", "started_at_utc", "ended_at_utc"),
    "inference_results": (
        "inference_id", "interaction_id", "engine", "model_id", "p_repeat",
        "confidence", "infer_us", "rtt_ms", "observed_at_utc",
    ),
    "gate_decisions": (
        "decision_id", "trigger_receipt_id", "interaction_id", "episode_id",
        "inference_id", "source_binding_id", "decision_label", "reason_code",
        "policy_version", "decided_at_utc",
    ),
    "hold_requests": (
        "request_id", "decision_id", "created_mono_s", "deadline_mono_s",
    ),
    "hold_allowed_actions": ("request_id", "action"),
    "hold_responses": (
        "response_id", "request_id", "received_mono_s", "action_text", "reason_text",
        "model_id", "runtime_version", "resolution_status", "applied",
    ),
    "automation_actions": (
        "action_id", "decision_id", "automation_key", "action_kind",
        "requested_at_utc", "applied_at_utc", "status",
    ),
    "operation_markers": (
        "marker_id", "episode_id", "marker_kind", "recorded_at_utc", "note",
    ),
    "feature_vectors": (
        "interaction_id", "feature_spec", "features", "history_len",
        "lookback_first_interaction_id", "built_at_utc",
    ),
}


class InternalSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(DDL.read_text(encoding="utf-8"))

    def tearDown(self) -> None:
        self.db.close()

    def add_receipt(self, receipt_id: str, transport: str = "mqtt") -> None:
        self.db.execute(
            "INSERT INTO raw_receipts VALUES (?, ?, ?, ?)",
            (receipt_id, "2026-10-09T12:00:00.000Z", transport, b"trace"),
        )

    def add_interaction(self, receipt_id: str = RECEIPT, seq: int = 42) -> None:
        self.db.execute(
            """INSERT INTO interaction_traces VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )""",
            (
                INTERACTION,
                receipt_id,
                "esp32s3-a1b2c3",
                "5e1f0a3c",
                seq,
                "2026-10-09T12:00:00.000Z",
                1000,
                1,
                "CASE",
                "case:3A9F0C21B7D45E10:000000000000A001",
                "3A9F0C21B7D45E10",
                "000000000000A001",
                None,
                "CASE",
                "ON",
                "ep1/OnOff",
                0,
                1,
                "SUCCESS",
                1.5,
            ),
        )

    def test_tables_and_foreign_keys_are_present(self) -> None:
        names = {
            row[0]
            for row in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        self.assertTrue(
            {
                "raw_receipts",
                "receipt_assessments",
                "interaction_traces",
                "source_bindings",
                "episodes",
                "inference_results",
                "gate_decisions",
                "hold_requests",
                "hold_allowed_actions",
                "hold_responses",
                "automation_actions",
                "operation_markers",
            }
            <= names
        )
        self.assertEqual(self.db.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_column_names_and_order_match_the_shared_contract(self) -> None:
        for table, expected in EXPECTED_COLUMNS.items():
            with self.subTest(table=table):
                columns = tuple(
                    row[1] for row in self.db.execute(f"PRAGMA table_info({table})")
                )
                self.assertEqual(columns, expected)

    def test_duplicate_receipts_are_separate_from_one_interaction(self) -> None:
        self.add_receipt(RECEIPT)
        self.add_receipt(SECOND_RECEIPT, "usb")
        self.add_interaction()
        self.db.execute(
            "INSERT INTO receipt_assessments (receipt_id,interaction_id,validity,sequence_status) "
            "VALUES (?, ?, 'valid', 'first')",
            (RECEIPT, INTERACTION),
        )
        self.db.execute(
            "INSERT INTO receipt_assessments (receipt_id,interaction_id,validity,sequence_status) "
            "VALUES (?, ?, 'valid', 'duplicate')",
            (SECOND_RECEIPT, INTERACTION),
        )
        self.assertEqual(self.db.execute("SELECT count(*) FROM raw_receipts").fetchone()[0], 2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM interaction_traces").fetchone()[0], 1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO receipt_assessments (receipt_id,interaction_id,validity) "
                "VALUES ('missing', ?, 'valid')",
                (INTERACTION,),
            )

    def test_invalid_receipt_cannot_claim_an_interaction_or_verified_source(self) -> None:
        self.add_receipt(RECEIPT)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO receipt_assessments "
                "(receipt_id,validity,rejection_code,source_evidence) "
                "VALUES (?, 'invalid', 'bad_json', 'p0_verified')",
                (RECEIPT,),
            )
        self.db.execute(
            "INSERT INTO receipt_assessments (receipt_id,validity,rejection_code) "
            "VALUES (?, 'invalid', 'bad_json')",
            (RECEIPT,),
        )
        self.assertEqual(
            self.db.execute("SELECT source_evidence FROM receipt_assessments").fetchone()[0],
            "device_claim_only",
        )

    def test_hold_and_automation_are_linked_but_separate(self) -> None:
        self.add_receipt(RECEIPT)
        self.add_interaction()
        self.db.execute(
            "INSERT INTO receipt_assessments (receipt_id,interaction_id,validity,sequence_status) "
            "VALUES (?, ?, 'valid', 'first')",
            (RECEIPT, INTERACTION),
        )
        self.db.execute(
            "INSERT INTO episodes VALUES (?, 'C', ?, NULL)",
            (EPISODE, "2026-10-09T12:00:00.000Z"),
        )
        self.db.execute(
            "INSERT INTO gate_decisions "
            "(decision_id,trigger_receipt_id,interaction_id,episode_id,decision_label,reason_code,policy_version,decided_at_utc) "
            "VALUES (?, ?, ?, ?, 'Hold', 'uncertain_gap', 'rule/1', ?)",
            (DECISION, RECEIPT, INTERACTION, EPISODE, "2026-10-09T12:00:01.000Z"),
        )
        self.db.execute(
            "INSERT INTO hold_requests VALUES (?, ?, 100, 102.5)",
            (REQUEST, DECISION),
        )
        self.db.execute(
            "INSERT INTO hold_allowed_actions VALUES (?, 'wait')",
            (REQUEST,),
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO hold_allowed_actions VALUES (?, 'shell')",
                (REQUEST,),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO automation_actions "
                "(action_id,decision_id,automation_key,action_kind,requested_at_utc,status) "
                "VALUES ('x', ?, 'B', 'pause_next_generation', ?, 'requested')",
                (DECISION, "2026-10-09T12:00:02.000Z"),
            )

    def add_inference(self, inference_id: str, engine: str, model_id: str,
                      p: float = 0.85, c: float = 0.70) -> None:
        self.db.execute(
            "INSERT INTO inference_results VALUES (?, ?, ?, ?, ?, ?, 412, 9.5, ?)",
            (inference_id, INTERACTION, engine, model_id, p, c, "2026-10-09T12:00:00.100Z"),
        )

    def test_inference_model_id_format_and_ranges(self) -> None:
        self.add_receipt(RECEIPT)
        self.add_interaction()
        self.add_inference("i1", "nrf_neuton", "0x0000F00D")
        self.add_inference("i2", "nrf_axon", "0xA1B2C3D4")
        self.add_inference("i3", "pi_fallback", "pi-heuristic-v0")
        for n, (engine, model_id) in enumerate((
            ("nrf_neuton", "0000F00D"),      # missing 0x
            ("nrf_neuton", "0x0000f00d"),    # lowercase
            ("nrf_axon", "0x000F00D"),       # 7 digits
            ("nrf_axon", "0x00000F00D"),     # 9 digits
            ("nrf_axon", "0x0000G00D"),      # not hex
        )):
            with self.subTest(model_id=model_id), self.assertRaises(sqlite3.IntegrityError):
                self.add_inference(f"bad{n}", engine, model_id)
        for n, (p, c) in enumerate(((1.01, 0.5), (-0.01, 0.5), (0.5, 1.5))):
            with self.subTest(p=p, c=c), self.assertRaises(sqlite3.IntegrityError):
                self.add_inference(f"range{n}", "nrf_neuton", "0x0000F00D", p, c)
        with self.assertRaises(sqlite3.IntegrityError):
            self.add_inference("engine", "cloud_llm", "0x0000F00D")


if __name__ == "__main__":
    unittest.main()
