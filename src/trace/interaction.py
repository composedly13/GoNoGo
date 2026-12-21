"""Canonical Interaction view shared by the Rule Gate and the Feature Builder.

Built only from a *validated, canonical* Trace (not a duplicate or conflict
receipt). Source fields are still device claims; see ``source_review``.
Hidden automation conditions (lux, pressure, occupancy) have no field here.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from trace.ingest import ValidatedEspTrace

Scope = tuple[str, str, str]


def resolve_direction(command_kind: str, post_state: bool) -> str:
    """Resulting direction (contract F4): ON/OFF as sent, TOGGLE by ``post_state``.

    The single definition used by the Rule Gate, Feature Builder, Hold
    prompt, and training labels.
    """

    if command_kind in ("ON", "OFF"):
        return command_kind
    if command_kind != "TOGGLE":
        raise ValueError(f"unknown command_kind: {command_kind}")
    return "ON" if post_state else "OFF"


@dataclass(frozen=True)
class InteractionRecord:
    interaction_id: UUID
    receipt_id: UUID
    device_id: str
    boot_id: str
    seq: int
    mono_ms: int
    source_class: str
    source_token: str
    fabric_context: str | None
    case_peer_node_id: str | None
    command_kind: str
    resolved_target: str
    pre_state: bool
    post_state: bool
    delta_t_s: float
    result: str

    @classmethod
    def from_trace(
        cls, trace: ValidatedEspTrace, *, interaction_id: UUID, receipt_id: UUID
    ) -> InteractionRecord:
        f = trace.fields
        return cls(
            interaction_id=interaction_id,
            receipt_id=receipt_id,
            device_id=trace.device_id,
            boot_id=trace.boot_id,
            seq=trace.seq,
            mono_ms=f["mono_ms"],
            source_class=f["source_class"],
            source_token=f["source_token"],
            fabric_context=f["fabric_context"],
            case_peer_node_id=f.get("case_peer_node_id"),
            command_kind=f["command_kind"],
            resolved_target=f["resolved_target"],
            pre_state=f["pre_state"],
            post_state=f["post_state"],
            delta_t_s=float(f["delta_t"]),
            result=f["result"],
        )

    @property
    def scope(self) -> Scope:
        return (self.device_id, self.boot_id, self.resolved_target)

    @property
    def direction(self) -> str:
        """Resulting direction; TOGGLE is resolved by ``post_state`` (contract F4)."""

        return resolve_direction(self.command_kind, self.post_state)

    @property
    def state_changed(self) -> bool:
        return self.pre_state != self.post_state

    @property
    def succeeded(self) -> bool:
        return self.result == "SUCCESS"


class InteractionWindow:
    """Per-scope history for one judging episode.

    A scene reset clears every scope (judging window and Feature Builder
    history together) but never touches raw receipts. A new ``boot_id``
    starts a new scope automatically because it is part of the key.
    """

    def __init__(self, *, max_records: int = 64, keep_ms: int = 120_000) -> None:
        if max_records < 8:
            raise ValueError("max_records must hold at least the K=8 feature window")
        self._max_records = max_records
        self._keep_ms = keep_ms
        self._scopes: dict[Scope, deque[InteractionRecord]] = {}

    def append(self, record: InteractionRecord) -> tuple[InteractionRecord, ...]:
        """Add a record in arrival order and return its scope history (oldest first)."""

        history = self._scopes.setdefault(record.scope, deque(maxlen=self._max_records))
        if history and record.mono_ms < history[-1].mono_ms:
            # Late or reordered delivery: keep it out of the online window.
            raise ValueError("out-of-order record for the online window")
        history.append(record)
        while history and record.mono_ms - history[0].mono_ms > self._keep_ms and len(history) > 8:
            history.popleft()
        return tuple(history)

    def history(self, scope: Scope) -> tuple[InteractionRecord, ...]:
        return tuple(self._scopes.get(scope, ()))

    def scopes(self) -> Iterable[Scope]:
        return tuple(self._scopes)

    def reset(self) -> None:
        self._scopes.clear()
