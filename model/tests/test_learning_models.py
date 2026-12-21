import copy
import json
import unittest

import numpy as np
from learning.models import _loss_grad, fit_model, fit_normalizer, predict, validate_model
from learning.metrics import evaluate, select_threshold


def toy():
    x = np.zeros((4, 18))
    x[:, :2] = [[0, 0], [0, 1], [1, 0], [1, 1]]
    return x, np.array([0., 1., 1., 0.])


class NumericTests(unittest.TestCase):
    def test_metrics_literal_confusion_and_auc(self):
        result = evaluate([0, 0, 1, 1], [.1, .4, .35, .8], .5)
        self.assertEqual(result.get("confusion"), {"tp": 1, "fp": 0, "tn": 2, "fn": 1})
        self.assertAlmostEqual(result["accuracy"], .75)
        self.assertAlmostEqual(result["balanced_accuracy"], .75)
        self.assertAlmostEqual(result["precision"], 1)
        self.assertAlmostEqual(result["recall"], .5)
        self.assertAlmostEqual(result["fpr"], 0)
        self.assertAlmostEqual(result["f1"], 2/3)
        self.assertAlmostEqual(result["brier"], .158125)
        self.assertAlmostEqual(result["roc_auc"], .75)

    def test_tied_auc_and_undefined_class_metrics(self):
        result = evaluate([0, 1, 0, 1], [.5] * 4)
        self.assertEqual(result.get("roc_auc"), .5)
        result = evaluate([0, 0], [0, 0])
        self.assertIsNone(result["roc_auc"])
        self.assertIsNone(result["recall"])
        self.assertIsNone(result["precision"])
        self.assertIsNone(result["balanced_accuracy"])

    def test_threshold_uses_validation_balanced_accuracy(self):
        threshold = select_threshold([0, 0, 1, 1], [.1, .2, .3, .4])
        self.assertGreater(threshold, .2)
        self.assertLessEqual(threshold, .3)
        with self.assertRaises(ValueError):
            select_threshold([0, 0], [.2, .3])

    def test_bad_metric_arrays_are_rejected(self):
        for y, p in [([], []), ([0], []), ([None], [.5]), ([1], [float("nan")]), ([0], [1.2])]:
            with self.subTest(y=y, p=p), self.assertRaises(ValueError):
                evaluate(y, p)

    def test_normalizer_uses_only_supplied_training_rows(self):
        x = np.zeros((2, 18))
        x[:, 0] = [1, 3]
        normalizer = fit_normalizer(x)
        self.assertEqual(normalizer["mean"][0], 2)
        self.assertEqual(normalizer["scale"][0], 1)
        self.assertTrue(all(s == 1 for s in normalizer["scale"][1:]))

    def test_gradients_match_independent_finite_differences(self):
        rng = np.random.default_rng(123)
        x = rng.normal(size=(5, 18))
        y = np.array([0., 1., 0., 1., 1.])
        for kind in ("logistic", "mlp"):
            if kind == "logistic":
                params = {"w": rng.normal(size=18), "b": np.array([.1])}
            else:
                params = {"w1": rng.normal(size=(18, 8)), "b1": rng.normal(size=8),
                          "w2": rng.normal(size=8), "b2": np.array([.1])}
            loss, grads = _loss_grad(kind, params, x, y, .001)
            self.assertGreater(loss, 0)
            for key in params:
                indices = list(np.ndindex(params[key].shape))[:3]
                for index in indices:
                    value = params[key][index]
                    params[key][index] = value + 1e-6
                    plus, _ = _loss_grad(kind, params, x, y, .001)
                    params[key][index] = value - 1e-6
                    minus, _ = _loss_grad(kind, params, x, y, .001)
                    params[key][index] = value
                    self.assertAlmostEqual(grads[key][index], (plus-minus)/2e-6, places=5)

    def test_mlp_learns_nonlinear_toy_and_round_trips(self):
        x, y = toy()
        model, history = fit_model("mlp", x, y, x, y, seed=12, epochs=200)
        self.assertTrue(history)
        p = predict(model, x)
        np.testing.assert_array_equal(p >= .5, y)
        self.assertLess(evaluate(y, p)["log_loss"], .15)
        np.testing.assert_allclose(predict(json.loads(json.dumps(model)), x), p, rtol=0, atol=0)

    def test_logistic_learns_and_seed_is_reproducible(self):
        x, _ = toy()
        y = np.array([0., 0., 1., 1.])
        model, first = fit_model("logistic", x, y, x, y, seed=42, epochs=80)
        again, second = fit_model("logistic", x, y, x, y, seed=42, epochs=80)
        self.assertTrue(first)
        self.assertEqual(model, again)
        self.assertEqual(first, second)
        np.testing.assert_array_equal(predict(model, x) >= .5, y)

    def test_model_invalid_values_and_shapes_are_rejected(self):
        x, y = toy()
        model, _ = fit_model("mlp", x, y, x, y, epochs=2)
        self.assertIn("normalizer", model)
        for modify in (
            lambda m: m["normalizer"]["scale"].__setitem__(0, 0),
            lambda m: m["params"]["w2"].__setitem__(0, float("nan")),
            lambda m: m["params"].update(w1=[]),
            lambda m: m.update(feature_spec={"version": "wrong"}),
            lambda m: m.update(threshold=1.5),
        ):
            broken = copy.deepcopy(model)
            modify(broken)
            with self.assertRaises(ValueError):
                validate_model(broken)

    def test_bad_training_input_rejected(self):
        x, y = toy()
        for train_x, train_y in [(x[:, :2], y), (x, [0, 0, 0, 0]), (x, [0, None, 1, 0])]:
            with self.assertRaises(ValueError):
                fit_model("mlp", train_x, train_y, x, y, epochs=2)


if __name__ == "__main__":
    unittest.main()
