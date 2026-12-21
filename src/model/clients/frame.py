"""gonogo-infer/1 frames (pi5-nrf54-contract.md section 3), stdlib only."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

SOF = 0xA5
VERSION = 0x01
HEADER = 7
MAX_FRAME = 244
MAX_PAYLOAD = MAX_FRAME - HEADER - 2


class FrameType(IntEnum):
    INFER_REQ = 0x01
    PING = 0x02
    GET_INFO = 0x03
    INFER_RESP = 0x81
    STATUS = 0x82
    INFO = 0x83
    ERROR = 0xEE


class Engine(IntEnum):
    NEUTON = 1
    AXON = 2


class ModelSelect(IntEnum):
    DEFAULT = 0
    NEUTON = 1
    AXON = 2
    BOTH = 3


def crc16_ccitt_false(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else crc << 1
            crc &= 0xFFFF
    return crc


@dataclass(frozen=True)
class Frame:
    type: int
    req_id: int
    payload: bytes


def encode_frame(frame_type: int, req_id: int, payload: bytes = b"") -> bytes:
    if not 0 <= req_id <= 0xFFFF:
        raise ValueError("req_id must fit u16")
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload too long")
    body = struct.pack("<BBHH", VERSION, frame_type, req_id, len(payload)) + payload
    return bytes([SOF]) + body + struct.pack("<H", crc16_ccitt_false(body))


class FrameDecoder:
    """Byte-stream reassembly with the contract's resync rule.

    Bytes before 0xA5 are skipped. A CRC failure drops only the leading 0xA5
    and searches again from the next byte. CRC-valid frames with another
    ``ver`` are dropped and counted; this decoder never replies.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self.crc_errors = 0
        self.version_errors = 0
        self.skipped_bytes = 0

    def feed(self, data: bytes) -> list[Frame]:
        self._buf.extend(data)
        frames: list[Frame] = []
        while True:
            start = self._buf.find(SOF)
            if start < 0:
                self.skipped_bytes += len(self._buf)
                self._buf.clear()
                return frames
            if start:
                self.skipped_bytes += start
                del self._buf[:start]
            if len(self._buf) < HEADER:
                return frames
            _ver, ftype, req_id, length = struct.unpack_from("<BBHH", self._buf, 1)
            if length > MAX_PAYLOAD:
                del self._buf[0]
                self.skipped_bytes += 1
                continue
            total = HEADER + length + 2
            if len(self._buf) < total:
                return frames
            raw = bytes(self._buf[:total])
            (crc,) = struct.unpack_from("<H", raw, total - 2)
            if crc != crc16_ccitt_false(raw[1:-2]):
                self.crc_errors += 1
                del self._buf[0]
                continue
            del self._buf[:total]
            if raw[1] != VERSION:
                self.version_errors += 1
                continue
            frames.append(Frame(ftype, req_id, raw[HEADER:HEADER + length]))


@dataclass(frozen=True)
class InferRecord:
    engine: int
    p_q: int
    c_q: int
    infer_us: int


@dataclass(frozen=True)
class InferResponse:
    status: int
    records: tuple[InferRecord, ...]


@dataclass(frozen=True)
class Status:
    proto: int
    feature_spec: int
    n_features: int
    models: int
    uptime_s: int
    infer_count: int
    error_count: int


@dataclass(frozen=True)
class Info:
    fw_build: int
    neuton_model_id: int
    axon_model_id: int


@dataclass(frozen=True)
class ErrorReply:
    code: int
    detail: int


class PayloadError(ValueError):
    """CRC-valid frame whose payload breaks the contract."""


def encode_infer_request(
    features: bytes, *, feature_spec: int = 1, model_select: int = ModelSelect.DEFAULT
) -> bytes:
    if any(b > 127 for b in features):
        raise ValueError("feature bytes must be 0..127")
    return struct.pack("<BBB", feature_spec, model_select, len(features)) + bytes(features)


def decode_infer_response(payload: bytes) -> InferResponse:
    if len(payload) < 2:
        raise PayloadError("INFER_RESP too short")
    status, count = payload[0], payload[1]
    if len(payload) != 2 + 8 * count:
        raise PayloadError("INFER_RESP length disagrees with count")
    if status != 0:
        raise PayloadError("successful INFER_RESP must carry status 0")
    records = []
    for offset in range(2, len(payload), 8):
        engine, p_q, c_q, reserved, infer_us = struct.unpack_from("<BBBBI", payload, offset)
        if engine not in (Engine.NEUTON, Engine.AXON) or reserved != 0:
            raise PayloadError("unknown engine or nonzero reserved byte")
        if c_q != abs(2 * p_q - 255):
            raise PayloadError("confidence disagrees with contract 6.3")
        records.append(InferRecord(engine, p_q, c_q, infer_us))
    return InferResponse(status, tuple(records))


def decode_status(payload: bytes) -> Status:
    if len(payload) != 14:
        raise PayloadError("STATUS must be 14 bytes")
    return Status(*struct.unpack("<BBBBIIH", payload))


def decode_info(payload: bytes) -> Info:
    if len(payload) != 12:
        raise PayloadError("INFO must be 12 bytes")
    return Info(*struct.unpack("<III", payload))


def decode_error(payload: bytes) -> ErrorReply:
    if len(payload) != 2:
        raise PayloadError("ERROR must be 2 bytes")
    return ErrorReply(payload[0], payload[1])
