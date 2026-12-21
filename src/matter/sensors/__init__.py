"""Sensor readings turned into automation-only conditions.

Each automation owns its own detector. These values never enter the
Interaction Trace, the Feature Builder, the Tiny AI, or Hold evidence.
"""

from .conditions import DarknessDetector, FixedOccupancy, SleepDetector

__all__ = ("DarknessDetector", "FixedOccupancy", "SleepDetector")
