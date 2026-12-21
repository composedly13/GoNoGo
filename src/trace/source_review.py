"""Offline review of receipt quality and device-reported Source claims.

No result from this module proves a CASE peer or authorizes an A pause. The
actual Source hook and P0 evidence are deliberately outside this boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class RecordQuality(StrEnum):
    PENDING = "pending"
    INVALID = "invalid"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"
    HISTORY_ONLY = "history_only"
    CONTIGUOUS_CLAIM = "contiguous_claim"


class SourceKind(StrEnum):
    NONE = "none"
    CASE_CLAIM = "case_claim"
    LOCAL_CLAIM = "local_claim"
    GROUP_CLAIM = "group_claim"


@dataclass(frozen=True)
class SourceObservation:
    receipt_id: UUID
    validity: str
    sequence_status: str | None
    unresolved_gap_count: int | None
    source_evidence: str
    source_class: str | None
    fabric_context: str | None
    case_peer_node_id: str | None
    group_id: str | None
    time_synced: bool | None


@dataclass(frozen=True)
class CandidateBinding:
    binding_id: UUID
    registry_version: str
    fabric_context: str
    case_peer_node_id: str
    controller_alias: str
    evidence_status: str


@dataclass(frozen=True)
class SourceReview:
    quality: RecordQuality
    kind: SourceKind
    candidate_alias: str | None
    candidate_binding_id: UUID | None

    @property
    def automatic_pause_eligible(self) -> bool:
        # R3 has no authenticated runtime Source proof. A later, separate
        # safety boundary must establish that proof before any A pause.
        return False


def review_source(
    observation: SourceObservation | None,
    registry_version: str,
    bindings: tuple[CandidateBinding, ...] = (),
) -> SourceReview:
    """Classify *claims*; never promote a DB binding to authenticated Source."""

    if observation is None:
        return SourceReview(RecordQuality.PENDING, SourceKind.NONE, None, None)
    if observation.validity != "valid":
        return SourceReview(RecordQuality.INVALID, SourceKind.NONE, None, None)

    if observation.sequence_status == "duplicate":
        quality = RecordQuality.DUPLICATE
    elif observation.sequence_status == "conflict":
        quality = RecordQuality.CONFLICT
    elif (
        observation.sequence_status == "in_order"
        and observation.unresolved_gap_count == 0
        and observation.time_synced is True
    ):
        quality = RecordQuality.CONTIGUOUS_CLAIM
    else:
        quality = RecordQuality.HISTORY_ONLY

    # A conflicting receipt may contain different Source fields from the
    # canonical interaction joined by the database. Never copy its alias.
    if quality in (RecordQuality.DUPLICATE, RecordQuality.CONFLICT):
        return SourceReview(quality, SourceKind.NONE, None, None)

    if observation.source_class == "LOCAL":
        return SourceReview(quality, SourceKind.LOCAL_CLAIM, None, None)
    if observation.source_class == "GROUP":
        return SourceReview(quality, SourceKind.GROUP_CLAIM, None, None)
    if observation.source_class != "CASE":
        return SourceReview(RecordQuality.INVALID, SourceKind.NONE, None, None)

    matching = [
        binding for binding in bindings
        if binding.registry_version == registry_version
        and binding.controller_alias in ("A", "B")
        and binding.fabric_context == observation.fabric_context
        and binding.case_peer_node_id == observation.case_peer_node_id
    ]
    if len(matching) != 1:
        return SourceReview(quality, SourceKind.CASE_CLAIM, None, None)
    binding = matching[0]
    return SourceReview(
        quality, SourceKind.CASE_CLAIM,
        binding.controller_alias, binding.binding_id,
    )
