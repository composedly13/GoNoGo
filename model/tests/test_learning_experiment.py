import copy
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from learning.experiment import replay, train_experiment
from traceprep.bundle import write_bundle
from traceprep.generate import demo_examples, generate_episodes
from traceprep.labels import LabelPolicy

ROOT = Path(__file__).resolve().parents[1]


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data, self.out = self.root / "data", self.root / "result"
        self.episodes = generate_episodes(12, 10)
        self.manifest = write_bundle(self.data, self.episodes, LabelPolicy(), {"seed": 12})

    def run_experiment(self, data=None, out=None):
        return train_experiment(data or self.data, out or self.out, seed=42, epochs=3)

    def test_training_outputs_and_unknown_exclusion(self):
        result = self.run_experiment()
        self.assertIn("methods", result)
        self.assertEqual(set(result["methods"]), {"train_prior", "rule", "logistic", "mlp"})
        for split in ("train", "validation", "test"):
            expected = self.manifest["counts"]["splits"][split]
            self.assertEqual(result["splits"][split]["known"], expected["positive"] + expected["negative"])
            self.assertEqual(result["splits"][split]["excluded_unknown"], expected["unknown"])
        with (self.out / "test_predictions.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), self.manifest["counts"]["splits"]["test"]["samples"])
        self.assertTrue(any(row["target"] == "" for row in rows))
        manifest = json.loads((self.out / "manifest.json").read_text())
        for name, digest in manifest["artifacts"].items():
            self.assertEqual(hashlib.sha256((self.out / name).read_bytes()).hexdigest(), digest)

    def test_changed_test_set_never_changes_fitted_models_or_thresholds(self):
        first = self.run_experiment()
        self.assertIn("selected_model", first)
        altered = copy.deepcopy(self.episodes)
        for ep in altered:
            if ep["split"] == "test":
                ep["events"] = ep["events"][:2]
                ep["intervention_ms"] = None
                ep["observed_until_ms"] = ep["events"][-1]["mono_ms"] + 20000
        other_data, other_out = self.root / "other_data", self.root / "other_out"
        write_bundle(other_data, altered, LabelPolicy(), {})
        second = self.run_experiment(other_data, other_out)
        self.assertEqual(first["selected_model"], second["selected_model"])
        for kind in ("logistic", "mlp"):
            a = json.loads((self.out / f"model_{kind}.json").read_text())
            b = json.loads((other_out / f"model_{kind}.json").read_text())
            for field in ("params", "normalizer", "threshold", "training"):
                self.assertEqual(a[field], b[field])

    def test_saved_model_replays_all_demo_events(self):
        self.run_experiment()
        self.assertTrue((self.out / "model_mlp.json").is_file())
        demo = self.root / "demo"
        write_bundle(demo, demo_examples(), LabelPolicy(), {})
        output = self.root / "demo_predictions.csv"
        self.assertEqual(replay(self.out / "model_mlp.json", demo, output), 12)
        with output.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 12)
        self.assertTrue(all(0 <= float(row["p_repeat"]) <= 1 for row in rows))
        self.assertTrue(all(row["confidence"] == "" and row["execution"] == "PC" for row in rows))
        with self.assertRaises(FileExistsError):
            replay(self.out / "model_mlp.json", demo, output)

    def test_tampered_data_and_existing_output_rejected(self):
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            self.run_experiment()
        (self.data / "train.jsonl").write_text('{}\n')
        with self.assertRaises(ValueError):
            self.run_experiment(out=self.root / "not_created")
        self.assertFalse((self.root / "not_created").exists())

    def test_cli_train_then_replay(self):
        proc = subprocess.run([sys.executable, "-m", "learning", "train", "--data", str(self.data),
                               "--out", str(self.out), "--epochs", "2"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("selected_model", json.loads(proc.stdout))
        proc = subprocess.run([sys.executable, "-m", "learning", "replay", "--model", str(self.out / "model_mlp.json"),
                               "--data", str(self.data), "--out", str(self.root / "replay.csv")],
                              cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
