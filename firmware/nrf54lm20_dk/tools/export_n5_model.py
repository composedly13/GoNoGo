"""Export the selected local PC MLP into a C header for an experimental DK build."""

import argparse
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = ROOT.parents[1] / "model/artifacts/pc_handoff68_n5_draft_v2/mlp8.json"
F32_MIN_NORMAL = 1.1754943508222875e-38


def c_float(value):
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("model contains a non-finite parameter")
    # Flush values that cannot be represented as normal float32. These are
    # training noise at roughly 1e-50 and otherwise trigger -Wliteral-range.
    if abs(float(value)) < F32_MIN_NORMAL:
        value = 0.0
    text = format(float(value), ".9g")
    if "." not in text and "e" not in text.lower():
        text += ".0"
    return text + "f"


def array_1d(name, values):
    return f"static const float {name}[{len(values)}] = {{\n    " + ", ".join(
        c_float(value) for value in values
    ) + "\n};\n"


def render(model_path):
    raw = model_path.read_bytes()
    model = json.loads(raw.decode("utf-8"))
    if (model.get("schema") != "pc-handoff68-draft-model-v1" or
            model.get("engine") != "pc_numpy_only" or model.get("kind") != "mlp8" or
            model.get("board_ready") is not False):
        raise ValueError("expected the selected PC-only handoff68 mlp8 draft")
    if model.get("feature_spec", {}).get("n") != 68:
        raise ValueError("model must have 68 inputs")
    normalizer, params = model["normalizer"], model["params"]
    mean, std = normalizer["mean"], normalizer["scale"]
    w1, b1, w2, b2 = params["w1"], params["b1"], params["w2"], params["b2"]
    if not (len(mean) == len(std) == 68 and len(w1) == 68 and
            all(len(row) == 8 for row in w1) and
            len(b1) == len(w2) == 8 and len(b2) == 1 and
            all(float(value) > 0 for value in std)):
        raise ValueError("model parameter shapes or normalization values are invalid")

    digest = hashlib.sha256(raw).hexdigest()
    lines = [
        "/* Generated from pc_handoff68_n5_draft_v2/mlp8.json. Do not edit by hand. */",
        f'/* SHA256: {digest} */',
        "#ifndef GNG_N5_MODEL_WEIGHTS_H",
        "#define GNG_N5_MODEL_WEIGHTS_H",
        "",
        "#define N5_MLP8_MODEL_SHA256 \"" + digest + "\"",
        "",
        array_1d("n5_mean", mean),
        array_1d("n5_std", std),
        "static const float n5_w1[68][8] = {",
    ]
    lines.extend("    {" + ", ".join(c_float(v) for v in row) + "}," for row in w1)
    lines.extend(["};", array_1d("n5_b1", b1), array_1d("n5_w2", w2), array_1d("n5_b2", b2),
                  "#endif", ""])
    return "\n".join(lines), digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--out", type=Path, default=ROOT / "src/n5_model_weights.h")
    args = parser.parse_args()
    text, digest = render(args.model)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(json.dumps({"output": str(args.out), "model_sha256": digest,
                      "parameter_count": 561, "engine": "experimental_c_cpu"}, indent=2))


if __name__ == "__main__":
    main()
