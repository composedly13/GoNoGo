"""Mock nRF54 that speaks gonogo-infer/1 over an in-memory transport.

The p_repeat it returns is a *test fixture*, not a model output. Use it to
exercise the Pi client (timeouts, late replies, CRC loss, ERROR frames) and
to label anything it produces as ``mock`` on screen.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass, field

from model.clients.frame import (
    Engine,
    FrameDecoder,
    FrameType,
    encode_frame,
)

from .clock import VirtualClock


@dataclass
class MockNrfBehavior:
    p_q_for: Callable[[bytes], int] = lambda features: 64
    latency_s: float = 0.010
    infer_us: int = 400
    feature_spec: int = 1
    n_features: int = 68
    engine: int = Engine.NEUTON
    drop_next: int = 0
    corrupt_next: int = 0
    error_code_next: int | None = None
    offline: bool = False
    fw_build: int = 0x00000001
    neuton_model_id: int = 0x0000F00D
    axon_model_id: int = 0
    log: list[str] = field(default_factory=list)


class MockNrfTransport:
    """Implements the client's Transport; replies arrive after ``latency_s``
    of *virtual* time, so a slow reply really is late for the client."""

    def __init__(self, clock: VirtualClock, behavior: MockNrfBehavior | None = None) -> None:
        self.clock = clock
        self.behavior = behavior or MockNrfBehavior()
        self._decoder = FrameDecoder()
        self._pending: list[tuple[float, bytes]] = []
        self.infer_count = 0

    def write(self, data: bytes) -> None:
        if self.behavior.offline:
            raise OSError("mock nRF unplugged")
        for frame in self._decoder.feed(data):
            reply = self._handle(frame.type, frame.req_id, frame.payload)
            if reply is None:
                continue
            if self.behavior.drop_next:
                self.behavior.drop_next -= 1
                self.behavior.log.append(f"drop {frame.req_id}")
                continue
            if self.behavior.corrupt_next:
                self.behavior.corrupt_next -= 1
                reply = reply[:-1] + bytes([reply[-1] ^ 0xFF])
            self._pending.append((self.clock() + self.behavior.latency_s, reply))

    def read(self, timeout_s: float) -> bytes:
        if self.behavior.offline:
            raise OSError("mock nRF unplugged")
        deadline = self.clock() + timeout_s
        ready = [item for item in self._pending if item[0] <= deadline]
        if not ready:
            self.clock.set(max(self.clock(), deadline))
            return b""
        at, data = min(ready, key=lambda item: item[0])
        self._pending.remove((at, data))
        self.clock.set(max(self.clock(), at))
        return data

    def _handle(self, ftype: int, req_id: int, payload: bytes) -> bytes | None:
        b = self.behavior
        if b.error_code_next is not None:
            code, b.error_code_next = b.error_code_next, None
            return encode_frame(FrameType.ERROR, req_id, bytes([code, ftype]))
        if ftype == FrameType.PING:
            body = struct.pack(
                "<BBBBIIH", 1, b.feature_spec, b.n_features, 0b01, 0, self.infer_count, 0
            )
            return encode_frame(FrameType.STATUS, req_id, body)
        if ftype == FrameType.GET_INFO:
            body = struct.pack("<III", b.fw_build, b.neuton_model_id, b.axon_model_id)
            return encode_frame(FrameType.INFO, req_id, body)
        if ftype == FrameType.INFER_REQ:
            spec, _select, n = payload[0], payload[1], payload[2]
            features = payload[3:]
            if spec != b.feature_spec:
                return encode_frame(FrameType.ERROR, req_id, bytes([5, ftype]))
            if n != len(features) or n != b.n_features:
                return encode_frame(FrameType.ERROR, req_id, bytes([3, ftype]))
            self.infer_count += 1
            p_q = b.p_q_for(bytes(features))
            body = struct.pack("<BB", 0, 1) + struct.pack(
                "<BBBBI", b.engine, p_q, abs(2 * p_q - 255), 0, b.infer_us
            )
            return encode_frame(FrameType.INFER_RESP, req_id, body)
        return encode_frame(FrameType.ERROR, req_id, bytes([4, ftype]))
