import copy
import unittest

from traceprep.labels import LabelPolicy, label_at, make_sample
from traceprep.schema import validate_episode
from support import episode

LOOP = [(0, "LOCAL", "OFF"), (1500, "X", "ON"), (3000, "Y", "OFF"),
        (4500, "X", "ON"), (6000, "Y", "OFF")]


class LabelTests(unittest.TestCase):
    def test_future_cross_controller_cycle(self):
        self.assertEqual(label_at(episode(LOOP), 2, LabelPolicy())["value"], 1)

    def test_isolated_opposition_is_not_future_repetition(self):
        self.assertEqual(label_at(episode(LOOP[:3]), 2, LabelPolicy())["value"], 0)

    def test_no_op_commands_do_not_count_as_state_reversals(self):
        rows = [(0, "LOCAL", "OFF"), (1000, "X", "ON"),
                (2000, "Y", "ON"), (3000, "X", "ON")]
        self.assertEqual(label_at(episode(rows), 1, LabelPolicy())["value"], 0)

    def test_single_controller_and_manual_toggles_are_not_cross_controller(self):
        for source in ("X", "LOCAL"):
            rows = [(0, "LOCAL", "OFF"), (1000, source, "ON"),
                    (2000, source, "OFF"), (3000, source, "ON")]
            with self.subTest(source=source):
                self.assertEqual(label_at(episode(rows), 1, LabelPolicy())["value"], 0)

    def test_gap_and_horizon_boundaries(self):
        ep = episode([(0, "LOCAL", "OFF"), (1000, "X", "ON"),
                      (3500, "Y", "OFF"), (6000, "X", "ON")])
        self.assertEqual(label_at(ep, 1, LabelPolicy(5000, 2500))["value"], 1)
        self.assertEqual(label_at(ep, 1, LabelPolicy(4999, 2500))["value"], 0)
        self.assertEqual(label_at(ep, 1, LabelPolicy(5000, 2499))["value"], 0)

    def test_truncated_future_is_unknown_not_negative(self):
        self.assertEqual(label_at(episode(LOOP[:3], until=4000), 2, LabelPolicy()),
                         {"value": None, "reason": "incomplete_future"})

    def test_pause_before_completion_is_unknown(self):
        self.assertEqual(label_at(episode(LOOP[:3], intervention=3500), 2, LabelPolicy()),
                         {"value": None, "reason": "intervention"})

    def test_anchor_after_pause_is_unknown(self):
        self.assertEqual(label_at(episode(LOOP, intervention=3000), 2, LabelPolicy()),
                         {"value": None, "reason": "after_intervention"})

    def test_repeat_already_observed_before_pause_remains_positive(self):
        self.assertEqual(label_at(episode(LOOP, intervention=6500), 2, LabelPolicy())["value"], 1)

    def test_unknown_source_prevents_negative_label(self):
        self.assertEqual(label_at(episode([(0, "UNKNOWN", "OFF")]), 0, LabelPolicy()),
                         {"value": None, "reason": "unknown_source"})

    def test_local_event_breaks_automatic_cycle(self):
        ep = episode([(0, "LOCAL", "OFF"), (1000, "X", "ON"),
                      (2000, "LOCAL", "OFF"), (3000, "Y", "ON")])
        self.assertEqual(label_at(ep, 1, LabelPolicy())["value"], 0)

    def test_node_and_fabric_both_identify_source(self):
        ep = episode(LOOP)
        # Same node number in distinct fabrics is already used by LOOP.
        self.assertEqual(label_at(ep, 2, LabelPolicy())["value"], 1)
        for event in ep["events"]:
            if event["source_kind"] == "CASE_UNICAST":
                event["peer_node_id"] = event["fabric_context"][-1]
                event["fabric_context"] = "sim-shared-fabric"
        self.assertEqual(label_at(ep, 2, LabelPolicy())["value"], 1)
        for event in ep["events"]:
            if event["source_kind"] == "CASE_UNICAST":
                event["peer_node_id"] = "same-node"
        self.assertEqual(label_at(ep, 2, LabelPolicy())["value"], 0)

    def test_sample_contains_only_past_trace_allowlist(self):
        ep = episode(LOOP)
        sample = make_sample(ep, 2, LabelPolicy())
        self.assertEqual(len(sample["input"]), 3)
        allowed = {"source_kind", "fabric_context", "peer_node_id", "command",
                   "state_before", "state_after", "age_ms"}
        self.assertEqual(set(sample["input"][0]), allowed)
        self.assertEqual([e["age_ms"] for e in sample["input"]], [3000, 1500, 0])
        other = episode(LOOP[:3])
        other["scenario_family"] = "different_hidden_scenario"
        other_sample = make_sample(other, 2, LabelPolicy())
        self.assertEqual(sample["input"], other_sample["input"])
        self.assertNotEqual(sample["target"]["value"], other_sample["target"]["value"])

    def test_policy_rejects_invalid_intervals(self):
        for horizon, gap in [(0, 2500), (6000, -1), (True, 2500), (6000, 1.5)]:
            with self.subTest(horizon=horizon, gap=gap), self.assertRaises(ValueError):
                LabelPolicy(horizon, gap)


class SchemaTests(unittest.TestCase):
    def test_valid_trace(self):
        self.assertEqual(validate_episode(episode(LOOP)), [])

    def test_rejects_broken_sequence_time_state_and_boot(self):
        mutations = [("seq", 1), ("seq", 3), ("mono_ms", 0),
                     ("state_before", True), ("state_after", False),
                     ("state_after", 1), ("boot_id", "another-boot"),
                     ("command", "TOGGLE"), ("fabric_context", None)]
        for field, value in mutations:
            ep = episode(LOOP)
            ep["events"][1][field] = value
            with self.subTest(field=field, value=value):
                self.assertTrue(validate_episode(ep))

    def test_rejects_missing_unknown_fields_and_non_synthetic_origin(self):
        for mutate in (
            lambda ep: ep.pop("observed_until_ms"),
            lambda ep: ep.update(origin="recorded"),
            lambda ep: ep.update(observed_until_ms=1000),
            lambda ep: ep.update(intervention_ms=-1),
            lambda ep: ep["events"][0].update(lux=12),
            lambda ep: ep["events"][0].update(fabric_context="pretend-case"),
            lambda ep: ep.update(events=[]),
        ):
            ep = copy.deepcopy(episode(LOOP))
            mutate(ep)
            self.assertTrue(validate_episode(ep), ep)


if __name__ == "__main__":
    unittest.main()
