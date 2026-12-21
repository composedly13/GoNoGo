from collections import Counter, defaultdict
import unittest

from traceprep.generate import FAMILIES, demo_examples, generate_episodes
from traceprep.labels import LabelPolicy, make_sample
from traceprep.schema import validate_episode


class GenerationTests(unittest.TestCase):
    def test_reproducible_seed_and_varied_outputs(self):
        first = generate_episodes(123, 10)
        self.assertTrue(first)
        self.assertEqual(first, generate_episodes(123, 10))
        self.assertNotEqual(first, generate_episodes(124, 10))

    def test_schema_and_group_split_counts(self):
        episodes = generate_episodes(123, 10)
        self.assertEqual(len(episodes), 120)
        self.assertEqual(set(e["scenario_family"] for e in episodes), set(FAMILIES))
        by_group = defaultdict(set)
        for ep in episodes:
            self.assertEqual(validate_episode(ep), [], ep)
            by_group[ep["group_id"]].add(ep["split"])
        self.assertEqual(len(by_group), 100)
        self.assertTrue(all(len(splits) == 1 for splits in by_group.values()))
        self.assertEqual(Counter(e["split"] for e in episodes),
                         {"train": 96, "validation": 12, "test": 12})

    def test_same_prefix_can_have_opposite_future_labels_without_leakage(self):
        groups = defaultdict(list)
        for ep in generate_episodes(123, 10):
            if ep["scenario_family"] in ("opposing_pair", "delayed_opposing_pair"):
                groups[ep["group_id"]].append(ep)
        self.assertEqual(len(groups), 20)
        for pair in groups.values():
            self.assertEqual(len(pair), 2)
            a, b = [make_sample(ep, 2, LabelPolicy()) for ep in pair]
            self.assertEqual(a["input"], b["input"])
            self.assertEqual({a["target"]["value"], b["target"]["value"]}, {0, 1})

    def test_demo_preserves_long_gap_and_original_timestamps(self):
        examples = demo_examples()
        self.assertEqual(len(examples), 3)
        for ep in examples:
            self.assertEqual(validate_episode(ep), [])
        hold = next(ep for ep in examples if ep["scenario_family"] == "demo_delayed_loop_unmitigated")
        self.assertEqual([e["mono_ms"] for e in hold["events"][:5]],
                         [0, 1500, 40000, 41500, 43000])
        self.assertEqual(hold["events"][2]["mono_ms"] - hold["events"][1]["mono_ms"], 38500)
        self.assertEqual(make_sample(hold, 2, LabelPolicy())["target"]["value"], 1)

    def test_invalid_count_and_seed_rejected(self):
        for seed, count in [(1, 0), (1, 9), (1, 11), (True, 10)]:
            with self.subTest(seed=seed, count=count), self.assertRaises(ValueError):
                generate_episodes(seed, count)


if __name__ == "__main__":
    unittest.main()
