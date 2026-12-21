import numpy as np
from .features import N_FEATURES, feature_spec

MODEL_SCHEMA = "pc-risk-model-v1"
SHAPES = {"logistic": {"w": (N_FEATURES,), "b": (1,)},
          "mlp": {"w1": (N_FEATURES, 8), "b1": (8,), "w2": (8,), "b2": (1,)}}


def _x(values):
    x = np.asarray(values, dtype=np.float64)
    if x.ndim != 2 or x.shape[1] != N_FEATURES or not len(x) or not np.isfinite(x).all():
        raise ValueError("expected nonempty finite N x 18 feature matrix")
    return x


def _y(values, length):
    y = np.asarray(values, dtype=np.float64)
    if y.shape != (length,) or not np.isfinite(y).all() or not np.isin(y, [0, 1]).all() or len(set(y)) != 2:
        raise ValueError("training/validation need finite binary labels with both classes")
    return y


def _sigmoid(z):
    return 1 / (1 + np.exp(-np.clip(z, -60, 60)))


def _forward(kind, params, x):
    if kind == "logistic":
        return x @ params["w"] + params["b"], None
    hidden = np.maximum(x @ params["w1"] + params["b1"], 0)
    return hidden @ params["w2"] + params["b2"], hidden


def fit_normalizer(x):
    x = _x(x)
    scale = x.std(axis=0)
    scale[scale < 1e-12] = 1.
    return {"mean": x.mean(axis=0).tolist(), "scale": scale.tolist()}


def _loss_grad(kind, params, x, y, l2=0.):
    if kind not in SHAPES:
        raise ValueError("unsupported model kind")
    logits, hidden = _forward(kind, params, x)
    loss = float(np.mean(np.logaddexp(0, logits) - y*logits))
    error = (_sigmoid(logits) - y) / len(y)
    if kind == "logistic":
        grads = {"w": x.T @ error, "b": np.array([error.sum()])}
    else:
        dh = (error[:, None] * params["w2"]) * (hidden > 0)
        grads = {"w1": x.T @ dh, "b1": dh.sum(axis=0),
                 "w2": hidden.T @ error, "b2": np.array([error.sum()])}
    for key in params:
        if key.startswith("w"):
            loss += .5 * l2 * float(np.sum(params[key]**2))
            grads[key] += l2 * params[key]
    return loss, grads


def fit_model(kind, train_x, train_y, val_x, val_y, seed=20261008, epochs=200):
    if kind not in SHAPES or type(seed) is not int or seed < 0 or type(epochs) is not int or epochs < 1:
        raise ValueError("invalid model kind, seed or epochs")
    train_x, val_x = _x(train_x), _x(val_x)
    train_y, val_y = _y(train_y, len(train_x)), _y(val_y, len(val_x))
    normalizer = fit_normalizer(train_x)
    mean, scale = np.asarray(normalizer["mean"]), np.asarray(normalizer["scale"])
    tx, vx = (train_x-mean)/scale, (val_x-mean)/scale
    rng = np.random.default_rng(seed)
    if kind == "logistic":
        params = {"w": np.zeros(N_FEATURES), "b": np.zeros(1)}
    else:
        params = {"w1": rng.normal(0, np.sqrt(2/N_FEATURES), (N_FEATURES, 8)),
                  "b1": np.zeros(8), "w2": rng.normal(0, np.sqrt(1/8), 8), "b2": np.zeros(1)}
    m = {key: np.zeros_like(value) for key, value in params.items()}
    v = {key: np.zeros_like(value) for key, value in params.items()}
    best = {key: value.copy() for key, value in params.items()}
    best_loss, _ = _loss_grad(kind, params, vx, val_y)
    best_epoch, step, stale = 0, 0, 0
    history = []
    for epoch in range(1, epochs+1):
        order = rng.permutation(len(tx))
        for start in range(0, len(tx), 128):
            ids = order[start:start+128]
            _, grads = _loss_grad(kind, params, tx[ids], train_y[ids], l2=.0001)
            step += 1
            for key in params:
                m[key] = .9*m[key] + .1*grads[key]
                v[key] = .999*v[key] + .001*grads[key]**2
                params[key] -= .01*(m[key]/(1-.9**step))/(np.sqrt(v[key]/(1-.999**step))+1e-8)
        train_loss, _ = _loss_grad(kind, params, tx, train_y)
        val_loss, _ = _loss_grad(kind, params, vx, val_y)
        if not np.isfinite([train_loss, val_loss]).all():
            raise ValueError("nonfinite training loss")
        history.append({"epoch": epoch, "train_bce": train_loss, "validation_bce": val_loss})
        if val_loss < best_loss - 1e-7:
            best, best_loss, best_epoch, stale = {k: p.copy() for k, p in params.items()}, val_loss, epoch, 0
        else:
            stale += 1
        if stale >= 30:
            break
    model = {"schema": MODEL_SCHEMA, "kind": kind, "feature_spec": feature_spec(),
             "normalizer": normalizer, "params": {k: p.tolist() for k, p in best.items()},
             "threshold": .5, "confidence_calibrated": False, "board_ready": False,
             "parameter_count": sum(p.size for p in best.values()),
             "training": {"seed": seed, "max_epochs": epochs, "epochs_run": len(history),
                          "best_epoch": best_epoch, "best_validation_bce": best_loss,
                          "optimizer": "Adam", "learning_rate": .01, "l2": .0001,
                          "batch_size": 128, "patience": 30, "scaler_fit": "known-label train only"}}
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
        if (model["schema"] != MODEL_SCHEMA or model["feature_spec"] != feature_spec() or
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
