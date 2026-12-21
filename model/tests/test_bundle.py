from collections import Counter
import copy
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from traceprep.bundle import validate_bundle, write_bundle
from traceprep.generate import generate_episodes
from traceprep.labels import LabelPolicy

ROOT = Path(__file__).resolve().parents[1]


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name) / "dataset"
        self.episodes = generate_episodes(123, 10)

    def write(self, out=None):
        return write_bundle(out or self.out, self.episodes, LabelPolicy(),
                            {"seed": 123, "per_family": 10})

    def test_exports_are_complete_and_validated(self):
        result = self.write()
        self.assertTrue((self.out / "manifest.json").is_file())
        self.assertEqual(result["counts"]["episodes"], 120)
        self.assertEqual(validate_bundle(self.out)["counts"], result["counts"])
        rows = [json.loads(line) for line in (self.out / "episodes.jsonl").read_text().splitlines()]
        self.assertEqual(rows, self.episodes)
        with (self.out / "events.csv").open(encoding="utf-8-sig", newline="") as f:
            csv_events = list(csv.DictReader(f))
        self.assertEqual(len(csv_events), sum(len(e["events"]) for e in self.episodes))
        all_samples = []
        for split in ("train", "validation", "test"):
            all_samples.extend(json.loads(line) for line in (self.out / f"{split}.jsonl").read_text().splitlines())
        self.assertEqual(len(all_samples), len(csv_events))
        self.assertEqual(set(Counter(s["target"]["value"] for s in all_samples)), {0, 1, None})

    def test_same_configuration_produces_identical_bytes(self):
        self.write()
        other = Path(self.temp.name) / "repeat"
        self.write(other)
        self.assertTrue(list(self.out.glob("*")))
        self.assertEqual({p.name: p.read_bytes() for p in self.out.iterdir()},
                         {p.name: p.read_bytes() for p in other.iterdir()})

    def test_existing_output_is_never_overwritten(self):
        self.out.mkdir()
        marker = self.out / "keep.txt"
        marker.write_text("user data")
        with self.assertRaises(FileExistsError):
            self.write()
        self.assertEqual(marker.read_text(), "user data")
        self.assertEqual(list(self.out.iterdir()), [marker])

    def test_missing_bundle_rejected(self):
        with self.assertRaises((ValueError, OSError)):
            validate_bundle(self.out)

    def test_invalid_raw_and_cross_split_group_rejected_before_writing(self):
        bad = copy.deepcopy(self.episodes)
        bad[0]["events"][1]["seq"] = 1
        with self.assertRaises(ValueError):
            write_bundle(self.out, bad, LabelPolicy(), {})
        self.assertFalse(self.out.exists())
        bad = copy.deepcopy(self.episodes)
        pair = [e for e in bad if e["scenario_family"] == "opposing_pair"][:2]
        pair[1]["split"] = "test" if pair[0]["split"] != "test" else "train"
        with self.assertRaises(ValueError):
            write_bundle(self.out, bad, LabelPolicy(), {})
        self.assertFalse(self.out.exists())

    def test_duplicate_episode_rejected(self):
        with self.assertRaises(ValueError):
            write_bundle(self.out, self.episodes + [self.episodes[0]], LabelPolicy(), {})

    def test_changed_artifact_rejected_by_hash(self):
        self.write()
        self.assertTrue((self.out / "train.jsonl").is_file())
        with (self.out / "train.jsonl").open("ab") as f:
            f.write(b'{}\n')
        with self.assertRaisesRegex(ValueError, "hash"):
            validate_bundle(self.out)

    def test_future_input_leakage_rejected_even_with_updated_hash(self):
        self.write()
        manifest_path = self.out / "manifest.json"
        self.assertTrue(manifest_path.is_file())
        manifest = json.loads(manifest_path.read_text())
        path = self.out / "train.jsonl"
        rows = path.read_text().splitlines()
        row = json.loads(rows[0])
        row["input"][0]["scenario_family"] = "future_leak"
        rows[0] = json.dumps(row)
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        manifest["artifacts"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "derived"):
            validate_bundle(self.out)

    def test_cli_generate_and_validate_and_bad_count(self):
        proc = subprocess.run([sys.executable, "-m", "traceprep", "generate", "--out", str(self.out),
                               "--seed", "321", "--per-family", "10"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = subprocess.run([sys.executable, "-m", "traceprep", "validate", str(self.out)],
                              cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["valid"])
        proc = subprocess.run([sys.executable, "-m", "traceprep", "generate", "--out", str(self.out),
                               "--per-family", "1"], cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("per-family", proc.stderr)


if __name__ == "__main__":
    unittest.main()
