import numpy as np
from .features import SPEC
from .labels import POLICY
from learning.models import _forward, _sigmoid, _loss_grad
import math
import copy

N_FEATURES = 68
def feature_spec(): return dict(SPEC)

MODEL_SCHEMA = "pc-handoff68-draft-model-v1"
SHAPES = {"logistic": {"w": (N_FEATURES,), "b": (1,)},
          **{f"mlp{width}": {"w1": (N_FEATURES, width), "b1": (width,),
                              "w2": (width,), "b2": (1,)} for width in (8, 16, 32, 64, 128)}}


def _x(values):
    x = np.asarray(values, dtype=np.float64)
    if x.ndim != 2 or x.shape[1] != N_FEATURES or not len(x) or not np.isfinite(x).all():
        raise ValueError("expected nonempty finite N x 68 feature matrix")
    if ((x < 0) | (x > 1)).any() or not np.allclose(x*127, np.floor(x*127+.5), atol=1e-8, rtol=0):
        raise ValueError("expected dequantized wire q/127 input")
    return x


def _y(values, length):
    y = np.asarray(values, dtype=np.float64)
    if y.shape != (length,) or not np.isfinite(y).all() or not np.isin(y, [0, 1]).all() or len(set(y)) != 2:
        raise ValueError("training/validation need finite binary labels with both classes")
    return y


def fit_normalizer(x):
    x = _x(x)
    scale = x.std(axis=0)
    scale[scale < 1e-12] = 1.
    return {"mean": x.mean(axis=0).tolist(), "scale": scale.tolist()}


def _initial_params(kind, rng, initial_model=None):
    if kind not in SHAPES:
        raise ValueError("invalid model kind")
    if initial_model is not None:
        validate_model(initial_model)
        if initial_model["kind"] != kind:
            raise ValueError("pretrained model kind does not match requested kind")
        return {key: np.asarray(value, dtype=np.float64).copy()
                for key, value in initial_model["params"].items()}
    if kind == "logistic":
        return {"w": np.zeros(N_FEATURES), "b": np.zeros(1)}
    width = int(kind.removeprefix('mlp'))
    return {"w1": rng.normal(0, np.sqrt(2/N_FEATURES), (N_FEATURES, width)),
            "b1": np.zeros(width), "w2": rng.normal(0, np.sqrt(1/width), width),
            "b2": np.zeros(1)}


def fit_model(kind, train_x, train_y, val_x, val_y, seed=20261009, epochs=200,
              *, initial_model=None, learning_rate=.01):
    if (kind not in SHAPES or type(seed) is not int or seed < 0 or
            type(epochs) is not int or epochs < 1 or
            type(learning_rate) not in (int, float) or
            not math.isfinite(learning_rate) or learning_rate <= 0):
        raise ValueError("invalid model kind, seed, epochs or learning rate")
    train_x, val_x = _x(train_x), _x(val_x)
    train_y, val_y = _y(train_y, len(train_x)), _y(val_y, len(val_x))
    if initial_model is not None:
        validate_model(initial_model)
        if initial_model["kind"] != kind:
            raise ValueError("pretrained model kind does not match requested kind")
        normalizer = copy.deepcopy(initial_model["normalizer"])
    else:
        normalizer = fit_normalizer(train_x)
    mean, scale = np.asarray(normalizer["mean"]), np.asarray(normalizer["scale"])
    tx, vx = (train_x-mean)/scale, (val_x-mean)/scale
    rng = np.random.default_rng(seed)
    params = _initial_params(kind, rng, initial_model)
    m = {key: np.zeros_like(value) for key, value in params.items()}
    v = {key: np.zeros_like(value) for key, value in params.items()}
    best = {key: value.copy() for key, value in params.items()}
    gradient_kind = 'logistic' if kind == 'logistic' else 'mlp'
    best_loss, _ = _loss_grad(gradient_kind, params, vx, val_y)
    best_epoch, step, stale = 0, 0, 0
    history = []
    for epoch in range(1, epochs+1):
        order = rng.permutation(len(tx))
        for start in range(0, len(tx), 128):
            ids = order[start:start+128]
            _, grads = _loss_grad(gradient_kind, params, tx[ids], train_y[ids], l2=.0001)
            step += 1
            for key in params:
                m[key] = .9*m[key] + .1*grads[key]
                v[key] = .999*v[key] + .001*grads[key]**2
                params[key] -= learning_rate*(m[key]/(1-.9**step))/(np.sqrt(v[key]/(1-.999**step))+1e-8)
        train_loss, _ = _loss_grad(gradient_kind, params, tx, train_y)
        val_loss, _ = _loss_grad(gradient_kind, params, vx, val_y)
        if not np.isfinite([train_loss, val_loss]).all():
            raise ValueError("nonfinite training loss")
        history.append({"epoch": epoch, "train_bce": train_loss, "validation_bce": val_loss})
        if val_loss < best_loss - 1e-7:
            best, best_loss, best_epoch, stale = {k: p.copy() for k, p in params.items()}, val_loss, epoch, 0
        else:
            stale += 1
        if stale >= 30:
            break
    model = {"schema": MODEL_SCHEMA, "label_policy": dict(POLICY), "engine": "pc_numpy_only", "kind": kind, "feature_spec": feature_spec(),
             "normalizer": normalizer, "params": {k: p.tolist() for k, p in best.items()},
             "threshold": .5, "confidence_calibrated": False, "board_ready": False,
             "parameter_count": sum(p.size for p in best.values()),
             "training": {"seed": seed, "max_epochs": epochs, "epochs_run": len(history),
                          "best_epoch": best_epoch, "best_validation_bce": best_loss,
                          "optimizer": "Adam", "learning_rate": learning_rate, "l2": .0001,
                          "initialization": "pretrained_model" if initial_model is not None else "random_init",
                          "batch_size": 128, "patience": 30,
                          "scaler_fit": "pretrained_model" if initial_model is not None else "known-label train only"}}
    validate_model(model)
    return model, history


def predict(model, x):
    validate_model(model)
    x = _x(x)
    mean, scale = np.asarray(model["normalizer"]["mean"]), np.asarray(model["normalizer"]["scale"])
    params = {k: np.asarray(p, dtype=np.float64) for k, p in model["params"].items()}
    logits, _ = _forward(model["kind"], params, (x-mean)/scale)
    scores = _sigmoid(logits)
    if not np.isfinite(scores).all():
        raise ValueError("nonfinite prediction")
    return scores


def validate_model(model):
    try:
        if (model["schema"] != MODEL_SCHEMA or model.get("label_policy") != POLICY or
                model.get("engine") != "pc_numpy_only" or model["feature_spec"] != feature_spec() or
                model["kind"] not in SHAPES or model["confidence_calibrated"] is not False or
                model["board_ready"] is not False):
            raise ValueError("unsupported model schema/feature spec/scope")
        shapes = SHAPES[model["kind"]]
        if set(model["params"]) != set(shapes):
            raise ValueError("invalid parameter keys")
        for key, shape in shapes.items():
            value = np.asarray(model["params"][key], dtype=float)
            if value.shape != shape or not np.isfinite(value).all():
                raise ValueError("invalid parameter shape/value")
        for key in ("mean", "scale"):
            value = np.asarray(model["normalizer"][key], dtype=float)
            if (value.shape != (N_FEATURES,) or not np.isfinite(value).all() or
                    (key == "scale" and (value <= 0).any())):
                raise ValueError("invalid normalizer")
        threshold = model["threshold"]
        if type(threshold) not in (int, float) or not np.isfinite(threshold) or not 0 <= threshold <= 1:
            raise ValueError("invalid model threshold")
    except (KeyError, TypeError) as error:
        raise ValueError("malformed model") from error


def quantized_output(p):
    if not math.isfinite(p) or not 0 <= p <= 1:
        raise ValueError('probability outside [0,1]')
    q=min(255,math.floor(p*255+.5))
    return q,abs(2*q-255)
