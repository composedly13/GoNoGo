from __future__ import annotations

import unittest

from scripts.rpi5.judge_relay import Projection


class JudgeRelayTests(unittest.TestCase):
    def test_projection_removes_private_identifiers_and_keeps_explanation(self) -> None:
        p = Projection()
        p.apply({"type": "state", "state": {
            "scene": "C", "scene_started_at_s": 10.0, "now_mono_s": 52.0,
            "a_paused_until": 70.0, "light_on": False,
            "scene_decisions": {"Go": 1, "No-Go": 1, "Hold": 1},
            "devices": {"esp": [{"role": "pressure", "value": 800,
                                    "device_id": "must-not-leak"}]},
        }})
        p.apply({"type": "event", "event": {"kind": "trace", "at_mono_s": 50.0,
            "data": {"receipt_id": "private-receipt", "candidate": "A", "command": "ON",
                     "pre": False, "post": True, "delta_t_s": 4.0}}})
        p.apply({"type": "event", "event": {"kind": "decision", "at_mono_s": 50.1,
            "data": {"receipt_id": "private-receipt", "decision": "No-Go",
                     "reason": "alternate_reversal", "gap_s": 4.0,
                     "ai": {"p_repeat": 0.93, "confidence": 0.88, "ai_source": "nrf"}}}})
        p.apply({"type": "event", "event": {"kind": "a_paused", "at_mono_s": 50.2,
            "data": {"until_mono_s": 70.0}}})
        out = p.export()
        self.assertEqual(out["decision"]["label"], "No-Go")
        self.assertEqual(out["automation"]["pause_remaining_s"], 18.0)
        self.assertEqual(out["timeline"][0]["elapsed_s"], 40.0)
        self.assertEqual(out["devices"]["pressure"], 800)
        rendered = repr(out)
        self.assertNotIn("must-not-leak", rendered)
        self.assertNotIn("private-receipt", rendered)

    def test_projection_carries_judge_screen_context(self) -> None:
        p = Projection()
        p.apply({"type": "state", "state": {
            "scene": "C", "scene_started_at_s": 10.0, "now_mono_s": 75.0,
            "a_paused_until": 125.0, "llm_calls_scene": 1, "light_on": False,
        }})
        p.apply({"type": "event", "event": {"kind": "sensor_state", "at_mono_s": 48.0,
            "data": {"sensor": "pressure", "automation": "B", "state": "lying", "value": 2154}}})
        p.apply({"type": "event", "event": {"kind": "sensor_state", "at_mono_s": 49.0,
            "data": {"sensor": "lux", "automation": "A", "state": "night-mode", "value": 3}}})
        p.apply({"type": "event", "event": {"kind": "trace", "at_mono_s": 61.4,
            "data": {"receipt_id": "r3", "candidate": "B", "command": "OFF",
                     "pre": True, "post": False, "delta_t_s": 39.1}}})
        p.apply({"type": "event", "event": {"kind": "decision", "at_mono_s": 61.5,
            "data": {"receipt_id": "r3", "decision": "Hold", "reason": "long_reversal",
                     "gap_s": 39.121, "safety_blocked": ["no_recent_local", "Free text!"], "ai": {}}}})
        p.apply({"type": "event", "event": {"kind": "hold_requested", "at_mono_s": 61.6,
            "data": {"llm_called": True, "allowed": ["wait", "notify", "ignore", "<b>"]}}})
        p.apply({"type": "event", "event": {"kind": "hold_resolved", "at_mono_s": 62.9,
            "data": {"llm_called": True, "status": "accepted", "action": "wait",
                     "elapsed_s": 1.284, "reason": "free text from the model"}}})
        p.apply({"type": "event", "event": {"kind": "a_paused", "at_mono_s": 65.0,
            "data": {"until_mono_s": 125.0}}})
        out = p.export()
        item = out["timeline"][0]
        self.assertEqual((item["reason"], item["gap_s"]), ("long_reversal", 39.121))
        self.assertEqual(out["decision"]["safety_blocked"], ["no_recent_local"])
        self.assertEqual(out["llm"]["allowed"], ["wait", "notify", "ignore"])
        self.assertEqual((out["llm"]["action"], out["llm"]["elapsed_s"]), ("wait", 1.284))
        self.assertEqual(out["llm"]["calls_scene"], 1)
        self.assertNotIn("free text", repr(out))
        self.assertEqual(out["automation"]["pause_total_s"], 60.0)
        self.assertEqual(out["automation"]["pause_started_elapsed_s"], 55.0)
        self.assertEqual(out["scene"]["elapsed_s"], 65.0)
        self.assertEqual(out["devices"]["pressure_state"], "lying")
        self.assertIsNone(out["devices"]["lux_state"])
        p.apply({"type": "event", "event": {"kind": "scene_reset", "at_mono_s": 80.0, "data": {}}})
        self.assertNotIn("pause_total_s", p.export()["automation"])

    def test_unknown_source_is_not_published_verbatim(self) -> None:
        p = Projection()
        p.apply({"type": "event", "event": {"kind": "trace", "at_mono_s": 1.0,
            "data": {"receipt_id": "r", "candidate": "esp32s3-secret", "command": "OFF",
                     "pre": True, "post": False, "delta_t_s": 2.0}}})
        self.assertEqual(p.export()["interaction"]["source"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
