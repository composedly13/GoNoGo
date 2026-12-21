"""Persist episodes, inference, Gate decisions, Hold, A actions, and markers.

Uses the recorder's single SQLite connection (one writer). Raw receipts are
never modified. A row here records what the hub *decided or did*; it is not
Source authentication and not a measurement claim.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from uuid import UUID, uuid4


def _utc(at: datetime) -> str:
    if at.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return at.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class SQLiteDecisionStore:
    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db

    def start_episode(self, episode_id: UUID, scene: str | None, at: datetime) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO episodes (episode_id, scene_code, started_at_utc) VALUES (?, ?, ?)",
                (str(episode_id), scene, _utc(at)),
            )

    def end_episode(self, episode_id: UUID, at: datetime) -> None:
        with self._db:
            self._db.execute(
                "UPDATE episodes SET ended_at_utc = ? WHERE episode_id = ? AND ended_at_utc IS NULL",
                (_utc(at), str(episode_id)),
            )

    def record_inference(
        self, interaction_id: UUID, *, engine: str, model_id: str | None, p_q: int, c_q: int,
        infer_us: int | None, rtt_ms: float | None, at: datetime,
    ) -> UUID:
        inference_id = uuid4()
        with self._db:
            self._db.execute(
                "INSERT INTO inference_results (inference_id, interaction_id, engine, model_id, "
                "p_repeat, confidence, infer_us, rtt_ms, observed_at_utc) VALUES (?,?,?,?,?,?,?,?,?)",
                (str(inference_id), str(interaction_id), engine, model_id or "unknown",
                 p_q / 255, c_q / 255, infer_us, rtt_ms, _utc(at)),
            )
        return inference_id

    def record_features(
        self, interaction_id: UUID, *, feature_spec: int, features: bytes, history_len: int,
        lookback_first_interaction_id: UUID, at: datetime,
    ) -> None:
        """Keep the exact online feature bytes; training export reads these."""

        with self._db:
            self._db.execute(
                "INSERT INTO feature_vectors (interaction_id, feature_spec, features, history_len, "
                "lookback_first_interaction_id, built_at_utc) VALUES (?,?,?,?,?,?)",
                (str(interaction_id), feature_spec, bytes(features), history_len,
                 str(lookback_first_interaction_id), _utc(at)),
            )

    def record_decision(
        self, decision_id: UUID, *, receipt_id: UUID, interaction_id: UUID, episode_id: UUID,
        inference_id: UUID | None, binding_id: UUID | None, label: str, reason: str,
        policy_version: str, at: datetime,
    ) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO gate_decisions (decision_id, trigger_receipt_id, interaction_id, "
                "episode_id, inference_id, source_binding_id, decision_label, reason_code, "
                "policy_version, decided_at_utc) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (str(decision_id), str(receipt_id), str(interaction_id), str(episode_id),
                 str(inference_id) if inference_id else None,
                 str(binding_id) if binding_id else None, label, reason, policy_version, _utc(at)),
            )

    def record_hold_request(
        self, request_id: UUID, decision_id: UUID, created_mono_s: float, deadline_mono_s: float,
        actions: frozenset[str],
    ) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO hold_requests (request_id, decision_id, created_mono_s, deadline_mono_s) "
                "VALUES (?,?,?,?)",
                (str(request_id), str(decision_id), created_mono_s, deadline_mono_s),
            )
            self._db.executemany(
                "INSERT INTO hold_allowed_actions (request_id, action) VALUES (?, ?)",
                [(str(request_id), action) for action in sorted(actions)],
            )

    def record_hold_resolution(
        self, request_id: UUID, *, status: str, received_mono_s: float, action_text: str | None,
        reason_text: str | None, model_id: str | None, applied: bool,
        runtime_version: str | None = None,
    ) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO hold_responses (response_id, request_id, received_mono_s, action_text, "
                "reason_text, model_id, runtime_version, resolution_status, applied) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (str(uuid4()), str(request_id), received_mono_s, action_text, reason_text,
                 model_id, runtime_version, status, int(applied)),
            )

    def record_automation_action(
        self, *, decision_id: UUID | None, kind: str, requested_at: datetime,
        applied_at: datetime | None, status: str,
    ) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO automation_actions (action_id, decision_id, automation_key, action_kind, "
                "requested_at_utc, applied_at_utc, status) VALUES (?,?,'A',?,?,?,?)",
                (str(uuid4()), str(decision_id) if decision_id else None, kind,
                 _utc(requested_at), _utc(applied_at) if applied_at else None, status),
            )

    def record_marker(self, episode_id: UUID, kind: str, at: datetime, note: str = "") -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO operation_markers (marker_id, episode_id, marker_kind, recorded_at_utc, note) "
                "VALUES (?,?,?,?,?)",
                (str(uuid4()), str(episode_id), kind, _utc(at), note),
            )
