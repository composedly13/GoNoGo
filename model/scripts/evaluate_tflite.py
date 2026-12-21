"""Held-out metrics of the deployed int8 model (the last row of the README table).

    python scripts/evaluate_tflite.py --data data/handoff68_n5_draft_v2     # from model/

Scores the 947 test samples with the TFLite file on the board, checks every score against
test_split_goldens.jsonl, and reports accuracy, recall and false-alarm rate on the 762 samples
with a known label. Needs ai-edge-litert (or tensorflow).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))
from score_vector import MODEL, THRESHOLD, load_interpreter, score  # noqa: E402

GOLDENS = MODEL.parent / "test_split_goldens.jsonl"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, required=True, help="output of `handoff68 prepare`")
    args = parser.parse_args()
    samples = [json.loads(line) for line in open(args.data / "samples.jsonl", encoding="utf-8")]
    test = [s for s in samples if s["split"] == "test"]
    goldens = [json.loads(line) for line in open(GOLDENS, encoding="utf-8")]
    interpreter = load_interpreter(MODEL)
    tp = tn = fp = fn = max_delta = 0
    for sample, golden in zip(test, goldens, strict=True):
        p, p_q = score(interpreter, sample["q"])
        max_delta = max(max_delta, abs(p_q - golden["tflite_p_q"]))
        if sample["label"] is None:
            continue
        hit = p >= THRESHOLD
        tp += hit and sample["label"] == 1
        fp += hit and sample["label"] == 0
        fn += (not hit) and sample["label"] == 1
        tn += (not hit) and sample["label"] == 0
    n = tp + tn + fp + fn
    print(f"test samples {len(test)}, with a known label {n}; largest p_q difference to the goldens {max_delta}")
    print(f"accuracy {(tp + tn) / n:.4f}   repeats found {tp / (tp + fn):.4f}   false alarms {fp / (fp + tn):.4f}")
    print(f"confusion tp {tp} tn {tn} fp {fp} fn {fn}")
    return 0 if max_delta == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
