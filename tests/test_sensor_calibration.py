"""Sensor timeline events and calibration proposals (synthetic numbers, not measurements)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "rpi5"))

import calibrate_sensors  # noqa: E402
from rpi5.app.sensor_timeline import SensorTimeline  # noqa: E402

THRESHOLDS = {"dark": 100.0, "bright": 300.0, "lying": 900.0, "up": 400.0}


class SensorTimelineTests(unittest.TestCase):
    def test_only_condition_flips_become_events(self) -> None:
        tl = SensorTimeline(THRESHOLDS)
        self.assertEqual(tl.check({"lux": None, "pressure": None}), [])  # nothing heard yet
        tl.reading("lux", 22.0)
        self.assertEqual(tl.check({"lux": True}),
                         [{"sensor": "lux", "automation": "A", "state": "dark", "value": 22.0,
                           "threshold": 100.0}])
        tl.reading("lux", 25.0)
        self.assertEqual(tl.check({"lux": True}), [])                    # same state: nothing
        tl.reading("lux", 1034.0)
        self.assertEqual(tl.check({"lux": False})[0]["state"], "bright")
        self.assertEqual(tl.check({"lux": None})[0]["state"], "stale")    # sensor went quiet

    def test_leaving_lying_carries_the_peak_pressure(self) -> None:
        tl = SensorTimeline(THRESHOLDS)
        tl.reading("pressure", 50.0)
        tl.check({"pressure": False})
        tl.reading("pressure", 1200.0)
        self.assertEqual(tl.check({"pressure": True})[0]["value"], 1200.0)
        for value in (1800.0, 2600.0, 2100.0, 300.0):
            tl.reading("pressure", value)
        up = tl.check({"pressure": False})[0]
        self.assertEqual((up["state"], up["peak"], up["value"], up["threshold"]), ("up", 2600.0, 300.0, 400.0))


class CalibrationProposalTests(unittest.TestCase):
    def phase(self, values):
        return calibrate_sensors.summarize(values)

    def test_separated_states_give_thresholds_inside_the_gap(self) -> None:
        phases = {"lux:off": self.phase([20.0 + i % 5 for i in range(50)]),
                  "lux:on": self.phase([1000.0 + i % 40 for i in range(50)]),
                  "pressure:empty": self.phase([float(i % 108) for i in range(50)]),
                  "pressure:lying": self.phase([1500.0 + i * 10 for i in range(50)])}
        out = calibrate_sensors.propose(phases)
        self.assertTrue(out["ok"])
        self.assertTrue(24 < out["dark_at_or_below_lux"] < out["bright_at_or_above_lux"] < 1000)
        self.assertTrue(107 < out["up_at_or_below"] < out["lying_at_or_above"] < 1500)
        self.assertIn("dark_at_or_below_lux", calibrate_sensors.snippet(out))

    def test_overlapping_states_are_refused(self) -> None:
        phases = {"lux:off": self.phase([400.0] * 30), "lux:on": self.phase([380.0] * 30)}
        out = calibrate_sensors.propose(phases)
        self.assertFalse(out["ok"])
        self.assertNotIn("dark_at_or_below_lux", out)
        self.assertTrue(any("pressure: measure" in n for n in out["notes"]))


if __name__ == "__main__":
    unittest.main()
