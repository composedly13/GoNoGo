"""Synthetic InteractionRecord builder for offline tests (not measured data)."""

from __future__ import annotations

from uuid import uuid4

from trace.interaction import InteractionRecord

FABRIC_A = "3A9F0C21B7D45E10"
FABRIC_B = "7C11D0E4A2B39F05"
PEER_A = "000000000000A001"
PEER_B = "000000000000B001"
TOKEN_A = f"case:{FABRIC_A}:{PEER_A}"
TOKEN_B = f"case:{FABRIC_B}:{PEER_B}"


class Timeline:
    """Builds one device/boot/target scope; ``at`` is seconds since start."""

    def __init__(self, device: str = "esp32s3-a1b2c3", boot: str = "5e1f0a3c") -> None:
        self.device = device
        self.boot = boot
        self.seq = 0
        self.light = True
        self.last_ms: int | None = None
        self.records: list[InteractionRecord] = []

    def _add(self, at: float, source_class: str, token: str, command: str,
             fabric=None, peer=None, result: str = "SUCCESS") -> InteractionRecord:
        self.seq += 1
        mono = int(round(at * 1000)) + 10_000
        pre = self.light
        post = pre if result != "SUCCESS" else (
            (not pre) if command == "TOGGLE" else command == "ON"
        )
        self.light = post
        delta = 0.0 if self.last_ms is None else (mono - self.last_ms) / 1000
        self.last_ms = mono
        record = InteractionRecord(
            interaction_id=uuid4(), receipt_id=uuid4(), device_id=self.device,
            boot_id=self.boot, seq=self.seq, mono_ms=mono, source_class=source_class,
            source_token=token, fabric_context=fabric, case_peer_node_id=peer,
            command_kind=command, resolved_target="ep1/OnOff", pre_state=pre,
            post_state=post, delta_t_s=delta, result=result,
        )
        self.records.append(record)
        return record

    def local(self, at: float, command: str = "OFF") -> InteractionRecord:
        return self._add(at, "LOCAL", "local:button0", command)

    def a(self, at: float, command: str = "ON", **kw) -> InteractionRecord:
        return self._add(at, "CASE", TOKEN_A, command, FABRIC_A, PEER_A, **kw)

    def b(self, at: float, command: str = "OFF", **kw) -> InteractionRecord:
        return self._add(at, "CASE", TOKEN_B, command, FABRIC_B, PEER_B, **kw)

    def group(self, at: float, command: str = "OFF") -> InteractionRecord:
        return self._add(at, "GROUP", f"group:{FABRIC_A}:0001", command, FABRIC_A)
