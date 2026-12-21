"""Pure Hold request/response contracts; no model call or device action.

Safety Gate owns the allowed-action subset. These types only check that a
response is current and in that subset. A resulting action is not executed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from gate.decisions import HoldAction
from gate.safety import DEMO_HOLD_ACTIONS

# The Safety Gate owns the demo subset; this name is kept for existing imports.
DEMO_ACTIONS = DEMO_HOLD_ACTIONS


@dataclass(frozen=True)
class InteractionEvidence:
    """Model-visible endpoint fact, without sensor or Routine state."""

    receipt_id: UUID
    source_class: str
    source_token: str
    command_kind: str
    pre_state: bool
    post_state: bool
    delta_t_s: float

    @property
    def source_evidence(self) -> str:
        """Structural payload only; authenticated Source needs a later P0 proof."""

        return "device_claim_only"

    def __post_init__(self) -> None:
        if not isinstance(self.receipt_id, UUID):
            raise ValueError("receipt_id must be a UUID")
        if self.source_class not in ("CASE", "LOCAL", "GROUP"):
            raise ValueError("unknown source_class")
        if not isinstance(self.source_token, str) or not self.source_token:
            raise ValueError("source_token required")
        if self.command_kind not in ("ON", "OFF", "TOGGLE"):
            raise ValueError("unknown command_kind")
        if type(self.pre_state) is not bool or type(self.post_state) is not bool:
            raise ValueError("OnOff states must be boolean")
        if type(self.delta_t_s) not in (int, float) or not math.isfinite(self.delta_t_s):
            raise ValueError("delta_t_s must be finite")
        if self.delta_t_s < 0:
            raise ValueError("delta_t_s must be nonnegative")


@dataclass(frozen=True)
class HoldRequest:
    request_id: UUID
    episode_id: UUID
    decision_id: UUID
    evidence: tuple[InteractionEvidence, ...]
    allowed_actions: frozenset[HoldAction]
    created_mono_s: float
    deadline_mono_s: float
    demo_scope: bool = False

    def __post_init__(self) -> None:
        if any(not isinstance(value, UUID) for value in (self.request_id, self.episode_id, self.decision_id)):
            raise ValueError("request/episode/decision IDs must be UUIDs")
        if not isinstance(self.evidence, tuple) or not self.evidence or any(
            not isinstance(item, InteractionEvidence) for item in self.evidence
        ):
            raise ValueError("structured Interaction evidence required")
        if not isinstance(self.allowed_actions, frozenset) or not self.allowed_actions or any(
            not isinstance(action, HoldAction) for action in self.allowed_actions
        ):
            raise ValueError("Safety Gate action subset required")
        if HoldAction.WAIT not in self.allowed_actions:
            raise ValueError("wait must be allowed for safe fallback")
        if self.demo_scope and not self.allowed_actions <= DEMO_ACTIONS:
            raise ValueError("demo Hold may not offer pause")
        if any(
            type(value) not in (int, float) or not math.isfinite(value)
            for value in (self.created_mono_s, self.deadline_mono_s)
        ):
            raise ValueError("monotonic times must be finite")
        if self.created_mono_s < 0 or self.deadline_mono_s <= self.created_mono_s:
            raise ValueError("deadline must follow request creation")


@dataclass(frozen=True)
class HoldResponse:
    request_id: UUID
    episode_id: UUID
    action: str
    reason: str
    received_mono_s: float


class HoldResolutionStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    TIMEOUT = "timeout"
    INVALID = "invalid"
    STALE = "stale"
    SUPERSEDED_BY_NO_GO = "superseded_by_no_go"


@dataclass(frozen=True)
class HoldResolution:
    status: HoldResolutionStatus
    action: HoldAction | None
    request_id: UUID


def resolve_hold(
    request: HoldRequest,
    response: HoldResponse | None,
    *,
    current_episode_id: UUID,
    now_mono_s: float,
    rule_no_go: bool,
) -> HoldResolution:
    """Resolve one response without executing it or changing a Gate decision."""

    if type(now_mono_s) not in (int, float) or not math.isfinite(now_mono_s):
        raise ValueError("now_mono_s must be finite")
    if rule_no_go:
        return HoldResolution(HoldResolutionStatus.SUPERSEDED_BY_NO_GO, None, request.request_id)
    if current_episode_id != request.episode_id:
        return HoldResolution(HoldResolutionStatus.STALE, None, request.request_id)
    if response is not None and (
        response.request_id != request.request_id or response.episode_id != request.episode_id
    ):
        return HoldResolution(HoldResolutionStatus.STALE, None, request.request_id)
    if response is not None and (
        type(response.received_mono_s) not in (int, float)
        or not math.isfinite(response.received_mono_s)
    ):
        return HoldResolution(HoldResolutionStatus.INVALID, HoldAction.WAIT, request.request_id)
    if now_mono_s >= request.deadline_mono_s or (
        response is not None and response.received_mono_s >= request.deadline_mono_s
    ):
        return HoldResolution(HoldResolutionStatus.TIMEOUT, HoldAction.WAIT, request.request_id)
    if response is None:
        return HoldResolution(HoldResolutionStatus.PENDING, None, request.request_id)
    if (
        response.received_mono_s < request.created_mono_s
        or response.received_mono_s > now_mono_s
        or not isinstance(response.action, str)
        or response.action not in request.allowed_actions
        or not isinstance(response.reason, str)
        or not response.reason.strip()
        or len(response.reason) > 160
        or "\n" in response.reason
        or "\r" in response.reason
    ):
        return HoldResolution(HoldResolutionStatus.INVALID, HoldAction.WAIT, request.request_id)
    return HoldResolution(HoldResolutionStatus.ACCEPTED, HoldAction(response.action), request.request_id)
