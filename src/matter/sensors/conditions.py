"""Hysteresis, debounce, and staleness for the two demo sensor conditions.

Thresholds are unmeasured defaults for the offline skeleton. Field values
belong in local configuration after the real BH1750/FSR406 are measured.
A stale or never-seen sensor yields ``None`` so an automation stays idle
instead of assuming its condition is still true.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


def _finite(value: float, name: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


@dataclass(frozen=True)
class FixedOccupancy:
    """Demo occupancy is fixed and disclosed on screen; it is not a sensor."""

    value: bool = True

    def current(self, _now_s: float) -> bool:
        return self.value


class DarknessDetector:
    """Automation A input: ambient light (lux) with a hysteresis band.

    Dark at or below ``dark_at_or_below_lux``; bright again only at or above
    ``bright_at_or_above_lux``. Readings in between keep the previous state.
    """

    def __init__(
        self,
        *,
        dark_at_or_below_lux: float = 30.0,
        bright_at_or_above_lux: float = 60.0,
        stale_after_s: float = 10.0,
    ) -> None:
        dark = _finite(dark_at_or_below_lux, "dark_at_or_below_lux")
        bright = _finite(bright_at_or_above_lux, "bright_at_or_above_lux")
        if dark < 0 or bright <= dark:
            raise ValueError("bright threshold must be above the dark threshold")
        self._dark = dark
        self._bright = bright
        self._stale_after_s = _finite(stale_after_s, "stale_after_s")
        self._state: bool | None = None
        self._last_reading_s: float | None = None

    def update(self, lux: float, now_s: float) -> bool | None:
        lux = _finite(lux, "lux")
        if lux < 0:
            raise ValueError("lux must be nonnegative")
        if lux <= self._dark:
            self._state = True
        elif lux >= self._bright:
            self._state = False
        self._last_reading_s = _finite(now_s, "now_s")
        return self.current(now_s)

    def current(self, now_s: float) -> bool | None:
        if self._last_reading_s is None:
            return None
        if now_s - self._last_reading_s > self._stale_after_s:
            return None
        return self._state


class SleepDetector:
    """Automation B input: pillow pressure with hysteresis and settle time.

    ``lying`` flips only after readings stay past a threshold for
    ``settle_s``. B is a held condition: it stays true while the doll lies
    down, so B keeps turning the light OFF whenever it is ON.
    """

    def __init__(
        self,
        *,
        lying_at_or_above: float = 0.6,
        up_at_or_below: float = 0.3,
        settle_s: float = 0.5,
        stale_after_s: float = 10.0,
    ) -> None:
        high = _finite(lying_at_or_above, "lying_at_or_above")
        low = _finite(up_at_or_below, "up_at_or_below")
        if low < 0 or high <= low:
            raise ValueError("lying threshold must be above the release threshold")
        self._high = high
        self._low = low
        self._settle_s = _finite(settle_s, "settle_s")
        self._stale_after_s = _finite(stale_after_s, "stale_after_s")
        self._state: bool | None = None
        self._candidate: bool | None = None
        self._candidate_since_s: float | None = None
        self._last_reading_s: float | None = None

    def update(self, pressure: float, now_s: float) -> bool | None:
        pressure = _finite(pressure, "pressure")
        now_s = _finite(now_s, "now_s")
        if pressure >= self._high:
            observed: bool | None = True
        elif pressure <= self._low:
            observed = False
        else:
            observed = None
        if observed is None or observed == self._state:
            self._candidate = None
            self._candidate_since_s = None
        elif observed != self._candidate:
            self._candidate = observed
            self._candidate_since_s = now_s
        if (
            self._candidate is not None
            and self._candidate_since_s is not None
            and now_s - self._candidate_since_s >= self._settle_s
        ):
            self._state = self._candidate
            self._candidate = None
            self._candidate_since_s = None
        self._last_reading_s = now_s
        return self.current(now_s)

    def current(self, now_s: float) -> bool | None:
        if self._last_reading_s is None:
            return None
        if now_s - self._last_reading_s > self._stale_after_s:
            return None
        return self._state
