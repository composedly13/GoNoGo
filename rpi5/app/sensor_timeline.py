"""Sensor condition changes as timeline events (``sensor_state``), not raw readings.

Boards publish 5 values a second; the journal and the screen only need the
moments an automation's condition flips: lux dark/bright (automation A) and
pressure lying/up (automation B), or a sensor going stale. Each event carries the
reading at the flip and the threshold it crossed; leaving "lying" also carries the
peak pressure of that episode, which calibration needs (PR #11 S11).

These are context rows, not Matter Interactions: they never reach the Gate.
"""

from __future__ import annotations

from typing import Any

WORDS = {"lux": ("bright", "dark"), "pressure": ("up", "lying")}
AUTOMATION = {"lux": "A", "pressure": "B"}


class SensorTimeline:
    def __init__(self, thresholds: dict[str, float]) -> None:
        # keys: dark, bright (lux) and lying, up (pressure)
        self._thresholds = dict(thresholds)
        self._state: dict[str, str] = {}
        self._last: dict[str, float] = {}
        self._peak: float | None = None

    def reading(self, sensor: str, value: float) -> None:
        """A usable value (call for every message that passed the range check)."""

        self._last[sensor] = value
        if sensor == "pressure" and self._state.get("pressure") == "lying":
            self._peak = value if self._peak is None else max(self._peak, value)

    def check(self, conditions: dict[str, bool | None]) -> list[dict[str, Any]]:
        """``conditions``: sensor -> automation condition (True = dark / lying, None = stale)."""

        events = []
        for sensor, condition in conditions.items():
            state = "stale" if condition is None else WORDS[sensor][bool(condition)]
            previous = self._state.get(sensor)
            if state == previous or (previous is None and state == "stale"):
                continue
            data: dict[str, Any] = {"sensor": sensor, "automation": AUTOMATION[sensor],
                                    "state": state, "value": self._last.get(sensor)}
            if state in self._thresholds:
                data["threshold"] = self._thresholds[state]
            if sensor == "pressure":
                if previous == "lying" and self._peak is not None:
                    data["peak"] = self._peak
                self._peak = self._last.get(sensor) if state == "lying" else None
            self._state[sensor] = state
            events.append(data)
        return events
