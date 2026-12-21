"""Convert the selected 68-input PC MLP into an int8 TFLite model for Axon."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import tensorflow as tf


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = ROOT.parents[1] / "model/artifacts/pc_handoff68_n5_draft_v2/mlp8.json"
DEFAULT_SAMPLES = ROOT.parents[1] / "model/data/handoff68_n5_draft_v2/samples.jsonl"
DEFAULT_FEATURES = ROOT.parents[1] / "model/data/handoff68_n5_draft_v2/features_v1.csv"
DEFAULT_OUTPUT = ROOT / "axon_n5"
GOLDEN_ROWS = (0, 45, 321, 777)


def fold_first_dense_normalization(mean, scale, weights, bias):
    """Fold x_norm=(q/127-mean)/scale into a Dense layer that consumes q."""
    width = len(mean)
    if width == 0 or len(scale) != width or len(weights) != width:
        raise ValueError("normalizer and first Dense input dimensions must match")
    hidden_width = len(bias)
    if hidden_width == 0 or any(len(row) != hidden_width for row in weights):
        raise ValueError("first Dense weights and bias dimensions must match")
    if any(float(value) <= 0 for value in scale):
        raise ValueError("normalizer scales must be positive")

    folded_weights = [
        [float(weights[i][j]) / float(scale[i]) / 127.0 for j in range(hidden_width)]
        for i in range(width)
    ]
    folded_bias = [
        float(bias[j]) - sum(
            float(mean[i]) * float(weights[i][j]) / float(scale[i])
            for i in range(width)
        )
        for j in range(hidden_width)
    ]
    return folded_weights, folded_bias


def load_split_q(samples_path, split):
    """Read only one named split from the synthetic bundle."""
    if split not in {"train", "validation", "test"}:
        raise ValueError("split must be train, validation, or test")
    vectors = []
    with Path(samples_path).open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("split") != split:
                continue
            q = record.get("q")
            if not isinstance(q, list) or len(q) != 68:
                raise ValueError(f"line {line_number}: expected 68 quantized inputs")
            if any(type(value) is not int or not 0 <= value <= 127 for value in q):
                raise ValueError(f"line {line_number}: input values must be integers 0..127")
            vectors.append(q)
    if not vectors:
        raise ValueError(f"no {split}-split vectors found")
    return vectors


def load_training_q(samples_path):
    """Read only training-split vectors for quantization calibration."""
    return load_split_q(samples_path, "train")


def load_golden_q(features_path):
    vectors = [("all_zero", [0] * 68), ("all_127", [127] * 68)]
    with Path(features_path).open(encoding="utf-8", newline="") as stream:
        rows = csv.DictReader(stream)
        for row_index, row in enumerate(rows):
            if row_index not in GOLDEN_ROWS:
                continue
            vectors.append((f"synthetic_row_{row_index}",
                            [int(row[f"f{i:02d}"]) for i in range(68)]))
    expected_names = {f"synthetic_row_{i}" for i in GOLDEN_ROWS}
    if not expected_names.issubset({name for name, _ in vectors}):
        raise ValueError("could not read all four Nordic CPU golden feature rows")
    return vectors


def load_model(model_path):
    raw = Path(model_path).read_bytes()
    model = json.loads(raw.decode("utf-8"))
    if (model.get("schema") != "pc-handoff68-draft-model-v1" or
            model.get("engine") != "pc_numpy_only" or model.get("kind") != "mlp8" or
            model.get("board_ready") is not False):
        raise ValueError("expected the provisional PC-only handoff68 mlp8 model")
    if model.get("feature_spec", {}).get("n") != 68:
        raise ValueError("model must have 68 inputs")
    return raw, model


def probability_from_logit(logit):
    """Compute a numerically bounded sigmoid for the CPU post-processing step."""
    bounded = max(-60.0, min(60.0, float(logit)))
    return 1.0 / (1.0 + math.exp(-bounded))


def reference_probability(q, model):
    p = model["params"]
    norm = model["normalizer"]
    x = np.asarray(q, dtype=np.float64) / 127.0
    x = (x - np.asarray(norm["mean"])) / np.asarray(norm["scale"])
    hidden = np.maximum(x @ np.asarray(p["w1"]) + np.asarray(p["b1"]), 0.0)
    logit = float(hidden @ np.asarray(p["w2"]) + np.asarray(p["b2"])[0])
    return probability_from_logit(logit)


def build_float_model(model_data):
    params = model_data["params"]
    norm = model_data["normalizer"]
    folded_w, folded_b = fold_first_dense_normalization(
        norm["mean"], norm["scale"], params["w1"], params["b1"]
    )
    inputs = tf.keras.Input(shape=(68,), dtype=tf.float32, name="features_q")
    hidden = tf.keras.layers.Dense(8, activation="relu", name="dense_hidden")(inputs)
    # Export logits: the Axon compiler maps sigmoid to a CPU extension, whose
    # quantized approximation can differ from the PC TFLite sigmoid by >2/255.
    # The firmware applies the same mathematical sigmoid after Axon inference.
    output = tf.keras.layers.Dense(1, name="dense_output_logit")(hidden)
    keras_model = tf.keras.Model(inputs=inputs, outputs=output, name="gonogo_n5_mlp8")
    keras_model.set_weights([
        np.asarray(folded_w, dtype=np.float32), np.asarray(folded_b, dtype=np.float32),
        np.asarray(params["w2"], dtype=np.float32).reshape((8, 1)),
        np.asarray(params["b2"], dtype=np.float32),
    ])
    return keras_model


def quantized_predict(interpreter, vector):
    input_detail = interpreter.get_input_details()[0]
    output_detail = interpreter.get_output_details()[0]
    in_scale, in_zero = input_detail["quantization"]
    out_scale, out_zero = output_detail["quantization"]
    if not in_scale or not out_scale:
        raise ValueError("TFLite model is missing int8 input/output quantization")
    q_in = np.rint(np.asarray(vector, dtype=np.float32) / in_scale + in_zero)
    q_in = np.clip(q_in, -128, 127).astype(np.int8).reshape(input_detail["shape"])
    interpreter.set_tensor(input_detail["index"], q_in)
    interpreter.invoke()
    q_out = interpreter.get_tensor(output_detail["index"]).reshape(-1)[0]
    logit = float((int(q_out) - out_zero) * out_scale)
    return probability_from_logit(logit)


def export(model_path=DEFAULT_MODEL, samples_path=DEFAULT_SAMPLES,
           features_path=DEFAULT_FEATURES, output_dir=DEFAULT_OUTPUT):
    model_raw, model_data = load_model(model_path)
    training_q = load_training_q(samples_path)
    goldens = load_golden_q(features_path)
    keras_model = build_float_model(model_data)

    # Check the algebraic fold before quantization can hide a conversion error.
    for _, q in goldens:
        expected = reference_probability(q, model_data)
        actual_logit = float(keras_model(np.asarray([q], dtype=np.float32), training=False)[0, 0])
        actual = probability_from_logit(actual_logit)
        if abs(actual - expected) > 2e-6:
            raise AssertionError(f"folded float model mismatch: {actual} != {expected}")

    def representative_dataset():
        for q in training_q:
            yield [np.asarray([q], dtype=np.float32)]

    converter = tf.lite.TFLiteConverter.from_keras_model(keras_model)
    converter.optimizations = [tf.lite.Optimize.DEFAULT]
    converter.representative_dataset = representative_dataset
    converter.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    converter.inference_input_type = tf.int8
    converter.inference_output_type = tf.int8
    tflite_bytes = converter.convert()

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    model_file = output_dir / "n5_handoff68_int8.tflite"
    model_file.write_bytes(tflite_bytes)
    interpreter = tf.lite.Interpreter(model_content=tflite_bytes)
    interpreter.allocate_tensors()
    input_detail = interpreter.get_input_details()[0]
    output_detail = interpreter.get_output_details()[0]

    vector_file = output_dir / "golden_vectors_q.npy"
    np.save(vector_file, np.asarray([q for _, q in goldens], dtype=np.float32))
    results = []
    for name, q in goldens:
        expected = reference_probability(q, model_data)
        actual = quantized_predict(interpreter, q)
        expected_q = math.floor(expected * 255.0 + 0.5)
        actual_q = math.floor(max(0.0, min(1.0, actual)) * 255.0 + 0.5)
        results.append({"name": name, "reference_p_q": expected_q,
                        "tflite_p_q": actual_q, "abs_delta_p_q": abs(actual_q - expected_q)})

    test_q = load_split_q(samples_path, "test")
    test_file = output_dir / "test_split_goldens.jsonl"
    with test_file.open("w", encoding="utf-8", newline="\n") as stream:
        for q in test_q:
            probability = quantized_predict(interpreter, q)
            p_q = math.floor(max(0.0, min(1.0, probability)) * 255.0 + 0.5)
            stream.write(json.dumps({"q": q, "tflite_p_q": p_q}) + "\n")

    report = {
        "scope": "experimental Axon conversion candidate; provisional synthetic model",
        "source_model_sha256": hashlib.sha256(model_raw).hexdigest(),
        "tflite_sha256": hashlib.sha256(tflite_bytes).hexdigest(),
        "tflite_bytes": len(tflite_bytes),
        "training_calibration_vectors": len(training_q),
        "calibration_split": "train only",
        "heldout_test_vectors": len(test_q),
        "heldout_test_vectors_file": test_file.name,
        "input": {"dtype": str(input_detail["dtype"]),
                  "shape": input_detail["shape"].tolist(),
                  "scale": float(input_detail["quantization"][0]),
                  "zero_point": int(input_detail["quantization"][1])},
        "output": {"dtype": str(output_detail["dtype"]),
                   "shape": output_detail["shape"].tolist(),
                   "scale": float(output_detail["quantization"][0]),
                   "zero_point": int(output_detail["quantization"][1])},
        "output_semantics": "int8 logit; firmware applies sigmoid on CPU after Axon inference",
        "golden_vectors": results,
        "golden_vector_file": vector_file.name,
    }
    (output_dir / "export-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--samples", type=Path, default=DEFAULT_SAMPLES)
    parser.add_argument("--features", type=Path, default=DEFAULT_FEATURES)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    print(json.dumps(export(args.model, args.samples, args.features, args.out), indent=2))


if __name__ == "__main__":
    main()
