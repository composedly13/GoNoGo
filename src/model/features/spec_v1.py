"""``feature_spec = 1`` exactly as in pi5-nrf54-contract.md section 5.

The input is one scope's history (same device/boot/target), oldest first,
whose last record is the Interaction that triggered the request. Nothing
from the future, no A/B label, and no automation sensor value is used.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from trace.interaction import InteractionRecord

FEATURE_SPEC = 1
K = 8
N = 68
_PER_SLOT = 8


def quantize(x: float) -> int:
    """Contract F1: ``min(127, floor(x * 127 + 0.5))`` after clamping to [0, 1]."""

    if not math.isfinite(x):
        raise ValueError("feature value must be finite")
    x = min(1.0, max(0.0, x))
    return min(127, math.floor(x * 127 + 0.5))


def _log_scaled(seconds: float, divisor: float) -> float:
    return min(1.0, math.log2(1.0 + max(0.0, seconds)) / divisor)


def lookback_start(history: Sequence[InteractionRecord]) -> InteractionRecord:
    """Earliest record that influences ``build_features_v1(history)``.

    The K slots use the last 8 records; ``rate_30s`` counts every record in
    the history within 30 s of the current one. Export uses this to keep
    samples whose inputs were touched by an intervention out of training.
    """

    if not history:
        raise ValueError("history must include the current Interaction")
    current = history[-1]
    first = max(0, len(history) - K)
    for index, record in enumerate(history):
        if current.mono_ms - record.mono_ms <= 30_000:
            return history[min(first, index)]
    return history[first]


def build_features_v1(history: Sequence[InteractionRecord]) -> bytes:
    if not history:
        raise ValueError("history must include the current Interaction")
    current = history[-1]
    if any(r.scope != current.scope for r in history):
        raise ValueError("history mixes device/boot/target scopes")
    for older, newer in zip(history, history[1:]):
        if newer.mono_ms < older.mono_ms:
            raise ValueError("history must be ordered by mono_ms")

    window = list(history[-K:])
    pad = K - len(window)
    values = [0.0] * N
    for index, record in enumerate(window):
        base = (pad + index) * _PER_SLOT
        values[base + 0] = 1.0 if record.source_class == "LOCAL" else 0.0
        values[base + 1] = 1.0 if record.source_class == "CASE" else 0.0
        values[base + 2] = 1.0 if record.source_class == "GROUP" else 0.0
        values[base + 3] = (
            1.0 if index > 0 and window[index - 1].source_token == record.source_token else 0.0
        )
        values[base + 4] = 1.0 if record.direction == "ON" else 0.0
        values[base + 5] = 1.0 if record.direction == "OFF" else 0.0
        values[base + 6] = 1.0 if record.state_changed else 0.0
        values[base + 7] = _log_scaled(record.delta_t_s, 6.0)

    cases = [r.source_token for r in window if r.source_class == "CASE"]
    values[64] = sum(1 for a, b in zip(cases, cases[1:]) if a != b) / 7
    values[65] = min(1.0, len(set(cases)) / 4)
    locals_ = [r for r in window if r.source_class == "LOCAL"]
    if locals_:
        values[66] = _log_scaled((current.mono_ms - locals_[-1].mono_ms) / 1000, 8.0)
    else:
        values[66] = 1.0
    recent = sum(1 for r in history if current.mono_ms - r.mono_ms <= 30_000)
    values[67] = min(1.0, recent / 16)
    return bytes(quantize(v) for v in values)
