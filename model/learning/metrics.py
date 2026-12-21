import math
import numpy as np


def _arrays(y, p):
    y, p = np.asarray(y, dtype=float), np.asarray(p, dtype=float)
    if (y.ndim != 1 or not len(y) or p.shape != y.shape or not np.isfinite(y).all() or
            not np.isfinite(p).all() or not np.isin(y, [0, 1]).all() or ((p < 0) | (p > 1)).any()):
        raise ValueError("metrics require matching nonempty binary labels and finite scores in [0,1]")
    return y, p


def _ratio(a, b):
    return a / b if b else None


def _auc(y, p):
    positives = int(y.sum())
    negatives = len(y) - positives
    if not positives or not negatives:
        return None
    order = np.argsort(p, kind="stable")
    ordered_y, ordered_p = y[order], p[order]
    credit, seen_negative, start = 0., 0, 0
    while start < len(y):
        end = start + 1
        while end < len(y) and ordered_p[end] == ordered_p[start]:
            end += 1
        pos = int(ordered_y[start:end].sum())
        neg = end - start - pos
        credit += pos * (seen_negative + .5 * neg)
        seen_negative += neg
        start = end
    return credit / (positives * negatives)


def evaluate(y, p, threshold=0.5):
    y, p = _arrays(y, p)
    if not isinstance(threshold, (int, float)) or not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("threshold must be finite and in [0,1]")
    predicted, actual = p >= threshold, y == 1
    tp = int((predicted & actual).sum())
    fp = int((predicted & ~actual).sum())
    tn = int((~predicted & ~actual).sum())
    fn = int((~predicted & actual).sum())
    recall, specificity = _ratio(tp, tp+fn), _ratio(tn, tn+fp)
    clipped = np.clip(p, 1e-12, 1-1e-12)
    return {"n": len(y), "threshold": float(threshold),
            "confusion": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
            "accuracy": (tp+tn)/len(y), "precision": _ratio(tp, tp+fp),
            "recall": recall, "specificity": specificity, "fpr": _ratio(fp, fp+tn),
            "f1": _ratio(2*tp, 2*tp+fp+fn),
            "balanced_accuracy": (recall+specificity)/2 if recall is not None and specificity is not None else None,
            "brier": float(np.mean((p-y)**2)),
            "log_loss": float(-np.mean(y*np.log(clipped)+(1-y)*np.log1p(-clipped))),
            "roc_auc": _auc(y, p)}


def select_threshold(y, p):
    y, p = _arrays(y, p)
    if len(set(y)) != 2:
        raise ValueError("threshold selection needs both validation classes")
    candidates = [0., 1.] + [i/100 for i in range(5, 96)]
    def score(threshold):
        predicted = p >= threshold
        recall = float(predicted[y == 1].mean())
        fpr = float(predicted[y == 0].mean())
        return ((recall+1-fpr)/2, -fpr, -abs(threshold-.5), threshold)
    return max(candidates, key=score)
