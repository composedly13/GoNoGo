import copy
import math
import unittest

from learning.features import extract, feature_spec, rule_score
from traceprep.labels import LabelPolicy, make_sample
from support import episode


def history(rows):
    ep = episode(rows, until=200000)
    return make_sample(ep, len(rows) - 1, LabelPolicy())["input"]


PREFIX = [(0, "LOCAL", "OFF"), (1500, "X", "ON"), (3000, "Y", "OFF")]


class FeatureTests(unittest.TestCase):
    def test_literal_features_for_two_opposing_commands(self):
        log = lambda x: math.log1p(x) / math.log1p(120000)
        expected = [3/32, log(3000), .5, 1/3, 0, 0, 1, .5, .5,
                    log(1500), log(1500), log(3000), 1, 1, 0, 1, 2/8, 1]
        values = extract(history(PREFIX))
        self.assertEqual(len(values), 18)
        for actual, wanted in zip(values, expected):
            self.assertAlmostEqual(actual, wanted)
        spec = feature_spec()
        self.assertEqual(len(spec["names"]), 18)
        self.assertFalse(spec["handoff_compatible"])

    def test_identity_renaming_never_changes_numeric_features(self):
        first = history(PREFIX)
        second = copy.deepcopy(first)
        for event in second:
            if event["source_kind"] == "CASE_UNICAST":
                event["fabric_context"] = "renamed:" + event["fabric_context"]
                event["peer_node_id"] = "node:" + event["peer_node_id"]
        self.assertNotEqual(first, second)
        self.assertEqual(extract(first), extract(second))

    def test_rule_requires_three_changes_not_two(self):
        self.assertEqual(rule_score(history(PREFIX)), 0)
        self.assertEqual(rule_score(history(PREFIX + [(4500, "X", "ON")])), 1)

    def test_noop_retransmission_keeps_state_count_but_not_new_reversal(self):
        rows = PREFIX + [(3500, "Y", "OFF")]
        values = extract(history(rows))
        self.assertAlmostEqual(values[5], .25)
        self.assertAlmostEqual(values[6], .75)
        self.assertEqual(rule_score(history(rows)), 0)

    def test_local_unknown_and_long_wait_break_rule(self):
        rows = PREFIX + [(4500, "X", "ON")]
        self.assertEqual(rule_score(history(rows)), 1)
        for source in ("LOCAL", "UNKNOWN"):
            self.assertEqual(rule_score(history(rows + [(4600, source, "ON")])), 0)
        self.assertEqual(rule_score(history(rows + [(7001, "X", "ON")])), 0)

    def test_long_gap_remains_visible_without_history_cut(self):
        rows = [(0, "LOCAL", "OFF"), (1500, "X", "ON"), (40000, "Y", "OFF")]
        values = extract(history(rows))
        self.assertAlmostEqual(values[9], math.log1p(38500) / math.log1p(120000))
        self.assertEqual(values[12], 1)
        self.assertEqual(values[17], 0)

    def test_invalid_or_leaking_history_is_rejected(self):
        first = history(PREFIX)
        variants = [[], {"input": first}]
        for change in (
            lambda h: h[0].update(scenario_family="answer"),
            lambda h: h[0].update(age_ms=-1),
            lambda h: h[-1].update(age_ms=1),
            lambda h: h[1].update(age_ms=3000),
            lambda h: h[1].update(state_before=True),
            lambda h: h[1].update(fabric_context=None),
            lambda h: h[1].update(state_after=1),
        ):
            altered = copy.deepcopy(first)
            change(altered)
            variants.append(altered)
        for invalid in variants:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                extract(invalid)


if __name__ == "__main__":
    unittest.main()
