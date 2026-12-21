"""Mock mini bedroom: ESP#1 light, LOCAL button, lux and pillow pressure.

Everything here is a *mock*. The light emits proposed ``trace/1`` JSON with
mock Fabric/Peer IDs for Controllers alpha/beta, so the Pi pipeline can be
exercised end to end on a laptop. It is not Source Attribution evidence and
its numbers are not measurements.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from matter.automations import CommandIntent, OccupancyLightAutomation, SleepOffAutomation
from matter.sensors import DarknessDetector, SleepDetector

from .clock import VirtualClock

MOCK_FABRICS = {
    "alpha": ("3A9F0C21B7D45E10", "000000000000A001", 1),
    "beta": ("7C11D0E4A2B39F05", "000000000000B001", 2),
}
MOCK_EPOCH = datetime(2026, 10, 15, 5, 0, 0, tzinfo=timezone.utc)
_EPOCH = MOCK_EPOCH


class MockLight:
    """ESP32-S3 #1 stand-in: applies a Command and reports one Trace."""

    def __init__(self, clock: VirtualClock, *, on: bool = True,
                 device_id: str = "esp32s3-a1b2c3", boot_id: str = "5e1f0a3c") -> None:
        self._clock = clock
        self.on = on
        self.device_id = device_id
        self.boot_id = boot_id
        self.seq = 0
        self._last_mono_ms: int | None = None
        self._boot_s = clock()

    def _mono_ms(self) -> int:
        return int(round((self._clock() - self._boot_s) * 1000)) + 5_000

    def status(self) -> dict:
        """Contract 5.4 status document. A mock has no radio, so no ``rssi``."""

        return {"online": True, "device_id": self.device_id, "boot_id": self.boot_id,
                "uptime_s": round(self._clock() - self._boot_s, 1), "fabrics": 2,
                "last_seq": self.seq, "trace_dropped": 0, "fw_version": "mock"}

    def apply(self, source: str, command: str) -> bytes:
        pre = self.on
        self.on = (not pre) if command == "TOGGLE" else command == "ON"
        mono = self._mono_ms()
        delta = 0.0 if self._last_mono_ms is None else (mono - self._last_mono_ms) / 1000
        self._last_mono_ms = mono
        self.seq += 1
        stamp = _EPOCH + timedelta(seconds=self._clock())
        trace = {
            "schema_version": "trace/1",
            "device_id": self.device_id,
            "boot_id": self.boot_id,
            "seq": self.seq,
            "mono_ms": mono,
            "time_synced": True,
            "timestamp": stamp.strftime("%Y-%m-%dT%H:%M:%S.") + f"{stamp.microsecond // 1000:03d}Z",
            "command_kind": command,
            "matter_command": command.title() if command != "TOGGLE" else "Toggle",
            "resolved_target": "ep1/OnOff",
            "pre_state": pre,
            "post_state": self.on,
            "result": "SUCCESS",
            "delta_t": round(delta, 3),
        }
        if source == "LOCAL":
            trace.update(source_class="LOCAL", source_token="local:button0", fabric_context=None,
                         fabric_index=None, case_peer_node_id=None, group_id=None,
                         auth_mode="LOCAL", local_input="button_press")
        else:
            fabric, peer, index = MOCK_FABRICS[source]
            trace.update(source_class="CASE", source_token=f"case:{fabric}:{peer}",
                         fabric_context=fabric, fabric_index=index, case_peer_node_id=peer,
                         group_id=None, auth_mode="CASE", local_input=None)
        return json.dumps(trace, separators=(",", ":")).encode("utf-8")


@dataclass
class RoomLogLine:
    at_s: float
    text: str


class DemoRoom:
    """Drives sensors, both automations, the mock light, and the hub."""

    DARK_LUX = 5.0
    LYING = 0.9
    UP = 0.0

    def __init__(self, hub, clock: VirtualClock, *, step_s: float = 0.1,
                 a_delay_s: float = 1.5, b_delay_s: float = 1.5) -> None:
        self.hub = hub
        self.clock = clock
        self.step_s = step_s
        self.light = MockLight(clock, on=True)
        self.a = OccupancyLightAutomation(DarknessDetector(), delay_s=a_delay_s)
        self.b = SleepOffAutomation(SleepDetector(settle_s=0.5), delay_s=b_delay_s)
        self.lux = self.DARK_LUX
        self.pressure = self.UP
        self.log: list[RoomLogLine] = []
        self.before_tick: list = []  # e.g. VirtualTimeSpawn.run_due
        self._sync_views()

    def _say(self, text: str) -> None:
        self.log.append(RoomLogLine(round(self.clock(), 3), text))

    def _sync_views(self) -> None:
        # Each automation has its own subscription view of the light.
        self.a.observe_light(self.light.on)
        self.b.observe_light(self.light.on)

    def _send(self, source: str, command: str) -> None:
        payload = self.light.apply(source, command)
        self._sync_views()
        self.hub.on_trace(payload)

    def _deliver(self, intent: CommandIntent) -> None:
        self._say(f"자동화 {intent.routine_key} → {intent.command} ({intent.controller_alias})")
        self._send(intent.controller_alias, intent.command)

    # -- presenter/operator actions --------------------------------------
    def press_local(self, command: str = "OFF") -> None:
        self._say(f"버튼(LOCAL) {command}")
        self._send("LOCAL", command)

    def lie_down(self) -> None:
        self._say("인형 눕힘(압력 ↑)")
        self.pressure = self.LYING

    def stand_up(self) -> None:
        self._say("인형 일으킴(압력 ↓)")
        self.pressure = self.UP

    def scene(self, code: str) -> None:
        self._say(f"장면 구분 → 장면 {code}")
        self.hub.scene_reset(code)

    def release_a(self) -> None:
        self._say("운영자: A 정지 해제")
        self.hub.release_a()

    # -- time ---------------------------------------------------------------
    def run_for(self, seconds: float) -> None:
        steps = int(round(seconds / self.step_s))
        for _ in range(steps):
            self.clock.advance(self.step_s)
            now = self.clock()
            self.a.on_lux(self.lux, now)
            self.b.on_pressure(self.pressure, now)
            for automation in (self.a, self.b):
                self._sync_views()
                intent = automation.step(now)
                if intent is not None:
                    self._deliver(intent)
            for hook in self.before_tick:
                hook()
            self.hub.tick()
