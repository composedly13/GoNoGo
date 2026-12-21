import json
from pathlib import Path
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from axon_model_export import (
    fold_first_dense_normalization,
    load_split_q,
    load_training_q,
    probability_from_logit,
)


class AxonExportTests(unittest.TestCase):
    def test_folded_dense_layer_matches_original_normalization(self):
        mean = [0.2, 0.6, 0.1]
        scale = [0.4, 0.5, 0.25]
        weights = [[0.7, -0.2], [-0.4, 0.3], [0.1, 0.8]]
        bias = [0.05, -0.1]
        folded_weights, folded_bias = fold_first_dense_normalization(
            mean, scale, weights, bias
        )

        for q in ([0, 20, 127], [127, 64, 3], [12, 12, 12]):
            original = [
                (sum(((q[i] / 127.0 - mean[i]) / scale[i]) * weights[i][j]
                     for i in range(3)) + bias[j])
                for j in range(2)
            ]
            folded = [
                sum(q[i] * folded_weights[i][j] for i in range(3))
                + folded_bias[j]
                for j in range(2)
            ]
            for actual, expected in zip(folded, original):
                self.assertAlmostEqual(actual, expected, places=12)

    def test_calibration_loader_uses_only_training_vectors(self):
        records = [
            {"split": "train", "q": [0] * 68},
            {"split": "validation", "q": [1] * 68},
            {"split": "test", "q": [2] * 68},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "samples.jsonl"
            source.write_text("\n".join(json.dumps(x) for x in records), encoding="utf-8")
            vectors = load_training_q(source)

        self.assertEqual(vectors, [[0] * 68])

    def test_split_loader_selects_only_the_requested_holdout(self):
        records = [
            {"split": "train", "q": [0] * 68},
            {"split": "validation", "q": [1] * 68},
            {"split": "test", "q": [2] * 68},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "samples.jsonl"
            source.write_text("\n".join(json.dumps(x) for x in records), encoding="utf-8")
            vectors = load_split_q(source, "test")

        self.assertEqual(vectors, [[2] * 68])

    def test_logit_sigmoid_is_stable_at_extreme_values(self):
        self.assertEqual(probability_from_logit(0.0), 0.5)
        self.assertLess(probability_from_logit(-1000.0), 1e-20)
        self.assertGreater(probability_from_logit(1000.0), 1.0 - 1e-7)


if __name__ == "__main__":
    unittest.main()
