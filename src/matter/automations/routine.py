"""Clock-driven Routine core shared by the two independent demo automations.

A Routine never sees the other Routine, the Gate, or the Interaction Trace.
It owns its own view of the light (from its own Controller subscription),
arms when its condition asks for the opposite state, and re-checks the
condition, the light, and its pause state at the moment it would generate a
Command. A pause stops only *future* generation; a Command already handed to
the Controller is never recalled.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID, uuid4


_EPSILON_S = 1e-6  # clock arithmetic tolerance, far below any real timing


class RoutineState(StrEnum):
    IDLE = "idle"
    ARMED = "armed"
    AWAITING_STATE = "awaiting_state"
    PAUSED = "paused"


class PauseNotAllowed(RuntimeError):
    """Raised when a pause targets a Routine that is not linked/pausable."""


@dataclass(frozen=True)
class RoutineSpec:
    key: str
    target_on: bool
    linked: bool
    pausable: bool
    delay_s: float = 1.5
    confirm_timeout_s: float = 3.0

    def __post_init__(self) -> None:
        if self.key not in ("A", "B"):
            raise ValueError("demo Routine key must be A or B")
        if self.pausable and not self.linked:
            raise ValueError("only a linked Routine may be pausable")
        for name in ("delay_s", "confirm_timeout_s"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be a positive finite number")

    @property
    def command(self) -> str:
        return "ON" if self.target_on else "OFF"


@dataclass(frozen=True)
class CommandIntent:
    """A Command the Routine wants its own Controller to send once."""

    intent_id: UUID
    routine_key: str
    controller_alias: str
    command: str
    armed_mono_s: float
    created_mono_s: float


@dataclass(frozen=True)
class PauseRecord:
    routine_key: str
    started_mono_s: float
    until_mono_s: float
    decision_id: UUID | None


@dataclass(frozen=True)
class RoutineEvent:
    """Audit entry for pause/expiry/release; not part of the Matter Trace."""

    kind: str
    routine_key: str
    at_mono_s: float
    detail: str = ""


@dataclass(frozen=True)
class RoutineStatus:
    key: str
    state: RoutineState
    light_on: bool | None
    condition: bool | None
    paused_until_mono_s: float | None
    commands_generated: int


class Routine:
    def __init__(
        self,
        spec: RoutineSpec,
        controller_alias: str,
        *,
        id_factory: Callable[[], UUID] = uuid4,
    ) -> None:
        if not controller_alias:
            raise ValueError("controller_alias required")
        self.spec = spec
        self.controller_alias = controller_alias
        self._id_factory = id_factory
        self._state = RoutineState.IDLE
        self._light_on: bool | None = None
        self._condition: bool | None = None
        self._armed_at: float | None = None
        self._sent_at: float | None = None
        self._pause: PauseRecord | None = None
        self._generated = 0
        self._events: list[RoutineEvent] = []

    # -- inputs ---------------------------------------------------------
    def observe_light(self, on: bool | None) -> None:
        """Update this Routine's own subscription view of the light."""

        if on is not None and type(on) is not bool:
            raise ValueError("light state must be bool or None")
        self._light_on = on

    def step(self, now_s: float, condition: bool | None) -> CommandIntent | None:
        """Advance the Routine; return at most one new Command intent."""

        if type(now_s) not in (int, float) or not math.isfinite(now_s):
            raise ValueError("now_s must be finite")
        self._condition = condition
        self._expire_pause(now_s)
        if self._pause is not None:
            self._armed_at = None
            return None

        wants_change = (
            condition is True
            and self._light_on is not None
            and self._light_on != self.spec.target_on
        )
        if self._state is RoutineState.AWAITING_STATE:
            assert self._sent_at is not None
            if self._light_on == self.spec.target_on:
                self._state = RoutineState.IDLE
                self._sent_at = None
            elif now_s - self._sent_at >= self.spec.confirm_timeout_s:
                self._state = RoutineState.IDLE
                self._sent_at = None
            else:
                return None

        if not wants_change:
            self._armed_at = None
            self._state = RoutineState.IDLE
            return None
        if self._armed_at is None:
            self._armed_at = now_s
            self._state = RoutineState.ARMED
            return None
        if now_s - self._armed_at < self.spec.delay_s - _EPSILON_S:
            return None

        # Re-check happened above with the *current* condition, light view,
        # and pause state. Generate exactly one Command.
        intent = CommandIntent(
            intent_id=self._id_factory(),
            routine_key=self.spec.key,
            controller_alias=self.controller_alias,
            command=self.spec.command,
            armed_mono_s=self._armed_at,
            created_mono_s=now_s,
        )
        self._armed_at = None
        self._sent_at = now_s
        self._state = RoutineState.AWAITING_STATE
        self._generated += 1
        return intent

    # -- pause boundary (A only) ---------------------------------------
    def pause(self, now_s: float, duration_s: float, decision_id: UUID | None) -> PauseRecord:
        if not self.spec.pausable:
            raise PauseNotAllowed(f"Routine {self.spec.key} is not linked/pausable")
        if type(duration_s) not in (int, float) or not math.isfinite(duration_s) or duration_s <= 0:
            raise ValueError("duration_s must be positive")
        until = now_s + duration_s
        if self._pause is not None:
            # Extend only; a later No-Go never shortens an existing pause.
            until = max(until, self._pause.until_mono_s)
            started = self._pause.started_mono_s
        else:
            started = now_s
        self._pause = PauseRecord(self.spec.key, started, until, decision_id)
        self._armed_at = None
        self._state = RoutineState.PAUSED
        self._events.append(RoutineEvent("pause", self.spec.key, now_s, f"until={until:.3f}"))
        return self._pause

    def release(self, now_s: float, note: str = "operator") -> bool:
        """Manual release (demo operation). Returns False when not paused."""

        if self._pause is None:
            return False
        self._pause = None
        self._state = RoutineState.IDLE
        self._events.append(RoutineEvent("release", self.spec.key, now_s, note))
        return True

    def _expire_pause(self, now_s: float) -> None:
        if self._pause is not None and now_s >= self._pause.until_mono_s:
            self._pause = None
            self._state = RoutineState.IDLE
            self._events.append(RoutineEvent("pause_expired", self.spec.key, now_s))

    # -- read-only views -----------------------------------------------
    @property
    def paused(self) -> bool:
        return self._pause is not None

    def drain_events(self) -> list[RoutineEvent]:
        events, self._events = self._events, []
        return events

    def status(self) -> RoutineStatus:
        return RoutineStatus(
            key=self.spec.key,
            state=self._state,
            light_on=self._light_on,
            condition=self._condition,
            paused_until_mono_s=self._pause.until_mono_s if self._pause else None,
            commands_generated=self._generated,
        )
