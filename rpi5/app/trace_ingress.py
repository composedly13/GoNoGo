"""Transport-neutral receipt ingress for the Pi host.

An adapter may acknowledge *storage* only after ``accept`` returns. This
module does not implement MQTT, USB framing, CASE authentication, or policy.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Protocol
from uuid import UUID, uuid4

from trace.recorder import RawTraceReceipt, TraceTransport


class RawReceiptStore(Protocol):
    def save_raw(self, receipt: RawTraceReceipt) -> None: ...


class TraceIngress:
    """Create a Pi-side receipt ID and persist one received byte string."""

    def __init__(
        self,
        store: RawReceiptStore,
        *,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], UUID] | None = None,
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._id_factory = id_factory or uuid4

    def accept(self, payload: bytes, transport: TraceTransport) -> UUID:
        """Return only after raw commit; let storage errors propagate to caller."""

        receipt = RawTraceReceipt(self._id_factory(), self._clock(), transport, payload)
        self._store.save_raw(receipt)
        return receipt.receipt_id
