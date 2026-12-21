"""Single-writer SQLite recorder for proposed ESP Interaction Trace receipts.

This is a host-side storage adapter, not an MQTT/USB receiver or a CASE
authentication hook. A raw receipt is committed before parsing starts. A
crash during assessment therefore leaves a recoverable, unassessed receipt.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import timezone
from pathlib import Path
from uuid import UUID, uuid4

from trace.ingest import TraceValidationError, parse_esp_trace
from trace.source_review import CandidateBinding, SourceObservation

from .contracts import RawTraceReceipt, TraceValidity

SCHEMA_VERSION = 2
# version -> statement that upgrades it by one; must match the schema file.
_MIGRATIONS = {
    1: (
        "CREATE TABLE feature_vectors ("
        "interaction_id TEXT PRIMARY KEY REFERENCES interaction_traces(interaction_id), "
        "feature_spec INTEGER NOT NULL CHECK (feature_spec BETWEEN 1 AND 255), "
        "features BLOB NOT NULL CHECK (length(features) BETWEEN 1 AND 255), "
        "history_len INTEGER NOT NULL CHECK (history_len >= 1), "
        "lookback_first_interaction_id TEXT NOT NULL REFERENCES interaction_traces(interaction_id), "
        "built_at_utc TEXT NOT NULL)"
    ),
}


@dataclass(frozen=True)
class StoredTraceResult:
    receipt_id: UUID
    interaction_id: UUID | None
    validity: TraceValidity
    sequence_status: str | None
    unresolved_gap_count: int | None
    rejection_code: str | None
    source_evidence: str = "device_claim_only"

    @property
    def is_new_interaction(self) -> bool:
        return self.validity is TraceValidity.VALID and self.sequence_status not in (
            "duplicate", "conflict"
        )


class SQLiteTraceRecorder:
    """Own one SQLite connection; callers serialize writes through this object.

    ``record`` never acknowledges a message before its raw bytes are committed.
    Pending assessments are retried in receipt insertion order on startup and
    before a newly received message is assessed. No network input is opened.
    """

    def __init__(self, path: str | Path, schema_path: str | Path) -> None:
        self._db = sqlite3.connect(str(path), timeout=5)
        self._deferred: set[str] = set()
        try:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._db.execute("PRAGMA busy_timeout = 5000")
            if str(path) != ":memory:":
                self._db.execute("PRAGMA journal_mode = WAL")
                self._db.execute("PRAGMA synchronous = FULL")
            self._initialize(Path(schema_path))
            self.process_pending(strict=False)  # an odd old receipt must not stop the hub starting
        except BaseException:
            self._db.close()
            raise

    def __enter__(self) -> SQLiteTraceRecorder:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def decision_store(self):
        """Decision/Hold/marker writer sharing this single connection."""

        from .decision_store import SQLiteDecisionStore

        return SQLiteDecisionStore(self._db)

    def _initialize(self, schema_path: Path) -> None:
        tables = {
            row[0] for row in self._db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if not tables:
            self._db.executescript(schema_path.read_text(encoding="utf-8"))
            self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        else:
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if version not in _MIGRATIONS and version != SCHEMA_VERSION:
                raise ValueError("unsupported or unversioned recorder database")
            while version != SCHEMA_VERSION:
                # Additive only: existing rows are never rewritten.
                with self._db:
                    self._db.execute(_MIGRATIONS[version])
                    version += 1
                    self._db.execute(f"PRAGMA user_version = {version}")
        for table, columns in {
            "raw_receipts": ("receipt_id", "received_at_utc", "transport", "payload"),
            "interaction_traces": ("interaction_id", "first_receipt_id", "device_id", "boot_id", "seq"),
            "receipt_assessments": ("receipt_id", "interaction_id", "validity", "sequence_status"),
        }.items():
            actual = tuple(row[1] for row in self._db.execute(f"PRAGMA table_info({table})"))
            if actual[:len(columns)] != columns:
                raise ValueError(f"incompatible recorder table: {table}")

    def record(self, receipt: RawTraceReceipt) -> StoredTraceResult:
        """Commit exact bytes first, then assess; a failed assessment is retryable."""

        self.save_raw(receipt)
        self.process_pending()
        result = self.get_assessment(receipt.receipt_id)
        assert result is not None
        return result

    def save_raw(self, receipt: RawTraceReceipt) -> None:
        """Commit one immutable receipt; safe boundary for transport acknowledgement.

        Parsing and policy are intentionally absent from this method. A caller
        must not claim the Trace is valid merely because this commit succeeded.
        """

        stamp = receipt.received_at.astimezone(timezone.utc).isoformat(
            timespec="milliseconds"
        ).replace("+00:00", "Z")
        with self._db:
            self._db.execute(
                "INSERT INTO raw_receipts (receipt_id, received_at_utc, transport, payload) "
                "VALUES (?, ?, ?, ?)",
                (str(receipt.receipt_id), stamp, receipt.transport.value, receipt.payload),
            )

    def process_pending(self, *, strict: bool = True) -> int:
        """Finish committed raw receipts left unassessed by a prior crash.

        A receipt whose assessment raises for a reason other than storage is
        deferred for this process, so later receipts still get assessed; it is
        retried after a restart. With ``strict`` that first error is re-raised
        once so the caller can report it.
        """

        pending = self._db.execute(
            "SELECT r.receipt_id FROM raw_receipts AS r "
            "LEFT JOIN receipt_assessments AS a ON a.receipt_id = r.receipt_id "
            "WHERE a.receipt_id IS NULL ORDER BY r.rowid"
        ).fetchall()
        failure: Exception | None = None
        for (receipt_id,) in pending:
            if receipt_id in self._deferred:
                continue
            try:
                self._assess_one(receipt_id)
            except sqlite3.Error:
                raise  # storage fault (lock, disk): leave it pending and retry later
            except Exception as exc:  # noqa: BLE001 - one odd payload must not block later ones
                # Not storage: stays pending (retried after a restart) but skipped from now on.
                self._deferred.add(receipt_id)
                failure = failure or exc
        if failure is not None and strict:
            raise failure
        return len(pending)

    @property
    def deferred(self) -> int:
        """Receipts whose assessment raised in this process; still pending on disk."""

        return len(self._deferred)

    def get_assessment(self, receipt_id: UUID) -> StoredTraceResult | None:
        row = self._db.execute(
            "SELECT interaction_id, validity, sequence_status, unresolved_gap_count, "
            "rejection_code, source_evidence FROM receipt_assessments WHERE receipt_id = ?",
            (str(receipt_id),),
        ).fetchone()
        if row is None:
            return None
        interaction_id, validity, status, gaps, rejection, evidence = row
        return StoredTraceResult(
            receipt_id, UUID(interaction_id) if interaction_id else None,
            TraceValidity(validity), status, gaps, rejection, evidence,
        )

    def register_pending_binding(
        self,
        *,
        registry_version: str,
        fabric_context: str,
        case_peer_node_id: str,
        controller_alias: str,
    ) -> UUID:
        """Store a configured CASE identity as a candidate, never as proof."""

        import re

        if not registry_version or not registry_version.strip():
            raise ValueError("registry_version is required")
        if not re.fullmatch(r"[0-9A-Fa-f]{16}", fabric_context):
            raise ValueError("fabric_context must be 16 hex digits")
        if not re.fullmatch(r"[0-9A-Fa-f]{16}", case_peer_node_id):
            raise ValueError("case_peer_node_id must be 16 hex digits")
        if controller_alias not in ("A", "B"):
            raise ValueError("controller_alias must be A or B")
        binding_id = uuid4()
        with self._db:
            self._db.execute(
                "INSERT INTO source_bindings (binding_id, registry_version, fabric_context, "
                "case_peer_node_id, controller_alias, evidence_status) "
                "VALUES (?, ?, ?, ?, ?, 'pending')",
                (
                    str(binding_id), registry_version, fabric_context.upper(),
                    case_peer_node_id.upper(), controller_alias,
                ),
            )
        return binding_id

    def list_bindings(self, registry_version: str) -> tuple[CandidateBinding, ...]:
        rows = self._db.execute(
            "SELECT binding_id, registry_version, fabric_context, case_peer_node_id, "
            "controller_alias, evidence_status FROM source_bindings "
            "WHERE registry_version = ? ORDER BY binding_id", (registry_version,)
        ).fetchall()
        return tuple(
            CandidateBinding(UUID(row[0]), *row[1:]) for row in rows
        )

    def get_source_observation(self, receipt_id: UUID) -> SourceObservation | None:
        """Read one assessment plus canonical Trace identity without parsing raw again."""

        row = self._db.execute(
            "SELECT a.validity, a.sequence_status, a.unresolved_gap_count, "
            "a.source_evidence, t.source_class, t.fabric_context, t.case_peer_node_id, "
            "t.group_id, t.time_synced FROM receipt_assessments AS a "
            "LEFT JOIN interaction_traces AS t ON t.interaction_id = a.interaction_id "
            "WHERE a.receipt_id = ?", (str(receipt_id),)
        ).fetchone()
        if row is None:
            exists = self._db.execute(
                "SELECT 1 FROM raw_receipts WHERE receipt_id = ?", (str(receipt_id),)
            ).fetchone()
            if exists is None:
                raise KeyError(f"unknown receipt_id: {receipt_id}")
            return None
        validity, status, gaps, evidence, kind, fabric, peer, group, synced = row
        return SourceObservation(
            receipt_id, validity, status, gaps, evidence, kind, fabric, peer,
            group, bool(synced) if synced is not None else None,
        )

    def _gap_count(self, device_id: str, boot_id: str) -> int:
        seqs = [
            row[0] for row in self._db.execute(
                "SELECT seq FROM interaction_traces WHERE device_id = ? AND boot_id = ? "
                "ORDER BY seq", (device_id, boot_id)
            )
        ]
        return seqs[-1] - seqs[0] + 1 - len(seqs) if seqs else 0

    def _assess_one(self, receipt_id: str) -> None:
        # The assessment and any new canonical interaction commit together.
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            payload_row = self._db.execute(
                "SELECT payload FROM raw_receipts WHERE receipt_id = ?", (receipt_id,)
            ).fetchone()
            if payload_row is None:
                raise ValueError("pending receipt disappeared")
            try:
                trace = parse_esp_trace(payload_row[0])
            except TraceValidationError:
                self._db.execute(
                    "INSERT INTO receipt_assessments "
                    "(receipt_id, validity, rejection_code) VALUES (?, 'invalid', 'invalid_trace_profile')",
                    (receipt_id,),
                )
                return

            device, boot, seq = trace.device_id, trace.boot_id, trace.seq
            prior = self._db.execute(
                "SELECT t.interaction_id, r.payload FROM interaction_traces AS t "
                "JOIN raw_receipts AS r ON r.receipt_id = t.first_receipt_id "
                "WHERE t.device_id = ? AND t.boot_id = ? AND t.seq = ?",
                (device, boot, seq),
            ).fetchone()
            if prior is not None:
                interaction_id = prior[0]
                status = (
                    "duplicate" if parse_esp_trace(prior[1]).fields == trace.fields else "conflict"
                )
            else:
                latest = self._db.execute(
                    "SELECT boot_id FROM interaction_traces WHERE device_id = ? "
                    "ORDER BY rowid DESC LIMIT 1", (device,)
                ).fetchone()
                bounds = self._db.execute(
                    "SELECT MIN(seq), MAX(seq) FROM interaction_traces "
                    "WHERE device_id = ? AND boot_id = ?", (device, boot)
                ).fetchone()
                low, high = bounds
                if low is None:
                    status = "first" if latest is None else "boot_change"
                elif latest is not None and latest[0] != boot:
                    status = "older_boot"
                elif seq > high:
                    status = "gap" if seq > high + 1 else "in_order"
                elif seq > low:
                    status = "late_fill"
                else:
                    status = "out_of_order"
                interaction_id = str(uuid4())
                fields = trace.fields
                self._db.execute(
                    "INSERT INTO interaction_traces ("
                    "interaction_id, first_receipt_id, device_id, boot_id, seq, timestamp_utc, "
                    "mono_ms, time_synced, source_class, source_token, fabric_context, "
                    "case_peer_node_id, group_id, auth_mode, command_kind, resolved_target, "
                    "pre_state, post_state, result, delta_t_s"
                    ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        interaction_id, receipt_id, device, boot, seq, fields["timestamp"],
                        fields["mono_ms"], int(fields["time_synced"]), fields["source_class"],
                        fields["source_token"], fields["fabric_context"],
                        fields.get("case_peer_node_id"), fields.get("group_id"),
                        fields["auth_mode"], fields["command_kind"], fields["resolved_target"],
                        int(fields["pre_state"]), int(fields["post_state"]), fields["result"],
                        fields["delta_t"],
                    ),
                )
            self._db.execute(
                "INSERT INTO receipt_assessments (receipt_id, interaction_id, validity, "
                "sequence_status, unresolved_gap_count) VALUES (?, ?, 'valid', ?, ?)",
                (receipt_id, interaction_id, status, self._gap_count(device, boot)),
            )
