"""Score 68 features with the deployed int8 model, as the nRF54 board does.

    python model/examples/score_vector.py                       # scene B example input
    python model/examples/score_vector.py --features 0,0,...,16  # any 68 values in 0..127

The board runs the same TFLite file on its Axon NPU and applies the sigmoid on the CPU;
p_q is the byte it returns (p_repeat = p_q / 255). Needs ai-edge-litert (or tensorflow).
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "firmware/nrf54lm20_dk/axon_n5/n5_handoff68_int8.tflite"
SCENE_B = ROOT / "docs/handoff/examples/nrf54-features-scene-b.json"
THRESHOLD = 0.22559844810877322  # chosen on the validation split; not the hub's decision rule


def load_interpreter(path: Path):
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:  # pragma: no cover
        from tensorflow.lite import Interpreter  # type: ignore
    interpreter = Interpreter(model_path=str(path))
    interpreter.allocate_tensors()
    return interpreter


def score(interpreter, features: list[int]) -> tuple[float, int]:
    if len(features) != 68 or not all(0 <= v <= 127 for v in features):
        raise ValueError("expected 68 integers in 0..127")
    inp, out = interpreter.get_input_details()[0], interpreter.get_output_details()[0]
    (s_in, z_in), (s_out, z_out) = inp["quantization"], out["quantization"]
    x = np.rint(np.asarray(features, np.float32) / s_in + z_in).astype(np.int8).reshape(1, 68)
    interpreter.set_tensor(inp["index"], x)
    interpreter.invoke()
    logit = (int(interpreter.get_tensor(out["index"]).flatten()[0]) - z_out) * s_out
    p = 1.0 / (1.0 + math.exp(-logit))
    return p, math.floor(p * 255 + 0.5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--features", help="68 comma-separated integers (default: scene B example)")
    args = parser.parse_args()
    if args.features:
        features = [int(v) for v in args.features.split(",")]
    else:
        features = json.loads(SCENE_B.read_text(encoding="utf-8"))["features"]
    p, p_q = score(load_interpreter(MODEL), features)
    c_q = abs(2 * p_q - 255)
    print(f"p_repeat {p:.4f}   p_q {p_q}   c_q {c_q}   above validation threshold: {p >= THRESHOLD}")


if __name__ == "__main__":
    main()
