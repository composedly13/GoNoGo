"""Keep the nRF54 serial link alive (contract 4.6), shared by the live hub and mock runs.

Every interval: ping a ready client, or close and reopen the port, then
handshake again. Each change goes to the hub as an ``input_status`` event,
and the screen reads ``status()``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from model.clients import NrfInferenceClient

Note = Callable[..., Any]


def maintain_link(
    client: NrfInferenceClient | None,
    open_transport: Callable[[], Any],
    *,
    clock: Callable[[], float],
    timeout_s: float,
    note: Note,
    attach: Callable[[NrfInferenceClient], None],
) -> NrfInferenceClient | None:
    """One maintenance step; returns the (possibly new) client."""

    if client is not None and client.ready:
        client.ping()
        return client
    old = client.transport if client is not None else None
    if old is not None and hasattr(old, "close"):
        try:
            old.close()
        except OSError:
            pass
    try:
        transport = open_transport()
    except (OSError, RuntimeError) as exc:
        note(state="unavailable", detail=exc.__class__.__name__)
        return client
    if client is None:
        client = NrfInferenceClient(transport, clock=clock, timeout_s=timeout_s)
        attach(client)
    else:
        client.replace_transport(transport)
    ok = client.handshake()
    note(state="ready" if ok else "not_ready", detail=client.last_failure or "")
    return client


def link_view(client: NrfInferenceClient | None, *, kind: str, configured: bool) -> dict | None:
    """Screen view of the link; ``None`` when no nRF is configured at all."""

    if client is None:
        if not configured:
            return None
        return {"kind": kind, "ready": False, "compatible": None, "last_failure": "no_device"}
    return {"kind": kind, **client.link_status()}


class NrfLink:
    """A self-contained maintained link (used by mock runs with a real or mock device)."""

    def __init__(self, open_transport: Callable[[], Any], *, kind: str, note: Note,
                 attach: Callable[[NrfInferenceClient], None], timeout_s: float = 0.150,
                 interval_s: float = 5.0, clock: Callable[[], float] = time.monotonic) -> None:
        self._open = open_transport
        self._kind = kind
        self._note = note
        self._attach = attach
        self._timeout_s = timeout_s
        self._interval_s = interval_s
        self._clock = clock
        self._next = 0.0
        self.client: NrfInferenceClient | None = None

    def tick(self) -> None:
        now = self._clock()
        if now < self._next:
            return
        self._next = now + self._interval_s
        self.client = maintain_link(self.client, self._open, clock=self._clock,
                                    timeout_s=self._timeout_s, note=self._note, attach=self._attach)

    def status(self) -> dict | None:
        return link_view(self.client, kind=self._kind, configured=True)
