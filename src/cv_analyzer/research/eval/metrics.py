"""Metrics for seven groups × four ordinal levels (thesis §2.13), with bootstrap intervals.

Labels and predictions are integer arrays of shape (documents, 7) in the order of dataset.GROUPS;
confidences, where given, have the same shape. A model evaluated over repeated k-fold has one
out-of-fold prediction array per repeat; a metric is the mean over repeats, and its bootstrap
resamples documents and applies the same resample to every repeat and every model, so intervals
for differences between models are paired.

Conventions:
- Macro-F1 of a group averages F1 over the levels present in its labels or predictions. A group
  whose labels and predictions are all 0 therefore scores 1.0, which is why the summary also gives
  macro_f1_learnable over the groups the data can support.
- QWK of a group is undefined (NaN) when labels and predictions are the same constant; averages
  skip NaN.
- Level-0 precision, recall and F1, and the false-evidence rate (label 0, prediction ≥ Basic), pool
  all document × group cells.
"""
import numpy as np

from ..dataset import GROUPS

LEVELS = 4
_WEIGHTS = np.subtract.outer(np.arange(LEVELS), np.arange(LEVELS)) ** 2
SCALARS = ("macro_f1", "macro_f1_learnable", "qwk", "mae", "exact_match", "hamming_loss",
           "level0_precision", "level0_recall", "level0_f1", "false_evidence_rate")


def confusion(true: np.ndarray, pred: np.ndarray) -> np.ndarray:
    return np.bincount(true * LEVELS + pred, minlength=LEVELS * LEVELS).reshape(LEVELS, LEVELS)


def level_f1(cm: np.ndarray) -> np.ndarray:
    """F1 per level; NaN for a level absent from both labels and predictions."""
    support = cm.sum(0) + cm.sum(1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(support > 0, 2 * np.diag(cm) / support, np.nan)


def macro_f1(cm: np.ndarray) -> float:
    return float(np.nanmean(level_f1(cm)))


def qwk(cm: np.ndarray) -> float:
    n = cm.sum()
    expected = np.outer(cm.sum(1), cm.sum(0)) / n
    denominator = (_WEIGHTS * expected).sum()
    return float("nan") if denominator == 0 else float(1 - (_WEIGHTS * cm).sum() / denominator)


def _ratio(a: float, b: float) -> float:
    return float(a / b) if b else float("nan")


def summary(true: np.ndarray, pred: np.ndarray, learnable: tuple[str, ...] = GROUPS) -> dict:
    """Scalar metrics plus per-group and per-level detail for one prediction array."""
    cms = [confusion(true[:, g], pred[:, g]) for g in range(len(GROUPS))]
    group_f1 = [macro_f1(cm) for cm in cms]
    group_qwk = [qwk(cm) for cm in cms]
    zero_true, zero_pred = true == 0, pred == 0
    tp0 = float(np.sum(zero_true & zero_pred))
    precision0, recall0 = _ratio(tp0, zero_pred.sum()), _ratio(tp0, zero_true.sum())
    defined_qwk = [q for q in group_qwk if not np.isnan(q)]
    return {
        "macro_f1": float(np.mean(group_f1)),
        "macro_f1_learnable": float(np.mean([f for g, f in zip(GROUPS, group_f1) if g in learnable])),
        "qwk": float(np.mean(defined_qwk)) if defined_qwk else float("nan"),
        "mae": float(np.abs(true - pred).mean()),
        "exact_match": float(np.all(true == pred, axis=1).mean()),
        "hamming_loss": float((true != pred).mean()),
        "level0_precision": precision0,
        "level0_recall": recall0,
        "level0_f1": _ratio(2 * precision0 * recall0, precision0 + recall0),
        "false_evidence_rate": _ratio(np.sum(zero_true & ~zero_pred), zero_true.sum()),
        "by_group": {g: {"macro_f1": group_f1[i], "qwk": group_qwk[i],
                         "mae": float(np.abs(true[:, i] - pred[:, i]).mean()),
                         "f1_by_level": [None if np.isnan(v) else float(v) for v in level_f1(cms[i])],
                         "confusion": cms[i].tolist()}
                     for i, g in enumerate(GROUPS)},
    }


def scalars(true: np.ndarray, pred: np.ndarray, learnable: tuple[str, ...] = GROUPS) -> np.ndarray:
    """The SCALARS of summary() without the detail, for bootstrap loops."""
    result = summary(true, pred, learnable)
    return np.array([result[name] for name in SCALARS])


def coverage_accuracy(true: np.ndarray, pred: np.ndarray, confidence: np.ndarray,
                      points: int = 10) -> list[dict]:
    """Exact-level accuracy of the most confident cells at coverage 1/points, 2/points, …, 1."""
    order = np.argsort(-confidence.ravel(), kind="stable")
    correct = (true.ravel() == pred.ravel())[order]
    cumulative = np.cumsum(correct)
    result = []
    for k in range(1, points + 1):
        n = max(1, round(len(correct) * k / points))
        result.append({"coverage": round(n / len(correct), 4), "accuracy": float(cumulative[n - 1] / n)})
    return result


def repeated(true: np.ndarray, preds: list[np.ndarray], learnable: tuple[str, ...] = GROUPS) -> dict:
    """Mean and standard deviation over repeats of each scalar metric."""
    values = np.array([scalars(true, p, learnable) for p in preds])
    result = {}
    for i, name in enumerate(SCALARS):
        finite = values[~np.isnan(values[:, i]), i]
        result[name] = {"mean": float(finite.mean()) if len(finite) else float("nan"),
                        "sd": float(finite.std(ddof=1)) if len(finite) > 1 else 0.0}
    return result


def bootstrap(true: np.ndarray, models: dict[str, list[np.ndarray]], iterations: int, seed: int,
              learnable: tuple[str, ...] = GROUPS) -> dict[str, np.ndarray]:
    """Per model, an (iterations, len(SCALARS)) array of repeat-averaged metrics on document resamples."""
    rng = np.random.default_rng(seed)
    n = len(true)
    samples = {name: np.empty((iterations, len(SCALARS))) for name in models}
    for b in range(iterations):
        index = rng.integers(0, n, n)
        for name, preds in models.items():
            with np.errstate(invalid="ignore"):
                samples[name][b] = np.nanmean([scalars(true[index], p[index], learnable) for p in preds], axis=0)
    return samples


def interval(values: np.ndarray, level: float = 0.95) -> list[float | None]:
    tail = (1 - level) / 2 * 100
    finite = values[~np.isnan(values)]
    if not len(finite):
        return [None, None]
    return [float(np.percentile(finite, tail)), float(np.percentile(finite, 100 - tail))]


def intervals(samples: dict[str, np.ndarray]) -> dict[str, dict[str, list]]:
    return {model: {name: interval(values[:, i]) for i, name in enumerate(SCALARS)}
            for model, values in samples.items()}


def difference_intervals(samples: dict[str, np.ndarray], reference: str) -> dict[str, dict[str, list]]:
    """Paired intervals for (model − reference) of each metric."""
    base = samples[reference]
    return {model: {name: interval(values[:, i] - base[:, i]) for i, name in enumerate(SCALARS)}
            for model, values in samples.items() if model != reference}
