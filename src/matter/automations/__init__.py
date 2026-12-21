"""Independent demo automations A/B and their shared clock-driven core."""

from .demo import (
    OccupancyLightAutomation,
    SleepOffAutomation,
    automation_a_spec,
    automation_b_spec,
)
from .routine import (
    CommandIntent,
    PauseNotAllowed,
    PauseRecord,
    Routine,
    RoutineEvent,
    RoutineSpec,
    RoutineState,
    RoutineStatus,
)

__all__ = (
    "CommandIntent",
    "OccupancyLightAutomation",
    "PauseNotAllowed",
    "PauseRecord",
    "Routine",
    "RoutineEvent",
    "RoutineSpec",
    "RoutineState",
    "RoutineStatus",
    "SleepOffAutomation",
    "automation_a_spec",
    "automation_b_spec",
)
