"""The two independent demo automations.

A: occupancy AND ambient dark AND light OFF -> re-check after 1.5 s -> ON.
   Linked to the hub, so a Safety-Gate-approved No-Go may pause its *next*
   Command generation.
B: sleep (pillow pressure) AND light ON -> re-check after 1.5 s -> OFF.
   External/unlinked: there is deliberately no pause method.

Neither class imports or references the other. Their sensor values stay
inside the automation and never reach the Gate or the Tiny AI.
"""

from __future__ import annotations

from collections.abc import Callable
from uuid import UUID, uuid4

from matter.sensors import DarknessDetector, FixedOccupancy, SleepDetector

from .routine import CommandIntent, PauseRecord, Routine, RoutineSpec, RoutineStatus


def automation_a_spec(delay_s: float = 1.5) -> RoutineSpec:
    return RoutineSpec("A", target_on=True, linked=True, pausable=True, delay_s=delay_s)


def automation_b_spec(delay_s: float = 1.5) -> RoutineSpec:
    return RoutineSpec("B", target_on=False, linked=False, pausable=False, delay_s=delay_s)


class OccupancyLightAutomation:
    """Automation A; drives only its own Controller (default ``alpha``)."""

    def __init__(
        self,
        darkness: DarknessDetector,
        *,
        occupancy: FixedOccupancy | None = None,
        controller_alias: str = "alpha",
        delay_s: float = 1.5,
        id_factory: Callable[[], UUID] = uuid4,
    ) -> None:
        self._darkness = darkness
        self._occupancy = occupancy or FixedOccupancy(True)
        self.routine = Routine(automation_a_spec(delay_s), controller_alias, id_factory=id_factory)

    def on_lux(self, lux: float, now_s: float) -> None:
        self._darkness.update(lux, now_s)

    def observe_light(self, on: bool | None) -> None:
        self.routine.observe_light(on)

    def condition(self, now_s: float) -> bool | None:
        dark = self._darkness.current(now_s)
        if dark is None:
            return None
        return self._occupancy.current(now_s) and dark

    def step(self, now_s: float) -> CommandIntent | None:
        return self.routine.step(now_s, self.condition(now_s))

    def pause(self, now_s: float, duration_s: float, decision_id: UUID | None) -> PauseRecord:
        return self.routine.pause(now_s, duration_s, decision_id)

    def release(self, now_s: float, note: str = "operator") -> bool:
        return self.routine.release(now_s, note)

    def status(self) -> RoutineStatus:
        return self.routine.status()


class SleepOffAutomation:
    """Automation B; drives only its own Controller (default ``beta``)."""

    def __init__(
        self,
        sleep: SleepDetector,
        *,
        controller_alias: str = "beta",
        delay_s: float = 1.5,
        id_factory: Callable[[], UUID] = uuid4,
    ) -> None:
        self._sleep = sleep
        self.routine = Routine(automation_b_spec(delay_s), controller_alias, id_factory=id_factory)

    def on_pressure(self, pressure: float, now_s: float) -> None:
        self._sleep.update(pressure, now_s)

    def observe_light(self, on: bool | None) -> None:
        self.routine.observe_light(on)

    def condition(self, now_s: float) -> bool | None:
        return self._sleep.current(now_s)

    def step(self, now_s: float) -> CommandIntent | None:
        return self.routine.step(now_s, self.condition(now_s))

    def status(self) -> RoutineStatus:
        return self.routine.status()
