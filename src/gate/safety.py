"""Safety Gate: may a No-Go pause automation A's *next* Command generation?

Baseline 13 conditions, all required:
1. user permission  2. low-risk device  3. recent LOCAL direct input
4. No-Go (Rule-confirmed)  5. an adjustable, linked automation involved
plus a Source condition: the Source attribution behind the A/B mapping must
be P0-verified, or explicitly ``mock`` while the hub runs in mock mode.

The Safety Gate never pauses B, never blocks the current Matter Command, and
never turns ``device_claim_only`` into verified Source by itself.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum

from .decisions import Decision, HoldAction

DEMO_HOLD_ACTIONS = frozenset({HoldAction.WAIT, HoldAction.NOTIFY, HoldAction.IGNORE})


class SourceAttribution(StrEnum):
    UNVERIFIED = "unverified"
    MOCK = "mock"
    P0_VERIFIED = "p0_verified"


class RunMode(StrEnum):
    MOCK = "mock"
    LIVE = "live"


@dataclass(frozen=True)
class SafetyPolicy:
    user_allows_auto_pause: bool = False
    low_risk_device_classes: frozenset[str] = field(
        default_factory=lambda: frozenset({"light", "plug", "switch", "fan"})
    )
    recent_local_s: float = 120.0
    pause_s: float = 60.0
    demo_hold_scope: bool = True
    version: str = "safety-v0.1"

    def __post_init__(self) -> None:
        for value in (self.recent_local_s, self.pause_s):
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("safety durations must be positive")


@dataclass(frozen=True)
class SafetyContext:
    decision: Decision
    device_class: str
    run_mode: RunMode
    source_attribution: SourceAttribution
    involved_aliases: frozenset[str]
    pausable_aliases: frozenset[str]
    seconds_since_local: float | None
    already_paused: frozenset[str] = frozenset()


@dataclass(frozen=True)
class SafetyVerdict:
    pause_targets: frozenset[str]
    blocked_by: tuple[str, ...]
    pause_s: float | None
    hold_actions: frozenset[HoldAction]
    policy_version: str

    @property
    def pause_allowed(self) -> bool:
        return bool(self.pause_targets)


def _source_ok(ctx: SafetyContext) -> str | None:
    if ctx.source_attribution is SourceAttribution.P0_VERIFIED:
        return None
    if ctx.source_attribution is SourceAttribution.MOCK:
        return None if ctx.run_mode is RunMode.MOCK else "mock_source_in_live_mode"
    return "source_unverified"


def hold_actions_for(ctx: SafetyContext, policy: SafetyPolicy) -> frozenset[HoldAction]:
    """Subset offered to the Hold LLM. Demo scope never includes ``pause``."""

    actions = set(DEMO_HOLD_ACTIONS)
    if not policy.demo_hold_scope and not _blocking_reasons(ctx, policy, for_hold=True):
        actions.add(HoldAction.PAUSE)
    return frozenset(actions)


def _blocking_reasons(ctx: SafetyContext, policy: SafetyPolicy, *, for_hold: bool) -> list[str]:
    reasons: list[str] = []
    if not for_hold and ctx.decision is not Decision.NO_GO:
        reasons.append("not_no_go")
    if not policy.user_allows_auto_pause:
        reasons.append("user_permission_off")
    if ctx.device_class not in policy.low_risk_device_classes:
        reasons.append("device_not_low_risk")
    if ctx.seconds_since_local is None or ctx.seconds_since_local > policy.recent_local_s:
        reasons.append("no_recent_local")
    if not (ctx.involved_aliases & ctx.pausable_aliases):
        reasons.append("no_linked_automation")
    source = _source_ok(ctx)
    if source is not None:
        reasons.append(source)
    return reasons


def check_pause(ctx: SafetyContext, policy: SafetyPolicy) -> SafetyVerdict:
    reasons = _blocking_reasons(ctx, policy, for_hold=False)
    targets = frozenset(ctx.involved_aliases & ctx.pausable_aliases) - ctx.already_paused
    if not reasons and not targets:
        reasons.append("already_paused")
    allowed = frozenset() if reasons else targets
    hold = hold_actions_for(ctx, policy) if ctx.decision is Decision.HOLD else frozenset()
    return SafetyVerdict(
        pause_targets=allowed,
        blocked_by=tuple(reasons),
        pause_s=policy.pause_s if allowed else None,
        hold_actions=hold,
        policy_version=policy.version,
    )
