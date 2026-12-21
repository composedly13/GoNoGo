"""Feed static bytes through the same Pi ingress used by future adapters."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from uuid import UUID

from rpi5.app.trace_ingress import TraceIngress
from trace.recorder import TraceTransport


class MockTraceSource:
    def __init__(self, ingress: TraceIngress) -> None:
        self._ingress = ingress

    def replay(
        self, payloads: Iterable[bytes], *, on_persisted: Callable[[UUID], None] | None = None
    ) -> list[UUID]:
        """Notify only after each durable raw commit; stop on storage failure."""

        receipt_ids: list[UUID] = []
        for payload in payloads:
            receipt_id = self._ingress.accept(payload, TraceTransport.MOCK)
            receipt_ids.append(receipt_id)
            if on_persisted is not None:
                on_persisted(receipt_id)
        return receipt_ids
