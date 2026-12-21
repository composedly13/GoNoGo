"""Pi-side nRF54 inference client (contract sections 2.7, 3, 4).

One request in flight, 150 ms deadline, no retry, late or mismatched
replies dropped. The result always says where the numbers came from:
``nrf``, ``fallback`` (only when a real Pi estimator is configured), or
``unavailable`` (Rule-only). A fallback value is never shown as nRF output,
and no number is invented when neither path is available.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from .frame import (
    Engine,
    FrameDecoder,
    FrameType,
    Info,
    ModelSelect,
    PayloadError,
    Status,
    decode_error,
    decode_info,
    decode_infer_response,
    decode_status,
    encode_frame,
    encode_infer_request,
)


class Transport(Protocol):
    def write(self, data: bytes) -> None: ...

    def read(self, timeout_s: float) -> bytes:
        """Return available bytes, or b"" when nothing arrives before timeout."""


class FallbackEstimator(Protocol):
    model_id: str

    def estimate_p_q(self, features: bytes) -> int: ...


class AiSource(StrEnum):
    NRF = "nrf"
    FALLBACK = "fallback"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class InferenceResult:
    ai_source: AiSource
    engine: str | None
    model_id: str | None
    p_q: int | None
    c_q: int | None
    infer_us: int | None
    rtt_ms: float | None
    req_id: int | None
    failure: str | None = None

    @property
    def p_repeat(self) -> float | None:
        return None if self.p_q is None else self.p_q / 255

    @property
    def confidence(self) -> float | None:
        return None if self.c_q is None else self.c_q / 255


_ENGINE_NAME = {Engine.NEUTON: "nrf_neuton", Engine.AXON: "nrf_axon"}


class NrfInferenceClient:
    def __init__(
        self,
        transport: Transport,
        *,
        clock: Callable[[], float] = time.monotonic,
        timeout_s: float = 0.150,
        feature_spec: int = 1,
        n_features: int = 68,
        model_select: int = ModelSelect.DEFAULT,
        fallback: FallbackEstimator | None = None,
        max_missed_pings: int = 3,
    ) -> None:
        self._transport = transport
        self._clock = clock
        self._timeout_s = timeout_s
        self._feature_spec = feature_spec
        self._n_features = n_features
        self._model_select = model_select
        self._fallback = fallback
        self._max_missed = max_missed_pings
        self._decoder = FrameDecoder()
        self._next_req = 0
        self.ready = False
        self.info: Info | None = None
        self.status: Status | None = None
        self.missed_pings = 0
        self.dropped_frames = 0
        self.last_failure: str | None = None
        self.last_rtt_ms: float | None = None
        self._last_features = b""

    # -- request/response core -----------------------------------------
    def _req_id(self) -> int:
        req = self._next_req
        self._next_req = (self._next_req + 1) & 0xFFFF
        return req

    def _exchange(self, frame_type: int, payload: bytes, expect: int):
        """Send one request; return (frame | None, failure, rtt_ms, req_id)."""

        req_id = self._req_id()
        start = self._clock()
        deadline = start + self._timeout_s
        try:
            self._transport.write(encode_frame(frame_type, req_id, payload))
        except OSError:
            self.ready = False
            return None, "io_error", None, req_id
        while True:
            remaining = deadline - self._clock()
            if remaining <= 0:
                return None, "timeout", None, req_id
            try:
                data = self._transport.read(remaining)
            except OSError:
                self.ready = False
                return None, "io_error", None, req_id
            for frame in self._decoder.feed(data):
                if frame.req_id != req_id:
                    self.dropped_frames += 1  # late reply to an older request
                    continue
                rtt_ms = (self._clock() - start) * 1000
                if frame.type == FrameType.ERROR:
                    try:
                        err = decode_error(frame.payload)
                    except PayloadError:
                        return None, "bad_error_frame", rtt_ms, req_id
                    return None, f"nrf_error_{err.code}", rtt_ms, req_id
                if frame.type != expect:
                    self.dropped_frames += 1
                    continue
                if self._clock() > deadline:
                    return None, "timeout", None, req_id
                return frame, None, rtt_ms, req_id

    def replace_transport(self, transport: Transport) -> None:
        """Swap in a reopened port (contract 4.6); requires a new handshake."""

        self._transport = transport
        self._decoder = FrameDecoder()
        self.ready = False
        self.missed_pings = 0

    @property
    def transport(self) -> Transport:
        return self._transport

    # -- startup and health (contract 2.7, 4.6) ------------------------
    def handshake(self) -> bool:
        frame, failure, _, _ = self._exchange(FrameType.GET_INFO, b"", FrameType.INFO)
        if frame is None:
            return self._not_ready(failure or "no_info")
        try:
            self.info = decode_info(frame.payload)
        except PayloadError:
            return self._not_ready("bad_info")
        status = self.ping()
        if status is None:
            return self._not_ready(self.last_failure or "no_status")
        if status.feature_spec != self._feature_spec or status.n_features != self._n_features:
            return self._not_ready("feature_spec_mismatch")
        self.ready = True
        self.last_failure = None
        return True

    def ping(self) -> Status | None:
        frame, failure, rtt_ms, _ = self._exchange(FrameType.PING, b"", FrameType.STATUS)
        if rtt_ms is not None:
            self.last_rtt_ms = rtt_ms
        if frame is None:
            self.missed_pings += 1
            self.last_failure = failure
            if self.missed_pings >= self._max_missed:
                self.ready = False
            return None
        try:
            self.status = decode_status(frame.payload)
        except PayloadError:
            self.missed_pings += 1
            self.last_failure = "bad_status"
            return None
        self.missed_pings = 0
        return self.status

    def link_status(self) -> dict:
        """What the screen shows about the link: alive, contract-compatible, which model."""

        info, status = self.info, self.status
        compatible = None
        if status is not None:
            compatible = (status.feature_spec == self._feature_spec
                          and status.n_features == self._n_features and status.models != 0)
        engines = []
        if status is not None:
            if status.models & 0x01:
                engines.append("neuton")
            if status.models & 0x02:
                engines.append("axon")
        model_id = None
        if info is not None:
            value = info.axon_model_id if "axon" in engines else info.neuton_model_id
            model_id = f"0x{value:08X}"
        return {
            "ready": self.ready,
            "compatible": compatible,
            "fw_build": None if info is None else f"0x{info.fw_build:X}",
            "feature_spec": None if status is None else status.feature_spec,
            "n_features": None if status is None else status.n_features,
            "expected": {"feature_spec": self._feature_spec, "n_features": self._n_features},
            "engines": engines,
            "model_id": model_id,
            "last_rtt_ms": None if self.last_rtt_ms is None else round(self.last_rtt_ms, 1),
            "uptime_s": None if status is None else status.uptime_s,
            "infer_count": None if status is None else status.infer_count,
            "error_count": None if status is None else status.error_count,
            "missed_pings": self.missed_pings,
            "last_failure": self.last_failure,
        }

    def _not_ready(self, failure: str) -> bool:
        self.ready = False
        self.last_failure = failure
        return False

    # -- inference -------------------------------------------------------
    def infer(self, features: bytes) -> InferenceResult:
        if len(features) != self._n_features:
            raise ValueError("feature vector length disagrees with feature_spec")
        self._last_features = bytes(features)
        if not self.ready:
            return self._fallback_result(None, self.last_failure or "not_ready")
        payload = encode_infer_request(
            features, feature_spec=self._feature_spec, model_select=self._model_select
        )
        frame, failure, rtt_ms, req_id = self._exchange(
            FrameType.INFER_REQ, payload, FrameType.INFER_RESP
        )
        if frame is None:
            self.last_failure = failure
            return self._fallback_result(req_id, failure or "no_response")
        try:
            response = decode_infer_response(frame.payload)
        except PayloadError:
            return self._fallback_result(req_id, "bad_infer_resp")
        if not response.records:
            return self._fallback_result(req_id, "empty_infer_resp")
        record = response.records[0]
        self.last_rtt_ms = rtt_ms
        return InferenceResult(
            ai_source=AiSource.NRF,
            engine=_ENGINE_NAME[Engine(record.engine)],
            model_id=self._model_id(record.engine),
            p_q=record.p_q,
            c_q=record.c_q,
            infer_us=record.infer_us,
            rtt_ms=rtt_ms,
            req_id=req_id,
        )

    def _model_id(self, engine: int) -> str | None:
        if self.info is None:
            return None
        value = self.info.neuton_model_id if engine == Engine.NEUTON else self.info.axon_model_id
        return f"0x{value:08X}"

    def _fallback_result(self, req_id: int | None, failure: str) -> InferenceResult:
        return fallback_result(self._fallback, self._last_features, req_id, failure)


def fallback_result(
    estimator: FallbackEstimator | None, features: bytes, req_id: int | None, failure: str
) -> InferenceResult:
    if estimator is None:
        return InferenceResult(AiSource.UNAVAILABLE, None, None, None, None, None, None, req_id, failure)
    p_q = estimator.estimate_p_q(features)
    if type(p_q) is not int or not 0 <= p_q <= 255:
        return InferenceResult(
            AiSource.UNAVAILABLE, None, None, None, None, None, None, req_id, "bad_fallback"
        )
    return InferenceResult(
        AiSource.FALLBACK, "pi_fallback", estimator.model_id, p_q, abs(2 * p_q - 255),
        None, None, req_id, failure,
    )
