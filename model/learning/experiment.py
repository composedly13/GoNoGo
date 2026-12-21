import csv
import hashlib
import io
import json
from pathlib import Path
import platform

import numpy as np

from traceprep.bundle import validate_bundle
from traceprep.schema import SPLITS
from .features import extract, feature_spec, rule_score
from .metrics import evaluate, select_threshold
from .models import fit_model, predict, validate_model
from .report import render_report


def _json(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)+"\n").encode("utf-8")


def _csv(fields, rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")


def _load(data):
    data = Path(data)
    validate_bundle(data)
    manifest_bytes = (data / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    raw = [json.loads(line) for line in (data / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
    episodes = {ep["episode_id"]: ep for ep in raw}
    blocks = {}
    for split in SPLITS:
        samples = [json.loads(line) for line in (data / f"{split}.jsonl").read_text(encoding="utf-8").splitlines()]
        known = np.array([row["target"]["value"] is not None for row in samples], dtype=bool)
        x = np.asarray([extract(row["input"]) for row in samples], dtype=float).reshape((-1, 18))
        y = np.array([row["target"]["value"] for row in samples if row["target"]["value"] is not None], dtype=float)
        blocks[split] = {"samples": samples, "known": known, "x": x, "y": y}
    return blocks, episodes, manifest, hashlib.sha256(manifest_bytes).hexdigest()


def train_experiment(data, out, seed=20261008, epochs=200):
    out = Path(out)
    if out.exists():
        raise FileExistsError(f"output exists; choose a new folder: {out}")
    blocks, episodes, dataset_manifest, dataset_hash = _load(data)
    for split, block in blocks.items():
        if not len(block["y"]):
            raise ValueError(f"{split} needs known labels for this training experiment")
    train, val, test = (blocks[split] for split in SPLITS)
    models, curves, validation = {}, [], {}
    # Neither test features nor test labels enter any fitting/selection API.
    for kind in ("logistic", "mlp"):
        model, curve = fit_model(kind, train["x"][train["known"]], train["y"],
                                 val["x"][val["known"]], val["y"], seed=seed, epochs=epochs)
        val_p = predict(model, val["x"][val["known"]])
        model["threshold"] = select_threshold(val["y"], val_p)
        validation[kind] = evaluate(val["y"], val_p, model["threshold"])
        model.update(label_policy=dataset_manifest["label_policy"], origin="synthetic",
                     execution="PC", dataset_manifest_sha256=dataset_hash)
        model["model_id"] = f"pc-{kind}-" + hashlib.sha256(_json(model)).hexdigest()[:16]
        models[kind] = model
        curves.extend({"model": kind, **row} for row in curve)
    selected = max(models, key=lambda kind: (validation[kind]["balanced_accuracy"],
                                             -validation[kind]["fpr"], -models[kind]["parameter_count"]))
    prior = float(train["y"].mean())
    methods, probabilities = {}, {}
    thresholds = {"train_prior": .5, "rule": .5, **{k: m["threshold"] for k, m in models.items()}}
    for name in ("train_prior", "rule", "logistic", "mlp"):
        probabilities[name] = {}
        for split, block in blocks.items():
            if name == "train_prior":
                p = np.full(len(block["samples"]), prior)
            elif name == "rule":
                p = np.array([rule_score(row["input"]) for row in block["samples"]])
            else:
                p = predict(models[name], block["x"])
            probabilities[name][split] = p
        methods[name] = {"threshold": thresholds[name],
                         "validation": evaluate(val["y"], probabilities[name]["validation"][val["known"]], thresholds[name]),
                         "test": evaluate(test["y"], probabilities[name]["test"][test["known"]], thresholds[name])}
        if name in models:
            methods[name].update(parameter_count=models[name]["parameter_count"], training=models[name]["training"])
    splits = {}
    for split, block in blocks.items():
        known_rows = [row for row in block["samples"] if row["target"]["value"] is not None]
        splits[split] = {"total": len(block["samples"]), "known": len(block["y"]),
                         "excluded_unknown": int((~block["known"]).sum()),
                         "groups": len({r["group_id"] for r in block["samples"]}),
                         "known_groups": len({r["group_id"] for r in known_rows})}
    family_metrics = {}
    family_names = sorted({episodes[r["episode_id"]]["scenario_family"] for r in test["samples"]})
    for family in family_names:
        ids = [i for i, row in enumerate(test["samples"]) if row["target"]["value"] is not None
               and episodes[row["episode_id"]]["scenario_family"] == family]
        if not ids:
            family_metrics[family] = {"known": 0, "methods": {}}
            continue
        labels = [test["samples"][i]["target"]["value"] for i in ids]
        family_metrics[family] = {"known": len(ids), "methods": {
            name: evaluate(labels, probabilities[name]["test"][ids], thresholds[name]) for name in methods}}
    result = {"scope": "synthetic PC experiment only", "selected_model": selected,
              "selection_split": "validation", "feature_spec": feature_spec(),
              "label_policy": dataset_manifest["label_policy"], "splits": splits, "methods": methods,
              "test_by_family": family_metrics, "confidence_calibrated": False, "board_ready": False,
              "seed": seed, "max_epochs": epochs, "train_positive_prior": prior}
    rows = []
    for i, sample in enumerate(test["samples"]):
        rows.append({"sample_id": sample["sample_id"], "group_id": sample["group_id"],
                     "scenario_family": episodes[sample["episode_id"]]["scenario_family"],
                     "target": sample["target"]["value"], "target_reason": sample["target"]["reason"],
                     **{f"score_{name}": float(probabilities[name]["test"][i]) for name in methods},
                     **{f"prediction_{name}": int(probabilities[name]["test"][i] >= thresholds[name]) for name in methods}})
    files = {"metrics.json": _json(result), "feature_spec.json": _json(feature_spec()),
             "REPORT.md": render_report(result).encode("utf-8"),
             "learning_curves.csv": _csv(["model", "epoch", "train_bce", "validation_bce"], curves),
             "test_predictions.csv": _csv(list(rows[0]), rows)}
    for kind, model in models.items():
        encoded = _json(model)
        loaded = json.loads(encoded)
        np.testing.assert_array_equal(predict(loaded, test["x"]), probabilities[kind]["test"])
        files[f"model_{kind}.json"] = encoded
    manifest = {"schema": "pc-risk-experiment-v1", "origin": "synthetic", "execution": "PC",
                "dataset_manifest_sha256": dataset_hash, "seed": seed, "max_epochs": epochs,
                "python": platform.python_version(), "numpy": np.__version__,
                "selected_model": selected, "selection_split": "validation",
                "learning_sources_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                             for p in sorted(Path(__file__).parent.glob("*.py"))},
                "artifacts": {name: hashlib.sha256(value).hexdigest() for name, value in sorted(files.items())}}
    out.mkdir(parents=True, exist_ok=False)
    for name, value in files.items():
        (out / name).write_bytes(value)
    (out / "manifest.json").write_bytes(_json(manifest))
    return result


def replay(model_path, data, out):
    out = Path(out)
    if out.exists():
        raise FileExistsError(f"output exists: {out}")
    model = json.loads(Path(model_path).read_text(encoding="utf-8"))
    validate_model(model)
    blocks, episodes, manifest, _ = _load(data)
    if model.get("label_policy") != manifest["label_policy"]:
        raise ValueError("replay data label definition differs from model")
    rows = []
    for block in blocks.values():
        if not block["samples"]:
            continue
        scores = predict(model, block["x"])
        for sample, score in zip(block["samples"], scores):
            ep = episodes[sample["episode_id"]]
            event = ep["events"][sample["anchor_seq"]-1]
            rows.append({"model_id": model["model_id"], "episode_id": sample["episode_id"],
                         "scenario_family": ep["scenario_family"], "seq": sample["anchor_seq"],
                         "mono_ms": event["mono_ms"], "source_kind": event["source_kind"],
                         "command": event["command"], "state_after": event["state_after"],
                         "p_repeat": float(score), "threshold": model["threshold"],
                         "repeat_predicted": int(score >= model["threshold"]), "confidence": None,
                         "target": sample["target"]["value"], "execution": "PC", "origin": "synthetic"})
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("xb") as stream:
        stream.write(_csv(list(rows[0]), rows))
    return len(rows)
