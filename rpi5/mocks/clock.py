"""Deterministic virtual clock shared by mocks and the code under test."""

from __future__ import annotations


class VirtualClock:
    def __init__(self, start_s: float = 0.0) -> None:
        self._now = float(start_s)

    def __call__(self) -> float:
        return self._now

    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> float:
        if seconds < 0:
            raise ValueError("virtual time never goes backwards")
        self._now += seconds
        return self._now

    def set(self, value_s: float) -> None:
        if value_s < self._now:
            raise ValueError("virtual time never goes backwards")
        self._now = float(value_s)
