"""R4 offline tests: independent A/B automations on a virtual clock.

No Matter Command is sent. Sensor values are synthetic test inputs.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from matter.automations import (  # noqa: E402
    OccupancyLightAutomation,
    PauseNotAllowed,
    RoutineSpec,
    RoutineState,
    SleepOffAutomation,
)
from matter.controllers import (  # noqa: E402
    ControllerIdentity,
    RecordingCommandSink,
    build_onoff_argv,
)
from matter.controllers.chip_tool import ChipToolCommandSink  # noqa: E402
from matter.sensors import DarknessDetector, FixedOccupancy, SleepDetector  # noqa: E402

DARK, BRIGHT = 5.0, 200.0
LYING, UP = 0.9, 0.0


def run(automation, start: float, end: float, step: float = 0.1, feed=None):
    """Step on a virtual clock; ``feed(now)`` refreshes sensors. Returns intents."""

    intents = []
    ticks = int(round((end - start) / step))
    for i in range(ticks + 1):
        now = round(start + i * step, 6)
        if feed is not None:
            feed(now)
        intent = automation.step(now)
        if intent is not None:
            intents.append(intent)
    return intents


class SensorConditionTests(unittest.TestCase):
    def test_darkness_uses_hysteresis_and_goes_unknown_when_stale(self) -> None:
        d = DarknessDetector(dark_at_or_below_lux=30, bright_at_or_above_lux=60, stale_after_s=5)
        self.assertIsNone(d.current(0))
        self.assertTrue(d.update(10, 0))
        self.assertTrue(d.update(45, 1))  # inside band keeps dark
        self.assertFalse(d.update(80, 2))
        self.assertFalse(d.update(45, 3))
        self.assertIsNone(d.current(9))

    def test_sleep_needs_settle_time_in_both_directions(self) -> None:
        s = SleepDetector(lying_at_or_above=0.6, up_at_or_below=0.3, settle_s=0.5)
        self.assertIsNone(s.update(0.9, 0.0))
        self.assertIsNone(s.update(0.9, 0.4))
        self.assertTrue(s.update(0.9, 0.5))
        self.assertTrue(s.update(0.1, 1.0))  # brief release ignored
        self.assertTrue(s.update(0.9, 1.2))
        self.assertTrue(s.update(0.1, 2.0))
        self.assertFalse(s.update(0.1, 2.6))

    def test_invalid_thresholds_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            DarknessDetector(dark_at_or_below_lux=60, bright_at_or_above_lux=30)
        with self.assertRaises(ValueError):
            SleepDetector(lying_at_or_above=0.2, up_at_or_below=0.3)


class AutomationATests(unittest.TestCase):
    def make(self) -> OccupancyLightAutomation:
        return OccupancyLightAutomation(DarknessDetector(), occupancy=FixedOccupancy(True))

    def test_turns_on_after_recheck_delay_only(self) -> None:
        a = self.make()
        a.observe_light(False)
        intents = run(a, 0.0, 1.4, feed=lambda now: a.on_lux(DARK, now))
        self.assertEqual(intents, [])
        intents = run(a, 1.5, 1.5, feed=lambda now: a.on_lux(DARK, now))
        self.assertEqual(len(intents), 1)
        self.assertEqual(intents[0].command, "ON")
        self.assertEqual(intents[0].controller_alias, "alpha")
        self.assertAlmostEqual(intents[0].created_mono_s - intents[0].armed_mono_s, 1.5)

    def test_condition_lost_before_recheck_cancels(self) -> None:
        a = self.make()
        a.observe_light(False)
        run(a, 0.0, 1.0, feed=lambda now: a.on_lux(DARK, now))
        intents = run(a, 1.1, 3.0, feed=lambda now: a.on_lux(BRIGHT, now))
        self.assertEqual(intents, [])

    def test_light_turned_on_by_someone_else_before_recheck_cancels(self) -> None:
        a = self.make()
        a.observe_light(False)
        run(a, 0.0, 1.0, feed=lambda now: a.on_lux(DARK, now))
        a.observe_light(True)
        self.assertEqual(run(a, 1.1, 3.0, feed=lambda now: a.on_lux(DARK, now)), [])

    def test_sends_once_then_waits_for_state(self) -> None:
        a = self.make()
        a.observe_light(False)
        intents = run(a, 0.0, 2.5, feed=lambda now: a.on_lux(DARK, now))
        self.assertEqual(len(intents), 1)
        self.assertEqual(a.status().state, RoutineState.AWAITING_STATE)
        a.observe_light(True)
        self.assertEqual(run(a, 2.6, 6.0, feed=lambda now: a.on_lux(DARK, now)), [])
        self.assertEqual(a.status().state, RoutineState.IDLE)

    def test_unknown_light_or_stale_sensor_never_generates(self) -> None:
        a = self.make()
        self.assertEqual(run(a, 0.0, 3.0, feed=lambda now: a.on_lux(DARK, now)), [])
        a.observe_light(False)
        a.on_lux(DARK, 3.0)
        self.assertEqual(run(a, 20.0, 25.0), [])  # no fresh lux: stale -> idle

    def test_pause_stops_next_generation_and_cancels_armed_timer(self) -> None:
        a = self.make()
        a.observe_light(False)
        run(a, 0.0, 1.0, feed=lambda now: a.on_lux(DARK, now))
        a.pause(1.0, 60.0, uuid4())
        self.assertEqual(run(a, 1.1, 60.6, step=0.5, feed=lambda now: a.on_lux(DARK, now)), [])
        self.assertTrue(a.routine.paused)

    def test_pause_expiry_rearms_with_full_delay(self) -> None:
        a = self.make()
        a.observe_light(False)
        a.pause(0.0, 10.0, None)
        self.assertEqual(run(a, 0.0, 9.9, feed=lambda now: a.on_lux(DARK, now)), [])
        intents = run(a, 10.0, 11.4, feed=lambda now: a.on_lux(DARK, now))
        self.assertEqual(intents, [])
        intents = run(a, 11.5, 11.5, feed=lambda now: a.on_lux(DARK, now))
        self.assertEqual(len(intents), 1)
        kinds = [e.kind for e in a.routine.drain_events()]
        self.assertEqual(kinds, ["pause", "pause_expired"])

    def test_manual_release_is_audited_and_rearms(self) -> None:
        a = self.make()
        a.observe_light(False)
        a.pause(0.0, 60.0, None)
        run(a, 0.0, 5.0, feed=lambda now: a.on_lux(DARK, now))
        self.assertTrue(a.release(5.0, "demo operator"))
        self.assertFalse(a.release(5.0))
        intents = run(a, 5.1, 6.7, feed=lambda now: a.on_lux(DARK, now))
        self.assertEqual(len(intents), 1)
        self.assertEqual([e.kind for e in a.routine.drain_events()], ["pause", "release"])

    def test_a_later_pause_only_extends(self) -> None:
        a = self.make()
        a.pause(0.0, 60.0, None)
        record = a.pause(10.0, 5.0, None)
        self.assertEqual(record.until_mono_s, 60.0)
        record = a.pause(30.0, 60.0, None)
        self.assertEqual(record.until_mono_s, 90.0)
        self.assertEqual(record.started_mono_s, 0.0)


class AutomationBTests(unittest.TestCase):
    def make(self) -> SleepOffAutomation:
        return SleepOffAutomation(SleepDetector(settle_s=0.0))

    def test_held_condition_keeps_turning_off(self) -> None:
        b = self.make()
        b.observe_light(True)
        first = run(b, 0.0, 1.6, feed=lambda now: b.on_pressure(LYING, now))
        self.assertEqual([i.command for i in first], ["OFF"])
        self.assertEqual(first[0].controller_alias, "beta")
        b.observe_light(False)
        run(b, 1.7, 3.0, feed=lambda now: b.on_pressure(LYING, now))
        b.observe_light(True)  # someone turned it back on
        again = run(b, 3.1, 4.7, feed=lambda now: b.on_pressure(LYING, now))
        self.assertEqual([i.command for i in again], ["OFF"])

    def test_released_pressure_stops_b(self) -> None:
        b = self.make()
        b.observe_light(True)
        self.assertEqual(run(b, 0.0, 3.0, feed=lambda now: b.on_pressure(UP, now)), [])

    def test_b_has_no_pause_path(self) -> None:
        b = self.make()
        self.assertFalse(hasattr(b, "pause"))
        with self.assertRaises(PauseNotAllowed):
            b.routine.pause(0.0, 60.0, None)

    def test_spec_rejects_pausable_unlinked_routine(self) -> None:
        with self.assertRaises(ValueError):
            RoutineSpec("B", target_on=False, linked=False, pausable=True)


class IndependenceTests(unittest.TestCase):
    def test_a_and_b_reproduce_the_repeat_and_pause_stops_only_a(self) -> None:
        a = OccupancyLightAutomation(DarknessDetector())
        b = SleepOffAutomation(SleepDetector(settle_s=0.0))
        light = {"on": False}
        log: list[tuple[float, str]] = []

        def tick(now: float) -> None:
            a.on_lux(DARK, now)
            b.on_pressure(LYING, now)
            for automation in (a, b):
                automation.observe_light(light["on"])
                intent = automation.step(now)
                if intent is not None:
                    light["on"] = intent.command == "ON"
                    log.append((now, intent.routine_key + intent.command))

        for i in range(0, 61):
            tick(round(i * 0.1, 6))
        self.assertEqual([entry[1] for entry in log][:3], ["AON", "BOFF", "AON"])

        a.pause(6.1, 60.0, None)
        log.clear()
        for i in range(62, 200):
            tick(round(i * 0.1, 6))
        self.assertTrue(all(entry[1] == "BOFF" for entry in log))
        self.assertFalse(light["on"])

    def test_detectors_are_not_shared(self) -> None:
        a = OccupancyLightAutomation(DarknessDetector())
        b = SleepOffAutomation(SleepDetector())
        self.assertFalse(set(vars(a)) & {"_sleep"})
        self.assertFalse(set(vars(b)) & {"_darkness", "_occupancy"})


class ControllerTests(unittest.TestCase):
    alpha = ControllerIdentity("alpha", 0xA001, light_node_id=1, endpoint=1)

    def test_recording_sink_refuses_cross_routing(self) -> None:
        a = OccupancyLightAutomation(DarknessDetector(), controller_alias="beta")
        a.observe_light(False)
        intents = run(a, 0.0, 1.5, feed=lambda now: a.on_lux(DARK, now))
        with self.assertRaises(ValueError):
            RecordingCommandSink(self.alpha).send(intents[0], 1.5)

    def test_chip_tool_argv_names_the_commissioner(self) -> None:
        argv = build_onoff_argv("chip-tool", self.alpha, "ON")
        self.assertEqual(argv[:5], ["chip-tool", "onoff", "on", "1", "1"])
        self.assertIn("alpha", argv)
        self.assertIn(str(0xA001), argv)
        with self.assertRaises(ValueError):
            build_onoff_argv("chip-tool", self.alpha, "TOGGLE")

    def test_chip_tool_failure_is_reported_not_raised(self) -> None:
        a = OccupancyLightAutomation(DarknessDetector())
        a.observe_light(False)
        intent = run(a, 0.0, 1.5, feed=lambda now: a.on_lux(DARK, now))[0]
        sink = ChipToolCommandSink(self.alpha, runner=lambda argv, t: (1, "CHIP Error 0x32"))
        outcome = sink.send(intent, 1.5)
        self.assertFalse(outcome.accepted)
        self.assertIn("0x32", outcome.error)
        ok = ChipToolCommandSink(self.alpha, runner=lambda argv, t: (0, "")).send(intent, 1.5)
        self.assertTrue(ok.accepted)


if __name__ == "__main__":
    unittest.main()
