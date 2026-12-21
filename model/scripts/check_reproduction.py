"""Regenerate the training data, retrain, and compare with the shipped files.

    python scripts/check_reproduction.py            # from model/, about 30 s

1. The synthetic histories and the 68-feature set must match the archived SHA-256 byte for byte.
2. Retraining must give the 8-unit MLP again, with weights equal to mlp8.json within 1e-9, and that model
   must still be the best on validation. mlp8, mlp16 and mlp64 tie on validation (same confusion matrix), and
   the larger MLPs round differently on different CPUs, so one of them can come out one sample ahead and be
   selected. The check therefore accepts mlp8 when no candidate beats it by more than one validation sample.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = ROOT / "artifacts/pc_handoff68_n5_draft_v2"

SYNTHETIC = {
    "episodes.jsonl": "9e00acc36631be9bba917ef334691cfc60295a3961d5afa69352960d5e061958",
    "events.csv": "c47a3d7cde1a637eefb3af633bbd7c2fb4a0dd8a08707dbfdf524ea4d48ff7eb",
    "labels.csv": "64c61d25559f078b72aefb42384dac93859f1fcaee9094b7611cce2de20ba19f",
    "train.jsonl": "2300d20692983a8fd589844dd21919e31e11b99e815ba58db02b5796cb6cb3b8",
    "validation.jsonl": "9580463f8d91ac7f7fb42ffa081959d1f703028f243e6624feec54de449fac92",
    "test.jsonl": "2f5375f46d8a5fb4cfe11c0903632e978bd38e81103fd8ba53082eb713f425e0",
}
FEATURES = {
    "episodes.jsonl": "49df232a3dcc2842a540d2c526c74b96af4c8c5916096a915b3e3b15ab229328",
    "features_v1.csv": "214bb1cb948ae17618f16462d4316f01106fe271ba605b871804e3ddbc251d37",
    "local_vectors.json": "586b6cce56b06741f5db7d517201de739b6e89cac47ff1e754ac78e178a24970",
    "samples.jsonl": "8a6d2a4f99069e80cdfe8ed849f2460b9d8a1b222e81a53ada3e880391959f65",
    "summary.json": "4605a35fcb7182893015befcb7f7d5091b10f791bf112a788c64cf8a6278c9d9",
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(*args: str) -> None:
    subprocess.run([sys.executable, "-m", *args], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)


def check_hashes(folder: Path, expected: dict[str, str]) -> bool:
    ok = True
    for name, digest in expected.items():
        same = sha256(folder / name) == digest
        ok &= same
        print(f"  {'same' if same else 'DIFFERENT':9s} {folder.name}/{name}")
    return ok


def best_within_one_sample(validation: dict) -> bool:
    """True when no candidate beats mlp8 on the first selection key, min(accuracy, repeat recall), by more than
    one validation sample. One sample moves recall by 1/(tp + fn), the largest step of the two."""
    def key(v):
        return min(v["accuracy"], v["recall"])
    c = validation["mlp8"]["confusion"]
    step = 1 / (c["tp"] + c["fn"])
    lead = max(key(v) for v in validation.values()) - key(validation["mlp8"])
    print(f"  best candidate leads mlp8 by {lead:.4f} (one sample = {step:.4f})")
    return lead <= step + 1e-12


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        run("traceprep", "generate", "--out", str(tmp / "synthetic_v1"), "--seed", "20261008", "--per-family", "100")
        run("handoff68", "prepare", "--source", str(tmp / "synthetic_v1"), "--out", str(tmp / "handoff68"))
        print("data")
        ok = check_hashes(tmp / "synthetic_v1", SYNTHETIC) & check_hashes(tmp / "handoff68", FEATURES)

        run("handoff68", "train", "--data", str(tmp / "handoff68"), "--out", str(tmp / "model"), "--seed", "20261009")
        selection = json.loads((tmp / "model/selection.json").read_text())
        selected = selection["selected"]
        new = json.loads((tmp / "model/mlp8.json").read_text())
        old = json.loads((SHIPPED / "mlp8.json").read_text())
        diff = max(float(np.max(np.abs(np.asarray(new[g][k]) - np.asarray(old[g][k]))))
                   for g, keys in (("params", ("w1", "b1", "w2", "b2")), ("normalizer", ("mean", "scale")))
                   for k in keys)
        print(f"model\n  selected {selected}; largest weight difference to mlp8.json {diff:.1e}")
        ok &= diff < 1e-9 and (selected == "mlp8" or best_within_one_sample(selection["validation"]))
    print("RESULT", "OK" if ok else "MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
