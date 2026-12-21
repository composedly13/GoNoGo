"""R6 offline tests: Rule Gate and Safety Gate on synthetic scene timelines."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from gate import (  # noqa: E402
    Decision,
    HoldAction,
    RulePolicy,
    RuleReason,
    RunMode,
    SafetyContext,
    SafetyPolicy,
    SourceAttribution,
    check_pause,
    evaluate_rule,
)
from interaction_factory import Timeline  # noqa: E402
from trace.interaction import InteractionWindow  # noqa: E402

POLICY = RulePolicy()


def judge_all(timeline: Timeline) -> list[tuple[Decision, RuleReason]]:
    out = []
    for i in range(1, len(timeline.records) + 1):
        ev = evaluate_rule(timeline.records[:i], POLICY)
        out.append((ev.decision, ev.reason))
    return out


class RuleSceneTests(unittest.TestCase):
    def test_scene_a_local_then_a_on_is_go(self) -> None:
        t = Timeline()
        t.local(0.0)
        t.a(1.5)
        self.assertEqual(
            judge_all(t),
            [(Decision.GO, RuleReason.LOCAL_INPUT), (Decision.GO, RuleReason.NO_PRIOR_CASE)],
        )

    def test_scene_b_short_reversal_is_no_go(self) -> None:
        t = Timeline()
        t.local(0.0)
        t.a(1.5)
        t.b(3.0)
        decision, reason = judge_all(t)[-1]
        self.assertEqual((decision, reason), (Decision.NO_GO, RuleReason.SHORT_REVERSAL))
        ev = evaluate_rule(t.records, POLICY)
        self.assertAlmostEqual(ev.gap_s, 1.5)
        self.assertEqual(ev.previous_case.source_token, t.records[1].source_token)

    def test_scene_c_long_gap_holds_then_short_repeat_is_no_go(self) -> None:
        t = Timeline()
        t.local(0.0)
        t.a(1.5)
        t.b(40.0)
        t.a(41.5)
        t.b(43.0)
        decisions = [d for d, _ in judge_all(t)]
        self.assertEqual(
            decisions,
            [Decision.GO, Decision.GO, Decision.HOLD, Decision.NO_GO, Decision.NO_GO],
        )
        self.assertEqual(evaluate_rule(t.records, POLICY).reversal_chain, 2)

    def test_local_breaks_the_chain(self) -> None:
        t = Timeline()
        t.a(0.0, "ON")
        t.local(1.0, "OFF")
        t.b(1.5, "OFF")  # no state change after LOCAL OFF
        t.a(3.0, "ON")
        self.assertEqual(judge_all(t)[-1], (Decision.GO, RuleReason.NO_PRIOR_CASE))

    def test_same_source_same_direction_and_unchanged_state_are_go(self) -> None:
        t = Timeline()
        t.local(0.0)
        t.a(1.0, "ON")
        t.a(2.0, "OFF")
        self.assertEqual(judge_all(t)[-1][1], RuleReason.SAME_SOURCE)
        t2 = Timeline()
        t2.local(0.0)
        t2.a(1.0, "ON")
        t2.b(2.0, "ON")  # ON -> ON: no state change
        self.assertEqual(judge_all(t2)[-1][1], RuleReason.NO_STATE_CHANGE)

    def test_group_failed_and_stale_reversal_are_go(self) -> None:
        t = Timeline()
        t.local(0.0)
        t.a(1.0)
        t.group(2.0, "OFF")
        self.assertEqual(judge_all(t)[-1][1], RuleReason.GROUP_INPUT)
        t2 = Timeline()
        t2.local(0.0)
        t2.a(1.0)
        t2.b(2.0, result="FAILURE")
        self.assertEqual(judge_all(t2)[-1][1], RuleReason.FAILED_COMMAND)
        t3 = Timeline()
        t3.local(0.0)
        t3.a(1.0)
        t3.b(200.0)
        self.assertEqual(judge_all(t3)[-1][1], RuleReason.STALE_REVERSAL)

    def test_toggle_direction_follows_post_state(self) -> None:
        t = Timeline()
        t.local(0.0)
        t.a(1.0, "ON")
        t.b(2.0, "TOGGLE")  # ON -> OFF
        self.assertEqual(judge_all(t)[-1][0], Decision.NO_GO)

    def test_mixed_scopes_are_rejected(self) -> None:
        t, other = Timeline(), Timeline(boot="00000001")
        with self.assertRaises(ValueError):
            evaluate_rule([t.a(0.0), other.b(1.0)], POLICY)

    def test_policy_validates_windows(self) -> None:
        with self.assertRaises(ValueError):
            RulePolicy(short_reversal_s=10, hold_reversal_s=5)


class WindowTests(unittest.TestCase):
    def test_scene_reset_clears_history_and_boot_changes_scope(self) -> None:
        window = InteractionWindow()
        t = Timeline()
        window.append(t.local(0.0))
        history = window.append(t.a(1.0))
        self.assertEqual(len(history), 2)
        window.reset()
        self.assertEqual(len(window.append(t.b(2.0))), 1)
        rebooted = Timeline(boot="00000002")
        self.assertEqual(len(window.append(rebooted.a(0.0))), 1)

    def test_out_of_order_record_is_refused(self) -> None:
        window = InteractionWindow()
        t = Timeline()
        early = t.a(1.0)
        late = t.b(2.0)
        window.append(late)
        with self.assertRaises(ValueError):
            window.append(early)


def ctx(**overrides) -> SafetyContext:
    base = dict(
        decision=Decision.NO_GO,
        device_class="light",
        run_mode=RunMode.MOCK,
        source_attribution=SourceAttribution.MOCK,
        involved_aliases=frozenset({"A", "B"}),
        pausable_aliases=frozenset({"A"}),
        seconds_since_local=3.0,
    )
    base.update(overrides)
    return SafetyContext(**base)


ALLOW = SafetyPolicy(user_allows_auto_pause=True)


class SafetyGateTests(unittest.TestCase):
    def test_all_conditions_met_pauses_only_a(self) -> None:
        verdict = check_pause(ctx(), ALLOW)
        self.assertEqual(verdict.pause_targets, frozenset({"A"}))
        self.assertEqual(verdict.pause_s, 60.0)
        self.assertEqual(verdict.blocked_by, ())

    def test_each_missing_condition_blocks(self) -> None:
        cases = {
            "not_no_go": (ctx(decision=Decision.GO), ALLOW),
            "user_permission_off": (ctx(), SafetyPolicy()),
            "device_not_low_risk": (ctx(device_class="door_lock"), ALLOW),
            "no_recent_local": (ctx(seconds_since_local=None), ALLOW),
            "no_linked_automation": (ctx(involved_aliases=frozenset({"B"})), ALLOW),
            "source_unverified": (ctx(source_attribution=SourceAttribution.UNVERIFIED), ALLOW),
            "mock_source_in_live_mode": (ctx(run_mode=RunMode.LIVE), ALLOW),
        }
        for reason, (context, policy) in cases.items():
            with self.subTest(reason=reason):
                verdict = check_pause(context, policy)
                self.assertFalse(verdict.pause_allowed)
                self.assertIn(reason, verdict.blocked_by)

    def test_old_local_is_not_recent(self) -> None:
        self.assertIn("no_recent_local", check_pause(ctx(seconds_since_local=121.0), ALLOW).blocked_by)

    def test_p0_verified_source_works_in_live_mode(self) -> None:
        verdict = check_pause(
            ctx(run_mode=RunMode.LIVE, source_attribution=SourceAttribution.P0_VERIFIED), ALLOW
        )
        self.assertTrue(verdict.pause_allowed)

    def test_already_paused_needs_no_new_action(self) -> None:
        verdict = check_pause(ctx(already_paused=frozenset({"A"})), ALLOW)
        self.assertFalse(verdict.pause_allowed)
        self.assertEqual(verdict.blocked_by, ("already_paused",))

    def test_b_is_never_a_pause_target(self) -> None:
        verdict = check_pause(ctx(pausable_aliases=frozenset({"A"})), ALLOW)
        self.assertNotIn("B", verdict.pause_targets)

    def test_demo_hold_subset_excludes_pause(self) -> None:
        verdict = check_pause(ctx(decision=Decision.HOLD), ALLOW)
        self.assertEqual(
            verdict.hold_actions, frozenset({HoldAction.WAIT, HoldAction.NOTIFY, HoldAction.IGNORE})
        )
        self.assertFalse(verdict.pause_allowed)
        full = check_pause(ctx(decision=Decision.HOLD), SafetyPolicy(
            user_allows_auto_pause=True, demo_hold_scope=False))
        self.assertIn(HoldAction.PAUSE, full.hold_actions)


if __name__ == "__main__":
    unittest.main()
