"""Offline repeat label: contract 6.2 / 6.2a / 6.2b (v1.1 proposal).

Labels look into the *future*, so they are computed offline only. Nothing
here feeds the online Feature Builder, the Gate, or a Hold decision.

    1     two qualifying CASE alternations confirmed within (t, t+15 s],
          before any intervention or observation break (kept if a break follows)
    0     the whole 15 s was observed, with no break and no intervention, and
          no repeat. A missing record never counts as "nothing happened".
    None  could not be confirmed (excluded from training and label-based
          evaluation; the reason is reported)

Two clocks meet here. The future window is measured on the device clock
(``mono_ms``). Interventions are ordered against records on the Pi clock
(``received_s``). When the order is unclear the result is None.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass

HORIZON_MS = 15_000
REQUIRED_ALTERNATIONS = 2


@dataclass(frozen=True)
class LabelRecord:
    """One canonical Interaction with its Pi receive time (seconds)."""

    key: str
    device_id: str
    boot_id: str
    target: str
    seq: int
    mono_ms: int
    received_s: float
    source_class: str
    source_token: str
    direction: str  # ON / OFF; TOGGLE already resolved by post_state (F4)
    state_changed: bool
    succeeded: bool


@dataclass(frozen=True)
class Break:
    """Intervention or observation break on the Pi clock, [start_s, end_s].

    ``device_id = None`` affects every device (pause, operator marker, MQTT
    outage, invalid receipt); otherwise only that device (reboot, ESP offline).
    """

    start_s: float
    end_s: float
    kind: str
    device_id: str | None = None


@dataclass(frozen=True)
class Label:
    value: int | None
    reason: str


def _missing_between(seqs: Sequence[int], low: int, high: int) -> bool:
    """True if some sequence number strictly between ``low`` and ``high`` is absent."""

    if high - low <= 1:
        return False
    present = bisect.bisect_left(seqs, high) - bisect.bisect_right(seqs, low)
    return present < high - low - 1


def label_sample(
    sample: LabelRecord,
    device_records: Sequence[LabelRecord],
    breaks: Sequence[Break],
    *,
    lookback_start_s: float,
    observed_until_s: float,
    horizon_ms: int = HORIZON_MS,
) -> Label:
    """Label ``sample`` from the same device/boot records (any target, any order)."""

    if sample.source_class == "GROUP":
        return Label(None, "group_reference")
    relevant = [b for b in breaks if b.device_id in (None, sample.device_id)]

    # The online feature inputs must be free of interventions (6.2a: no automatic
    # reuse of observations made during or right after an intervention).
    for b in relevant:
        if b.start_s <= sample.received_s and b.end_s >= lookback_start_s:
            return Label(None, f"history_{b.kind}")

    end_mono = sample.mono_ms + horizon_ms
    end_s = sample.received_s + horizon_ms / 1000
    upcoming = [b for b in relevant if sample.received_s < b.start_s <= end_s]
    first_break = min(upcoming, key=lambda b: b.start_s, default=None)
    break_s = first_break.start_s if first_break else math.inf

    same_boot = sorted((r for r in device_records
                        if r.device_id == sample.device_id and r.boot_id == sample.boot_id),
                       key=lambda r: r.seq)
    seqs = [r.seq for r in same_boot]
    future = sorted((r for r in same_boot
                     if r.target == sample.target and sample.mono_ms < r.mono_ms <= end_mono),
                    key=lambda r: r.mono_ms)

    comparator = sample if sample.source_class == "CASE" else None  # 6.2b
    count = 0
    for record in future:
        if record.received_s >= break_s:  # a break at the same instant counts as first
            return Label(None, first_break.kind)
        if _missing_between(seqs, sample.seq, record.seq):
            return Label(None, "missing_record")
        if record.source_class != "CASE":
            # LOCAL/GROUP resets the comparison: the outcome was intervened (6.2b).
            return Label(None, "local_or_group_in_future")
        if not record.succeeded:
            return Label(None, "failed_command_in_future")
        if (comparator is not None and record.state_changed
                and record.source_token != comparator.source_token
                and record.direction != comparator.direction):
            count += 1
            if count >= REQUIRED_ALTERNATIONS:
                return Label(1, "repeat_confirmed")
        comparator = record  # unchanged-state and same-direction CASE still update it

    if first_break is not None:
        return Label(None, first_break.kind)
    if end_s > observed_until_s:
        return Label(None, "observation_end")
    after = next((r for r in same_boot if r.mono_ms > end_mono), None)
    last_seq = after.seq if after is not None else (seqs[-1] + 1 if seqs else sample.seq + 1)
    if _missing_between(seqs, sample.seq, last_seq):
        return Label(None, "missing_record")
    return Label(0, "no_repeat_observed")
