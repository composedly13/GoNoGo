"""Stable decision labels only; decision logic is intentionally not implemented yet."""

from enum import StrEnum


class Decision(StrEnum):
    """Externally visible triage results."""

    GO = "Go"
    NO_GO = "No-Go"
    HOLD = "Hold"


class HoldAction(StrEnum):
    """Maximum action vocabulary before the Safety Gate selects a subset."""

    IGNORE = "ignore"
    WAIT = "wait"
    PAUSE = "pause"
    NOTIFY = "notify"
