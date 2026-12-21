"""Rule Gate: Go / No-Go / Hold from observed Interactions only.

Rule (policy ``rule-v0.1``, thresholds unmeasured until rehearsal):

* Only a state-changing, successful CASE Command can be judged as a repeat.
  LOCAL and GROUP inputs are Go here; LOCAL still matters to the Safety Gate.
* Compare with the previous state-changing CASE Command in the same scope,
  stopping at a LOCAL input (a direct user action starts a new chain).
* Different Source and opposite direction ("reversal"):
    gap <= short_reversal_s  -> No-Go (repeat confirmed by timing)
    gap <= hold_reversal_s   -> Hold  (device-level facts are ambiguous)
    otherwise                -> Go
* Anything else is Go.

Tiny AI values are attached as reference only; the Pi Rule decides (ADR 0002).
The Gate never blocks the current Matter Command: it runs after the device
has already reported it.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from trace.interaction import InteractionRecord

from .decisions import Decision


class RuleReason(StrEnum):
    LOCAL_INPUT = "local_input"
    GROUP_INPUT = "group_input"
    FAILED_COMMAND = "failed_command"
    NO_STATE_CHANGE = "no_state_change"
    NO_PRIOR_CASE = "no_prior_case"
    SAME_SOURCE = "same_source"
    SAME_DIRECTION = "same_direction"
    SHORT_REVERSAL = "short_reversal"
    LONG_REVERSAL = "long_reversal"
    STALE_REVERSAL = "stale_reversal"


@dataclass(frozen=True)
class RulePolicy:
    short_reversal_s: float = 5.0
    hold_reversal_s: float = 120.0
    version: str = "rule-v0.1"

    def __post_init__(self) -> None:
        for value in (self.short_reversal_s, self.hold_reversal_s):
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("rule thresholds must be positive")
        if self.hold_reversal_s <= self.short_reversal_s:
            raise ValueError("hold window must be longer than the short window")


@dataclass(frozen=True)
class RuleEvaluation:
    decision: Decision
    reason: RuleReason
    current: InteractionRecord
    previous_case: InteractionRecord | None
    gap_s: float | None
    reversal_chain: int
    policy_version: str


def _is_judgeable_case(record: InteractionRecord) -> bool:
    return record.source_class == "CASE" and record.succeeded and record.state_changed


def _previous_case(history: Sequence[InteractionRecord]) -> InteractionRecord | None:
    for record in reversed(history[:-1]):
        if record.source_class == "LOCAL":
            return None
        if _is_judgeable_case(record):
            return record
    return None


def _reversal_chain(history: Sequence[InteractionRecord], short_ms: float) -> int:
    """Count consecutive short reversals ending at the current record (display only)."""

    chain = 0
    cases = []
    for record in reversed(history):
        if record.source_class == "LOCAL":
            break
        if _is_judgeable_case(record):
            cases.append(record)
    for newer, older in zip(cases, cases[1:]):
        if (
            newer.source_token != older.source_token
            and newer.direction != older.direction
            and newer.mono_ms - older.mono_ms <= short_ms
        ):
            chain += 1
        else:
            break
    return chain


def evaluate_rule(history: Sequence[InteractionRecord], policy: RulePolicy) -> RuleEvaluation:
    """Judge ``history[-1]`` against earlier records of the same scope."""

    if not history:
        raise ValueError("history must include the current Interaction")
    current = history[-1]
    if any(r.scope != current.scope for r in history):
        raise ValueError("history mixes device/boot/target scopes")

    def result(decision: Decision, reason: RuleReason, prev=None, gap=None) -> RuleEvaluation:
        chain = _reversal_chain(history, policy.short_reversal_s * 1000)
        return RuleEvaluation(decision, reason, current, prev, gap, chain, policy.version)

    if current.source_class == "LOCAL":
        return result(Decision.GO, RuleReason.LOCAL_INPUT)
    if current.source_class == "GROUP":
        return result(Decision.GO, RuleReason.GROUP_INPUT)
    if not current.succeeded:
        return result(Decision.GO, RuleReason.FAILED_COMMAND)
    if not current.state_changed:
        return result(Decision.GO, RuleReason.NO_STATE_CHANGE)

    previous = _previous_case(history)
    if previous is None:
        return result(Decision.GO, RuleReason.NO_PRIOR_CASE)
    gap_s = (current.mono_ms - previous.mono_ms) / 1000
    if previous.source_token == current.source_token:
        return result(Decision.GO, RuleReason.SAME_SOURCE, previous, gap_s)
    if previous.direction == current.direction:
        return result(Decision.GO, RuleReason.SAME_DIRECTION, previous, gap_s)
    if gap_s <= policy.short_reversal_s:
        return result(Decision.NO_GO, RuleReason.SHORT_REVERSAL, previous, gap_s)
    if gap_s <= policy.hold_reversal_s:
        return result(Decision.HOLD, RuleReason.LONG_REVERSAL, previous, gap_s)
    return result(Decision.GO, RuleReason.STALE_REVERSAL, previous, gap_s)
