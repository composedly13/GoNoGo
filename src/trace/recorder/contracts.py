"""Transport-independent in-memory receipt and validation contracts.

No persistence, Source authentication, dataset generation, or policy decision
is performed here. A caller must persist the raw receipt before using a
validation result in a live pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID

from trace.ingest import TraceSequenceTracker, TraceValidationError, parse_esp_trace


class TraceTransport(StrEnum):
    MQTT = "mqtt"
    USB = "usb"
    MOCK = "mock"


class TraceValidity(StrEnum):
    VALID = "valid"
    INVALID = "invalid"


@dataclass(frozen=True)
class RawTraceReceipt:
    """One received message, including a duplicate or malformed message."""

    receipt_id: UUID
    received_at_utc: datetime
    transport: TraceTransport
    payload: bytes

    def __post_init__(self) -> None:
        if not isinstance(self.receipt_id, UUID):
            raise ValueError("receipt_id must be a UUID")
        if not isinstance(self.received_at_utc, datetime):
            raise ValueError("received_at_utc must be a datetime")
        if self.received_at_utc.tzinfo is None or self.received_at_utc.utcoffset() is None:
            raise ValueError("received_at_utc must include a timezone")
        if not isinstance(self.transport, TraceTransport):
            raise ValueError("transport must be a TraceTransport")
        if not isinstance(self.payload, bytes):
            raise ValueError("payload must be bytes")

    @property
    def received_at(self) -> datetime:
        return self.received_at_utc.astimezone(timezone.utc)


@dataclass(frozen=True)
class TraceAssessment:
    """A separate assessment linked to one immutable raw receipt.

    Device-reported Source fields are only structurally checked. Neither
    ``valid`` nor ``in_order`` means CASE attribution is proven.
    """

    receipt_id: UUID
    validity: TraceValidity
    sequence_status: str | None
    unresolved_gap_count: int | None
    device_id: str | None
    boot_id: str | None
    seq: int | None
    rejection_code: str | None

    @property
    def source_evidence(self) -> str:
        return "device_claim_only"


def assess_receipt(receipt: RawTraceReceipt, tracker: TraceSequenceTracker) -> TraceAssessment:
    """Validate a receipt and update sequence hints only for valid messages.

    The function never mutates the raw receipt and never assigns A/B/LOCAL
    Routine labels. Persistence and transport acknowledgements are separate.
    """

    try:
        trace = parse_esp_trace(receipt.payload)
    except TraceValidationError:
        return TraceAssessment(
            receipt_id=receipt.receipt_id,
            validity=TraceValidity.INVALID,
            sequence_status=None,
            unresolved_gap_count=None,
            device_id=None,
            boot_id=None,
            seq=None,
            rejection_code="invalid_trace_profile",
        )
    observation = tracker.observe(trace)
    return TraceAssessment(
        receipt_id=receipt.receipt_id,
        validity=TraceValidity.VALID,
        sequence_status=observation.status,
        unresolved_gap_count=observation.missing_count,
        device_id=trace.device_id,
        boot_id=trace.boot_id,
        seq=trace.seq,
        rejection_code=None,
    )
