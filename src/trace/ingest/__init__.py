"""Offline validation for the proposed ESP Interaction Trace profile.

This package does not receive MQTT, authenticate CASE, or assign A/B labels.
"""

from .esp_trace import (
    SequenceObservation,
    TraceSequenceTracker,
    TraceValidationError,
    ValidatedEspTrace,
    parse_esp_trace,
)

__all__ = (
    "SequenceObservation",
    "TraceSequenceTracker",
    "TraceValidationError",
    "ValidatedEspTrace",
    "parse_esp_trace",
)
