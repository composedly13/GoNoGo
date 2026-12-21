"""The three ESP32-S3 boards on the dashboard (contract 5.4 status, contract 8 view).

Roles: ESP #1 light (Trace), ESP #2 pressure (automation B), ESP #3 lux
(automation A). A role's device comes from ``[esp]`` in ``hub.toml`` or, while
that is empty, from the topic the device publishes on. Every role keeps a row
even before anything is heard, so a silent board is visible.

Status is retained and refreshed every 10 s; the Last Will is ``{"online": false}``,
so fields missing from a message keep their last known value within one boot.
Only typed, known fields are kept. ``online`` is reachability only: it never
stands in for a new CASE Source observation.

A board being online says nothing about what is wired to it, so the board also
tracks the end devices from what they send: unusable sensor messages (bad
format, out of range, ``value: null`` = the device's own read failure), sensor
``seq`` gaps, a pressure value pinned at full scale, reboots, and whether the
lux sensor sees the light change after the light's state changes. It also
remembers when each end device was last seen working (switch pressed, pressure
rise, light-to-lux check), so an operator can check all three before a run.
"""

from __future__ import annotations

import math
import re
from collections import deque
from typing import Any

STALE_S = 30.0  # three missed 10 s status refreshes while still marked online
MAX_DEVICES = 16  # topic names are device-chosen; bound what the screen tracks

ROLES = ("light", "pressure", "lux")
TOPIC_ROLE = {"trace": "light", "pressure": "pressure", "lux": "lux"}

INT_FIELDS = ("rssi", "fabrics", "last_seq", "trace_dropped", "pase_commands", "free_heap",
              "source_unresolved",  # E15: commands seen whose Fabric the hook could not find
              "sensor_errors", "button_presses")  # requested on PR #11 (end-device health)
BOOL_FIELDS = ("sensor_ok", "output_on")
STR_FIELDS = ("boot_id", "fw_version")
_FABRIC_ID = re.compile(r"[0-9A-Fa-f]{16}\Z")

PROBLEMS = ("bad_format", "sensor_null", "out_of_range")
SATURATION = 4095.0       # 12-bit ADC full scale (PR #11 S3)
SATURATED_WARN_S = 30.0   # a firm press can saturate briefly; this long suggests a short
PRESS_DELTA = 300.0       # rise over the last 30 s minimum that counts as "pressure seen"
LIGHT_CHECK_S = 2.0       # window after a light change in which lux must follow
LIGHT_MIN_DELTA_LUX = 5.0
LIGHT_MIN_DELTA_FRACTION = 0.05


def clean_status(status: dict) -> dict[str, Any]:
    """Keep ``online`` plus the contract fields whose type is right; drop the rest."""

    out: dict[str, Any] = {"online": bool(status["online"])}
    for key in INT_FIELDS:
        if type(status.get(key)) is int:
            out[key] = status[key]
    for key in BOOL_FIELDS:
        if type(status.get(key)) is bool:
            out[key] = status[key]
    uptime = status.get("uptime_s")
    if type(uptime) in (int, float) and math.isfinite(uptime) and uptime >= 0:
        out["uptime_s"] = uptime
    for key in STR_FIELDS:
        if isinstance(status.get(key), str):
            out[key] = status[key][:32]
    # Compressed Fabric IDs the board has (requested on issue #15): compared with the
    # Controllers' fabric_context so a Source binding can be checked against the device.
    ids = status.get("fabric_ids")
    if isinstance(ids, list) and len(ids) <= 16 and all(
            isinstance(i, str) and _FABRIC_ID.fullmatch(i) for i in ids):
        out["fabric_ids"] = sorted(i.upper() for i in ids)
    return out


class _Sensor:
    """What one board's sensor topic has shown since the hub started."""

    def __init__(self) -> None:
        self.messages = 0
        self.problems = dict.fromkeys(PROBLEMS, 0)
        self.last_problem: str | None = None
        self.last_problem_at: float | None = None
        self.last_good_at: float | None = None
        self.value: float | None = None
        self.last_seq: int | None = None
        self.boot_id: str | None = None
        self.seq_missing = 0
        self.saturated_since: float | None = None
        self.recent: deque[tuple[float, float]] = deque()  # good values, last 30 s
        self.fault = False
        self.saturation_noted = False


class EspStatusBoard:
    """Latest status and last message per device; one screen row per role."""

    def __init__(self, expected: dict[str, str] | None = None, *,
                 sensor_stale_s: float = 10.0, matter_roles: tuple[str, ...] = (),
                 fabric_contexts: tuple[str, ...] = ()) -> None:
        self._expected = {role: dev for role, dev in (expected or {}).items()
                          if role in ROLES and dev}
        self._matter_roles = frozenset(matter_roles)  # reported over Matter, not MQTT
        self._fabric_contexts = frozenset(f.upper() for f in fabric_contexts if f)
        self._sensor_stale_s = sensor_stale_s
        self._devices: dict[str, dict[str, Any]] = {}
        self._seen: dict[str, dict[str, float]] = {}  # device -> kind -> last message time
        self._sensors: dict[tuple[str, str], _Sensor] = {}
        self._reboots: dict[str, list[float]] = {}
        # Light-to-lux cross-check and "last seen working" evidence.
        self._light_on: bool | None = None
        self._light_changed_at: float | None = None
        self._check: dict[str, Any] | None = None
        self._last_check: dict[str, Any] | None = None
        self._evidence: dict[str, float] = {}
        # Switch presses (status.button_presses) vs LOCAL Traces judged since a baseline.
        self._local_traces = 0
        self._button_base: tuple[int, int] | None = None
        self._button_gap = 0          # confirmed: missing in two status checks in a row
        self._button_last_gap = 0     # seen in the latest status only
        self._button_seen = False     # the first status after start may be a stale retained one

    def _room_for(self, device: str) -> bool:
        known = device in self._devices or device in self._seen
        return known or len(set(self._devices) | set(self._seen)) < MAX_DEVICES

    # -- inputs ----------------------------------------------------------------
    def update(self, device: str, status: dict, now: float) -> list[tuple[str, str]]:
        """Merge one status message; return ``(state, detail)`` notes.

        Notes: ``online``/``offline`` on every change (export reads these as
        input outages), ``trace_dropped`` when the device's drop counter rises
        within one boot (contract 5.3.5), ``rebooted`` when ``boot_id`` changes,
        and ``sensor_fault`` when the board itself reports ``sensor_ok: false``.
        """

        if not self._room_for(device):
            return []
        fresh = clean_status(status)
        prev = self._devices.get(device, {})
        new_boot = "boot_id" in fresh and fresh["boot_id"] != prev.get("boot_id")
        base = {} if new_boot else dict(prev)  # a reboot restarts seq and counters
        notes: list[tuple[str, str]] = []
        if prev.get("online") != fresh["online"]:
            notes.append(("online" if fresh["online"] else "offline", ""))
        if new_boot and prev.get("boot_id"):
            self._reboots.setdefault(device, []).append(now)
            notes.append(("rebooted", f"{prev['boot_id']}->{fresh['boot_id']}"))
            if device == self._device_for("light", set()):
                # The light restarts OFF (StartUpOnOff = Off, E10); the last Trace no longer
                # says what it shows, so forget it until the next Trace (issue #15).
                self._light_on, self._light_changed_at, self._check = None, None, None
            for (dev, _kind), sensor in self._sensors.items():
                if dev == device:
                    sensor.last_seq = None  # seq restarts with the boot; not a gap
        dropped_before = base.get("trace_dropped", 0)
        merged = {**base, **fresh, "at_s": now}
        if merged.get("trace_dropped", 0) > dropped_before:
            notes.append(("trace_dropped", str(merged["trace_dropped"])))
        if fresh.get("sensor_ok") is False and base.get("sensor_ok") is not False:
            notes.append(("sensor_fault", "device reports sensor_ok=false"))
        if "button_presses" in fresh:
            notes += self._check_button(fresh["button_presses"], new_boot)
        self._devices[device] = merged
        return notes

    def observe(self, device: str, kind: str, now: float, value: float | None = None, *,
                seq: int | None = None, problem: str | None = None,
                boot_id: str | None = None) -> list[tuple[str, str]]:
        """One trace / pressure / lux message from ``device`` (topic level 3).

        For sensors, ``value`` is the usable reading or ``problem`` says why there
        is none. Returns ``(state, detail)`` notes when a sensor fault starts or
        clears, or a pressure value stays at full scale.
        """

        if kind not in TOPIC_ROLE or not self._room_for(device):
            return []
        self._seen.setdefault(device, {})[kind] = now
        if kind == "trace":
            return []
        sensor = self._sensors.setdefault((device, kind), _Sensor())
        sensor.messages += 1
        if boot_id is not None and boot_id != sensor.boot_id:
            sensor.boot_id, sensor.last_seq = boot_id, None  # new boot: seq starts again
        if seq is not None:
            if sensor.last_seq is not None and seq > sensor.last_seq + 1:
                sensor.seq_missing += seq - sensor.last_seq - 1
            sensor.last_seq = seq  # a lower seq is a reboot: start again from it
        notes: list[tuple[str, str]] = []
        if problem is not None or value is None:
            problem = problem if problem in PROBLEMS else "bad_format"
            sensor.problems[problem] += 1
            sensor.last_problem, sensor.last_problem_at = problem, now
            if not sensor.fault:
                sensor.fault = True
                notes.append(("sensor_fault", f"{kind}: {problem}"))
            return notes
        if sensor.fault:
            sensor.fault = False
            notes.append(("sensor_ok", kind))
        sensor.value, sensor.last_good_at = value, now
        sensor.recent.append((now, value))
        while sensor.recent and now - sensor.recent[0][0] > 30.0:
            sensor.recent.popleft()
        if kind == "pressure":
            if value >= SATURATION:
                sensor.saturated_since = sensor.saturated_since or now
                if now - sensor.saturated_since >= SATURATED_WARN_S and not sensor.saturation_noted:
                    sensor.saturation_noted = True
                    notes.append(("sensor_saturated", f"pressure at {SATURATION:.0f} for "
                                                      f"{now - sensor.saturated_since:.0f} s"))
            else:
                sensor.saturated_since, sensor.saturation_noted = None, False
            if value - min(v for _, v in sensor.recent) >= PRESS_DELTA:
                self._evidence["pressure"] = now
        if kind == "lux" and self._check is not None:
            self._check["samples"].append(value)
        return notes

    def _check_button(self, presses: int, new_boot: bool) -> list[tuple[str, str]]:
        """A press the board counted but whose LOCAL Trace never reached the hub.

        Status comes every 10 s while Traces come at once, so Traces may run ahead
        of the counter; only presses beyond the Traces count as missing.
        """

        if new_boot:
            self._button_seen = False
        if not self._button_seen:
            # The broker hands over the retained status first; presses after it but before
            # the hub started have no Trace here. Start counting from the next status.
            self._button_seen = True
            self._button_base, self._button_gap, self._button_last_gap = None, 0, 0
            return []
        if self._button_base is None or presses < self._button_base[0]:
            self._button_base, self._button_gap, self._button_last_gap = (presses, self._local_traces), 0, 0
            return []
        gap = max(0, (presses - self._button_base[0]) - (self._local_traces - self._button_base[1]))
        # A status can overtake a Trace still in flight (or queued during an MQTT outage);
        # only presses still missing at the next status count (issue #15).
        confirmed = min(gap, self._button_last_gap)
        self._button_last_gap = gap
        grew = confirmed > self._button_gap
        self._button_gap = confirmed
        return [("button_without_trace", str(confirmed))] if grew else []

    def on_trace(self, source_class: str | None, post_state: bool | None, now: float, *,
                 replay: bool = False) -> None:
        """A judged Trace from the light: LOCAL = switch works; a state change starts a lux check."""

        if source_class == "LOCAL":
            self._local_traces += 1
            if not replay:
                self._evidence["button"] = now
        if type(post_state) is not bool:
            return
        if replay:
            self._light_on = post_state
            self._check = None
            return
        if self._light_on is not None and post_state != self._light_on:
            before = self._lux_before(now - 0.5)  # the bulb changed shortly before the Trace
            self._check = {"to_on": post_state, "at": now, "before": before, "samples": []}
            self._light_changed_at = now
        self._light_on = post_state

    def poll(self, now: float) -> list[tuple[str, str, str]]:
        """Time-based results: ``(device, state, detail)``. Call once per hub tick."""

        if self._check is None or now - self._check["at"] < LIGHT_CHECK_S:
            return []
        check, self._check = self._check, None
        before, samples = check["before"], check["samples"]
        word = "ON" if check["to_on"] else "OFF"
        if before is None or not samples:
            result = {"to": word, "ok": None, "delta": None, "at": now}
            detail = f"{word}: no lux readings around the change"
        else:
            delta = (max(samples) - before) if check["to_on"] else (before - min(samples))
            need = max(LIGHT_MIN_DELTA_LUX, LIGHT_MIN_DELTA_FRACTION * before)
            result = {"to": word, "ok": delta >= need, "delta": round(delta, 1), "at": now}
            detail = f"{word}: lux {'+' if check['to_on'] else '-'}{delta:.0f} (need {need:.0f})"
            if result["ok"]:
                self._evidence["light_lux"] = now
        self._last_check = result
        device = self._device_for("light", set()) or "light"
        return [(device, "light_check" if result["ok"] else "light_check_failed", detail)]

    def _lux_before(self, at: float) -> float | None:
        device = self._device_for("lux", set())
        sensor = self._sensors.get((device, "lux")) if device else None
        if sensor is None:
            return None
        earlier = [v for t, v in sensor.recent if t <= at]
        if earlier:
            return earlier[-1]
        return sensor.value if sensor.last_good_at is not None and at - sensor.last_good_at < 2.0 else None

    # -- view ------------------------------------------------------------------
    def _device_for(self, role: str, taken: set[str]) -> str | None:
        if role in self._expected:
            return self._expected[role]
        kind = next(k for k, r in TOPIC_ROLE.items() if r == role)
        heard = [(seen[kind], dev) for dev, seen in self._seen.items()
                 if kind in seen and dev not in taken]
        return max(heard)[1] if heard else None

    def _row(self, role: str | None, device: str | None, now: float) -> dict[str, Any]:
        row: dict[str, Any] = {"role": role, "device_id": device,
                               "configured": device is not None and self._expected.get(role) == device}
        status = self._devices.get(device) if device else None
        seen = self._seen.get(device, {}) if device else {}
        if status:
            row.update({k: v for k, v in status.items() if k != "at_s"})
            row["status_age_s"] = round(now - status["at_s"], 1)
        reboots = [t for t in self._reboots.get(device, []) if now - t <= 600] if device else []
        if reboots:
            row["reboots_10min"] = len(reboots)
            row["last_reboot_age_s"] = round(now - reboots[-1], 1)
        if role is None:  # heard, but no demo role: listed so it is not silently ignored
            health = self._health(role, status, None, None, now) if status else "unassigned"
            row.update(topics=sorted(seen), health="unassigned" if health == "ok" else health)
            return row
        kind = next((k for k, r in TOPIC_ROLE.items() if r == role), None)
        if kind in seen:
            row["message_age_s"] = round(now - seen[kind], 1)
        sensor = self._sensors.get((device, kind)) if device and role != "light" else None
        if sensor is not None:
            row["value"] = sensor.value
            problems = {k: v for k, v in sensor.problems.items() if v}
            if problems:
                row["problems"] = problems
                row["last_problem"] = sensor.last_problem
            if sensor.seq_missing:
                total = sensor.messages + sensor.seq_missing
                row["seq_missing"] = sensor.seq_missing
                row["seq_loss_pct"] = round(100 * sensor.seq_missing / total, 1)
            if sensor.saturated_since is not None:
                row["saturated_s"] = round(now - sensor.saturated_since, 1)
        other = sorted(k for k in seen if TOPIC_ROLE[k] != role)
        if other:
            row["unexpected_topics"] = other  # e.g. the "lux" board publishing pressure
        if role == "light":
            if self._button_gap:
                row["button_without_trace"] = self._button_gap
            if self._last_check is not None:
                row["light_check"] = {**self._last_check, "age_s": round(now - self._last_check["at"], 1)}
            if status and "fabric_ids" in status and self._fabric_contexts:
                missing = sorted(self._fabric_contexts - set(status["fabric_ids"]))
                if missing:
                    row["fabric_missing"] = missing  # configured Controller the light does not know
            output = status.get("output_on") if status else None
            if (type(output) is bool and self._light_on is not None and output != self._light_on
                    and self._light_changed_at is not None
                    and status["at_s"] - self._light_changed_at > 2.0):
                row["output_mismatch"] = True  # GPIO says one thing, Matter OnOff another
        row["health"] = self._health(role, status, sensor, seen.get(kind) if kind else None, now)
        return row

    def _health(self, role, status, sensor, message_at, now) -> str:
        if status is None and message_at is None:
            # Silence on MQTT is expected for a Matter-only board; the hub cannot see it here.
            return "matter_only" if role in self._matter_roles else "never_seen"
        if status is not None and not status["online"]:
            return "offline"
        if status is not None and now - status["at_s"] > STALE_S:
            return "status_stale"
        if role in ("pressure", "lux"):
            if status is not None and status.get("sensor_ok") is False:
                return "sensor_fault"
            if sensor is not None and sensor.fault:
                return "sensor_fault"  # the latest message was unusable
            good = sensor.last_good_at if sensor is not None else None
            if good is None or now - good > self._sensor_stale_s:
                return "value_stale"  # automations treat the sensor as stale too
        if status is None and role == "light":
            return "no_status"  # Traces are event-driven; only status shows the light is alive
        return "ok"

    def evidence(self, now: float) -> dict[str, float | None]:
        """Seconds since each end device was last seen working (None = not yet)."""

        return {key: (round(now - self._evidence[key], 1) if key in self._evidence else None)
                for key in ("button", "pressure", "light_lux")}

    def view(self, now: float) -> list[dict[str, Any]]:
        """One row per role (light, pressure, lux), then devices with no role."""

        rows, taken = [], set(self._expected.values())
        for role in ROLES:
            device = self._device_for(role, taken)
            if device:
                taken.add(device)
            rows.append(self._row(role, device, now))
        for device in sorted((set(self._devices) | set(self._seen)) - taken):
            rows.append(self._row(None, device, now))
        return rows
