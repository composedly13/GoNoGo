"""R8 offline end-to-end tests: demo scenes A/B/C through the whole hub.

Mock light, mock Source, fixture nRF numbers, scripted LLM. These tests pin
the pipeline's behaviour; they are not measurements or Source evidence.
"""

from __future__ import annotations

import contextlib
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from gate import RunMode, SourceAttribution  # noqa: E402
from rpi5.app import simulate  # noqa: E402
from rpi5.app.hub import HubConfig  # noqa: E402
from trace.recorder import TraceTransport  # noqa: E402


class DemoRun:
    def __init__(self, **kwargs) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        self._tmp = tempfile.TemporaryDirectory(dir=scratch)
        self.db = str(Path(self._tmp.name) / "hub.sqlite3")
        self.clock, self.recorder, self.hub, self.room = simulate.build(self.db, **kwargs)

    def close(self) -> None:
        self.recorder.close()
        self._tmp.cleanup()

    def decisions(self, scene: str | None = None) -> list[str]:
        return [e.data["decision"] for e in self.hub.events
                if e.kind == "decision" and (scene is None or e.scene == scene)]

    def events(self, kind: str) -> list:
        return [e for e in self.hub.events if e.kind == kind]


class HubDemoTests(unittest.TestCase):
    def run_demo(self, **kwargs) -> DemoRun:
        run = DemoRun(**kwargs)
        self.addCleanup(run.close)
        simulate.run_demo(run.room)
        return run

    def test_scenes_follow_the_demo_v1_1_script(self) -> None:
        run = self.run_demo(ai=True, llm=True)
        self.assertEqual(run.decisions("A"), ["Go", "Go"])
        # Scene B, then the transition A ON after the operator release.
        self.assertEqual(run.decisions("B"), ["Go", "Go", "No-Go", "Go"])
        self.assertEqual(run.decisions("C"), ["Go", "Go", "Hold", "No-Go", "No-Go"])

    def test_no_go_pauses_only_a_and_scene_reset_keeps_the_pause(self) -> None:
        run = self.run_demo(ai=False, llm=True)
        paused = run.events("a_paused")
        self.assertEqual(len(paused), 2)  # scene B and scene C
        self.assertTrue(all(e.data["latency_s"] < 1.5 for e in paused))
        self.assertTrue(run.room.a.routine.paused)
        self.assertFalse(hasattr(run.room.b, "pause"))
        resets = run.events("scene_reset")
        self.assertEqual([e.data["a_paused"] for e in resets], [False, False, False])
        b_cmds = [line.text for line in run.room.log if line.text.startswith("자동화 B")]
        self.assertEqual(len(b_cmds), 3)  # B keeps running, never paused

    def test_release_restarts_window_so_transition_is_not_a_hold(self) -> None:
        run = self.run_demo(ai=False, llm=True)
        release = run.events("a_released")[0]
        after = [e for e in run.hub.events if e.seq > release.seq and e.kind == "decision"][0]
        self.assertEqual((after.data["decision"], after.data["reason"]), ("Go", "no_prior_case"))

    def test_only_hold_calls_the_llm_once(self) -> None:
        run = self.run_demo(ai=True, llm=True)
        self.assertEqual(run.hub.snapshot()["llm_calls_total"], 1)
        self.assertTrue(all(e.data["llm_called"] is False for e in run.events("decision")))
        resolved = run.events("hold_resolved")
        self.assertEqual(len(resolved), 1)
        self.assertEqual((resolved[0].data["status"], resolved[0].data["action"]), ("accepted", "wait"))

    def test_slow_llm_is_superseded_by_the_rule_no_go(self) -> None:
        run = self.run_demo(ai=False, llm=True, llm_delay_s=2.0)
        resolved = run.events("hold_resolved")[0]
        self.assertEqual(resolved.data["status"], "superseded_by_no_go")
        self.assertFalse(resolved.data["applied"])
        self.assertEqual(run.decisions("C"), ["Go", "Go", "Hold", "No-Go", "No-Go"])

    def test_llm_disabled_hold_falls_back_to_wait(self) -> None:
        run = self.run_demo(ai=False, llm=False)
        resolved = run.events("hold_resolved")[0]
        self.assertEqual((resolved.data["action"], resolved.data["error"]), ("wait", "llm_disabled"))
        self.assertEqual(run.hub.snapshot()["llm_calls_total"], 0)

    def test_disabled_llm_is_reported_as_not_called(self) -> None:
        run = self.run_demo(ai=False, llm=False)
        self.assertEqual([e.data["llm_called"] for e in run.events("hold_requested")], [False])
        self.assertEqual([e.data["llm_called"] for e in run.events("hold_resolved")], [False])
        called = self.run_demo(ai=False, llm=True)
        self.assertEqual([e.data["llm_called"] for e in called.events("hold_requested")], [True])

    def test_accepted_notify_is_a_local_screen_notice(self) -> None:
        run = self.run_demo(ai=False, llm=True,
                            llm_answer='{"pattern": "back_and_forth", "action": "notify"}')
        resolved = run.events("hold_resolved")[0]
        self.assertEqual((resolved.data["status"], resolved.data["action"]), ("accepted", "notify"))
        origins = [e.data["origin"] for e in run.events("notify")]
        self.assertEqual(origins.count("hold"), 1)
        hold_notice = next(e for e in run.events("notify") if e.data["origin"] == "hold")
        self.assertEqual(hold_notice.data["decision_id"], resolved.data["decision_id"])

    def test_tiny_ai_fault_never_stops_judging(self) -> None:
        run = DemoRun(ai=True, llm=True)
        self.addCleanup(run.close)

        def broken(_features):
            raise RuntimeError("driver fault")

        run.hub._nrf.infer = broken
        simulate.run_demo(run.room)
        self.assertEqual(run.decisions("C"), ["Go", "Go", "Hold", "No-Go", "No-Go"])
        views = [e.data["ai"] for e in run.events("decision")]
        self.assertTrue(all(v["ai_source"] == "unavailable" and v["p_repeat"] is None for v in views))
        self.assertEqual(views[0]["failure"], "internal:RuntimeError")

    def test_ai_reference_never_changes_the_decision(self) -> None:
        with_ai = self.run_demo(ai=True, llm=True)
        rule_only = self.run_demo(ai=False, llm=True)
        self.assertEqual(with_ai.decisions(), rule_only.decisions())
        sources = {e.data["ai"]["ai_source"] for e in with_ai.events("decision")}
        self.assertEqual(sources, {"nrf"})
        self.assertEqual({e.data["ai"]["ai_source"] for e in rule_only.events("decision")}, {"off"})

    def test_unplugged_nrf_is_shown_as_unavailable_not_nrf(self) -> None:
        run = DemoRun(ai=True, llm=True)
        self.addCleanup(run.close)
        run.hub._nrf._transport.behavior.offline = True
        simulate.run_demo(run.room)
        views = [e.data["ai"] for e in run.events("decision")]
        self.assertTrue(all(v["ai_source"] == "unavailable" and v["p_repeat"] is None for v in views))
        self.assertTrue(all(v["shown_as_nrf"] is False for v in views))
        self.assertEqual(run.decisions("C"), ["Go", "Go", "Hold", "No-Go", "No-Go"])

    def test_duplicate_delivery_is_recorded_but_not_judged_twice(self) -> None:
        run = DemoRun(ai=False, llm=False)
        self.addCleanup(run.close)
        run.hub.scene_reset("A")
        payload = run.room.light.apply("LOCAL", "OFF")
        run.hub.on_trace(payload)
        run.hub.on_trace(payload)
        self.assertEqual(len(run.decisions()), 1)
        skipped = run.events("trace_not_judged")
        self.assertEqual(skipped[0].data["sequence_status"], "duplicate")
        with contextlib.closing(sqlite3.connect(run.db)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM raw_receipts").fetchone()[0], 2)

    def test_delayed_mqtt_replay_is_stored_without_live_hold_or_pause(self) -> None:
        run = DemoRun(ai=False, llm=False)
        self.addCleanup(run.close)
        run.hub.config = HubConfig(run_mode=RunMode.LIVE,
                                   source_attribution=SourceAttribution.UNVERIFIED)
        off = run.room.light.apply("beta", "OFF")
        run.clock.advance(1.0)
        on = run.room.light.apply("alpha", "ON")
        run.clock.advance(90.0)  # broker outage: both are valid but historical
        run.hub.on_trace(off, TraceTransport.MQTT)
        run.hub.on_trace(on, TraceTransport.MQTT)
        self.assertEqual(run.decisions(), [])
        self.assertEqual([e.data["replay"] for e in run.events("trace")], [True, True])
        self.assertEqual([e.data["rejection"] for e in run.events("trace_not_judged")],
                         ["delayed_delivery", "delayed_delivery"])
        self.assertIsNone(run.hub.light_on)  # automation cannot act on intermediate OFF
        self.assertEqual(run.hub.snapshot()["llm_calls_total"], 0)
        with contextlib.closing(sqlite3.connect(run.db)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM raw_receipts").fetchone()[0], 2)
        run.clock.advance(2.1)
        run.hub.tick()
        self.assertIs(run.hub.light_on, True)  # final buffered state, after the burst
        fresh = run.room.light.apply("beta", "OFF")
        run.hub.on_trace(fresh, TraceTransport.MQTT)
        self.assertEqual(run.events("trace")[-1].data["replay"], False)
        self.assertEqual(run.decisions(), ["Go"])

    def test_unverified_source_blocks_the_pause_in_live_mode(self) -> None:
        run = DemoRun(ai=False, llm=False)
        self.addCleanup(run.close)
        run.hub.config = HubConfig(run_mode=RunMode.LIVE,
                                   source_attribution=SourceAttribution.UNVERIFIED)
        simulate.run_demo(run.room)
        self.assertEqual(run.events("a_paused"), [])
        blocked = [e.data["safety_blocked"] for e in run.events("decision")
                   if e.data["decision"] == "No-Go"]
        self.assertTrue(all("source_unverified" in reasons for reasons in blocked))
        self.assertTrue(all(e.data["source_evidence"] == "device_claim_only"
                            for e in run.events("trace")))

    def test_decisions_hold_actions_and_markers_are_persisted(self) -> None:
        run = self.run_demo(ai=True, llm=True)
        with contextlib.closing(sqlite3.connect(run.db)) as db:
            def count(sql: str) -> int:
                return db.execute(sql).fetchone()[0]

            decisions = len(run.decisions())
            self.assertEqual(count("SELECT COUNT(*) FROM gate_decisions"), decisions)
            self.assertEqual(count("SELECT COUNT(*) FROM inference_results"), decisions)
            self.assertEqual(count("SELECT COUNT(*) FROM episodes"), 4)  # boot + scenes A/B/C
            self.assertEqual(count("SELECT COUNT(*) FROM episodes WHERE ended_at_utc IS NULL"), 1)
            self.assertEqual(count("SELECT COUNT(*) FROM hold_requests"), 1)
            self.assertEqual(count("SELECT COUNT(*) FROM hold_allowed_actions"), 3)
            self.assertEqual(
                db.execute("SELECT resolution_status, action_text, applied FROM hold_responses").fetchall(),
                [("accepted", "wait", 1)],
            )
            self.assertEqual(count(
                "SELECT COUNT(*) FROM automation_actions WHERE action_kind='pause_next_generation'"), 2)
            self.assertEqual(count(
                "SELECT COUNT(*) FROM automation_actions WHERE action_kind='release_pause'"), 1)
            self.assertEqual(
                sorted(r[0] for r in db.execute("SELECT marker_kind FROM operation_markers")),
                ["manual_a_release", "scene_reset", "scene_reset", "scene_reset"],
            )
            no_go = db.execute(
                "SELECT COUNT(*) FROM gate_decisions WHERE decision_label='No-Go' "
                "AND source_binding_id IS NOT NULL").fetchone()[0]
            self.assertEqual(no_go, 3)

    def test_online_feature_bytes_are_stored_even_with_ai_off(self) -> None:
        for ai in (True, False):
            run = self.run_demo(ai=ai, llm=False)
            with contextlib.closing(sqlite3.connect(run.db)) as db:
                rows = db.execute("SELECT feature_spec, length(features), history_len "
                                  "FROM feature_vectors").fetchall()
                markers_before_receipts = db.execute(
                    "SELECT COUNT(*) FROM raw_receipts WHERE received_at_utc < "
                    "(SELECT MIN(started_at_utc) FROM episodes)").fetchone()[0]
            self.assertEqual(len(rows), len(run.decisions()))
            self.assertTrue(all(spec == 1 and n == 68 and h >= 1 for spec, n, h in rows))
            # Receipts use the hub clock, so they order correctly against markers.
            self.assertEqual(markers_before_receipts, 0)

    def test_pause_expiry_is_journaled_and_routine_audit_stays_bounded(self) -> None:
        run = self.run_demo(ai=False, llm=False)
        self.assertEqual(run.events("a_pause_expired"), [])
        run.room.run_for(61.0)
        self.assertEqual(len(run.events("a_pause_expired")), 1)
        self.assertEqual(run.room.a.routine.drain_events(), [])  # hub drains every tick

    def test_live_mode_refuses_mock_source(self) -> None:
        with self.assertRaises(ValueError):
            HubConfig(run_mode=RunMode.LIVE, source_attribution=SourceAttribution.MOCK)

    def test_every_mock_event_is_labelled_mock(self) -> None:
        run = self.run_demo(ai=True, llm=True)
        self.assertEqual({e.mode for e in run.hub.events}, {"mock"})

    def test_cli_smoke(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(simulate.main(["--no-ai"]), 0)
        self.assertIn("MOCK RUN", out.getvalue())


if __name__ == "__main__":
    unittest.main()
