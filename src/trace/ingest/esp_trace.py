"""Dependency-free, transport-independent validation of proposed trace/1 JSON.

The fields are device claims until compared with actual Matter/CASE evidence.
Callers must retain the raw message, including rejected and duplicate messages.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from trace.schema import COMMAND_KINDS, REQUIRED_FIELDS, SOURCE_CLASSES

MAX_MESSAGE_BYTES = 16 * 1024
MAX_INT = 2**63 - 1  # SQLite INTEGER; larger values cannot be stored
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z\Z")
_DEVICE = re.compile(r"esp32s3-[0-9a-f]{6}\Z")
_BOOT = re.compile(r"[0-9a-fA-F]{8}\Z")
_HEX16 = re.compile(r"[0-9A-Fa-f]{16}\Z")
_HEX4 = re.compile(r"[0-9A-Fa-f]{4}\Z")
_TARGET = re.compile(r"ep[1-9][0-9]*/OnOff\Z")
_EXTENSIONS = ("schema_version", "device_id", "boot_id", "seq", "mono_ms", "time_synced")
_FORBIDDEN_DEVICE_FIELDS = ("controller_label", "p_repeat", "confidence", "decision")


class TraceValidationError(ValueError):
    """The payload is not a valid instance of the proposed ESP trace/1 profile."""


def _pairs_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise TraceValidationError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise TraceValidationError(f"non-finite JSON number: {value}")


def _hex_field(value: Any, pattern: re.Pattern[str], name: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise TraceValidationError(f"invalid {name}")
    return value.upper()


@dataclass(frozen=True)
class ValidatedEspTrace:
    """Validated structure, not verified authentication or a policy decision."""

    raw: bytes
    fields: dict[str, Any]

    @property
    def device_id(self) -> str:
        return self.fields["device_id"]

    @property
    def boot_id(self) -> str:
        return self.fields["boot_id"].lower()

    @property
    def seq(self) -> int:
        return self.fields["seq"]


def parse_esp_trace(payload: bytes | str) -> ValidatedEspTrace:
    """Parse one UTF-8 JSON object using the *proposed* ESP trace/1 profile.

    This does not change the repository's baseline Interaction Trace schema.
    It accepts neither transport metadata nor a caller-supplied Source label.
    """

    if isinstance(payload, str):
        raw = payload.encode("utf-8")
    elif isinstance(payload, bytes):
        raw = payload
    else:
        raise TraceValidationError("payload must be bytes or text")
    if len(raw) > MAX_MESSAGE_BYTES:
        raise TraceValidationError("trace message exceeds size limit")
    try:
        document = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs_without_duplicates,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TraceValidationError("invalid UTF-8 JSON") from exc
    except RecursionError as exc:  # deeply nested arrays/objects
        raise TraceValidationError("JSON nested too deeply") from exc
    if not isinstance(document, dict):
        raise TraceValidationError("trace must be a JSON object")

    missing = (set(REQUIRED_FIELDS) | set(_EXTENSIONS)) - document.keys()
    if missing:
        raise TraceValidationError(f"missing required fields: {', '.join(sorted(missing))}")
    forbidden = set(_FORBIDDEN_DEVICE_FIELDS) & document.keys()
    if forbidden:
        raise TraceValidationError(f"device trace contains policy fields: {', '.join(sorted(forbidden))}")
    if document["schema_version"] != "trace/1":
        raise TraceValidationError("unsupported ESP trace profile")
    if not isinstance(document["device_id"], str) or not _DEVICE.fullmatch(document["device_id"]):
        raise TraceValidationError("invalid device_id")
    _hex_field(document["boot_id"], _BOOT, "boot_id")
    if type(document["seq"]) is not int or not 1 <= document["seq"] <= MAX_INT:
        raise TraceValidationError("seq must be a positive integer")
    if type(document["mono_ms"]) is not int or not 0 <= document["mono_ms"] <= MAX_INT:
        raise TraceValidationError("mono_ms must be a nonnegative integer")
    if type(document["time_synced"]) is not bool:
        raise TraceValidationError("time_synced must be boolean")
    if not isinstance(document["timestamp"], str) or not _TIMESTAMP.fullmatch(document["timestamp"]):
        raise TraceValidationError("timestamp must be UTC with millisecond precision")
    try:
        datetime.strptime(document["timestamp"], "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError as exc:
        raise TraceValidationError("timestamp is not a real UTC date-time") from exc
    if document["source_class"] not in SOURCE_CLASSES:
        raise TraceValidationError("invalid source_class")
    if document["command_kind"] not in COMMAND_KINDS:
        raise TraceValidationError("invalid command_kind")
    if not isinstance(document["resolved_target"], str) or not _TARGET.fullmatch(document["resolved_target"]):
        raise TraceValidationError("invalid OnOff target")
    if type(document["pre_state"]) is not bool or type(document["post_state"]) is not bool:
        raise TraceValidationError("ESP OnOff states must be boolean")
    if not isinstance(document["result"], str) or not document["result"]:
        raise TraceValidationError("invalid result")
    delta_t = document["delta_t"]
    if type(delta_t) not in (int, float) or not math.isfinite(delta_t) or delta_t < 0:
        raise TraceValidationError("delta_t must be finite and nonnegative")

    source_class = document["source_class"]
    if document["auth_mode"] != source_class:
        raise TraceValidationError("source_class and auth_mode disagree")
    fabric = document["fabric_context"]
    peer = document.get("case_peer_node_id")
    group = document.get("group_id")
    token = document["source_token"]
    if source_class == "CASE":
        fabric_id = _hex_field(fabric, _HEX16, "fabric_context")
        peer_id = _hex_field(peer, _HEX16, "case_peer_node_id")
        expected = f"case:{fabric_id}:{peer_id}"
        if group is not None or document.get("local_input") is not None:
            raise TraceValidationError("CASE trace contains GROUP/LOCAL identity")
    elif source_class == "GROUP":
        fabric_id = _hex_field(fabric, _HEX16, "fabric_context")
        group_id = _hex_field(group, _HEX4, "group_id")
        expected = f"group:{fabric_id}:{group_id}"
        if peer is not None or document.get("local_input") is not None:
            raise TraceValidationError("GROUP trace contains CASE/LOCAL identity")
    else:
        expected = "local:button0"
        if fabric is not None or peer is not None or group is not None:
            raise TraceValidationError("LOCAL trace contains network identity")
        if document.get("local_input") != "button_press":
            raise TraceValidationError("LOCAL trace lacks button input")
    if token != expected:
        raise TraceValidationError("source_token disagrees with identity fields")
    return ValidatedEspTrace(raw=raw, fields=document)


@dataclass(frozen=True)
class SequenceObservation:
    status: str
    missing_count: int = 0


@dataclass
class _BootState:
    highest: int
    seen: dict[int, bytes] = field(default_factory=dict)
    missing_ranges: list[tuple[int, int]] = field(default_factory=list)

    def missing_count(self) -> int:
        return sum(high - low + 1 for low, high in self.missing_ranges)

    def fill_gap(self, seq: int) -> bool:
        for index, (low, high) in enumerate(self.missing_ranges):
            if low <= seq <= high:
                replacement = []
                if low < seq:
                    replacement.append((low, seq - 1))
                if seq < high:
                    replacement.append((seq + 1, high))
                self.missing_ranges[index:index + 1] = replacement
                return True
        return False


class TraceSequenceTracker:
    """In-memory sequence quality hints, scoped by device and boot.

    The first observed sequence does not prove preceding messages were lost.
    This prototype is not a durable recorder and keeps seen numbers in memory.
    """

    def __init__(self) -> None:
        self._current_boot: dict[str, str] = {}
        self._boots: dict[tuple[str, str], _BootState] = {}

    def observe(self, trace: ValidatedEspTrace) -> SequenceObservation:
        device, boot, seq = trace.device_id, trace.boot_id, trace.seq
        fingerprint = hashlib.sha256(
            json.dumps(trace.fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).digest()
        key = (device, boot)
        previous_boot = self._current_boot.get(device)
        state = self._boots.get(key)
        if state is None:
            self._boots[key] = _BootState(highest=seq, seen={seq: fingerprint})
            self._current_boot[device] = boot
            return SequenceObservation("first" if previous_boot is None else "boot_change")
        if seq in state.seen:
            status = "duplicate" if state.seen[seq] == fingerprint else "conflict"
            return SequenceObservation(status, state.missing_count())
        state.seen[seq] = fingerprint
        if seq > state.highest:
            gap = seq - state.highest - 1
            if gap:
                state.missing_ranges.append((state.highest + 1, seq - 1))
            state.highest = seq
            status = "gap" if gap else "in_order"
        elif state.fill_gap(seq):
            status = "late_fill"
        else:
            status = "out_of_order"
        if previous_boot != boot:
            status = "older_boot"
        return SequenceObservation(status, state.missing_count())

    def unresolved_gap_count(self, device_id: str, boot_id: str) -> int:
        state = self._boots.get((device_id, boot_id))
        return state.missing_count() if state is not None else 0
