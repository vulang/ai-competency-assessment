"""Probability calibration (OOF temperature scaling), ECE/Brier metrics, and SVG reliability diagrams (thesis §2.11).

Supports both:
- Confidence-level temperature scaling for models that output (level, confidence) (Tier 0, Tier 2
  saved runs, Tier 3 LLM, Branch E): p_cal = sigmoid(logit(clip(p)) / T).
- Multiclass temperature scaling for models with full 4-class logits/probabilities (Tier 1, OOF
  stackers): softmax(logits / T).

All development-set calibration metrics are computed strictly out-of-fold (T fitted on training
folds, applied to the held-out fold) to prevent optimistic ECE estimates; a single final T fitted on
all development CVs is returned for the packaged model bundle.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.optimize import minimize_scalar

EPS = 1e-6


def _logit(p: np.ndarray) -> np.ndarray:
    clipped = np.clip(np.asarray(p, dtype=np.float64), EPS, 1.0 - EPS)
    return np.log(clipped / (1.0 - clipped))


def _sigmoid(z: np.ndarray) -> np.ndarray:
    z = np.clip(z, -60.0, 60.0)
    return 1.0 / (1.0 + np.exp(-z))


def fit_temperature(confidence: np.ndarray, correct: np.ndarray, bounds: tuple[float, float] = (0.1, 10.0)) -> float:
    """Fit 1-parameter temperature T > 0 minimizing binary NLL of sigmoid(logit(conf) / T) against correctness."""
    z = _logit(confidence.ravel())
    y = np.asarray(correct.ravel(), dtype=np.float64)
    if len(y) == 0 or np.all(y == y[0]):
        return 1.0

    def nll(t: float) -> float:
        p = np.clip(_sigmoid(z / t), EPS, 1.0 - EPS)
        return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))

    res = minimize_scalar(nll, bounds=bounds, method="bounded")
    return float(res.x) if res.success else 1.0


def apply_temperature(confidence: np.ndarray, temperature: float) -> np.ndarray:
    return _sigmoid(_logit(confidence) / max(float(temperature), EPS))


def fit_multiclass_temperature(
    proba: np.ndarray,
    true_labels: np.ndarray,
    bounds: tuple[float, float] = (0.1, 10.0),
) -> float:
    """Fit scalar temperature T minimizing multiclass NLL on (N, K) probabilities (converted via log-proba)."""
    probs = np.clip(np.asarray(proba, dtype=np.float64), EPS, 1.0)
    log_p = np.log(probs)
    y = np.asarray(true_labels, dtype=int).ravel()
    flat_log_p = log_p.reshape(-1, probs.shape[-1])
    if len(y) == 0:
        return 1.0

    def nll(t: float) -> float:
        scaled = flat_log_p / t
        scaled = scaled - scaled.max(axis=-1, keepdims=True)
        exp_s = np.exp(scaled)
        sm = exp_s / exp_s.sum(axis=-1, keepdims=True)
        picked = np.clip(sm[np.arange(len(y)), y], EPS, 1.0)
        return float(-np.mean(np.log(picked)))

    res = minimize_scalar(nll, bounds=bounds, method="bounded")
    return float(res.x) if res.success else 1.0


def apply_multiclass_temperature(proba: np.ndarray, temperature: float) -> np.ndarray:
    probs = np.clip(np.asarray(proba, dtype=np.float64), EPS, 1.0)
    scaled = np.log(probs) / max(float(temperature), EPS)
    scaled = scaled - scaled.max(axis=-1, keepdims=True)
    exp_s = np.exp(scaled)
    return exp_s / exp_s.sum(axis=-1, keepdims=True)


def calibration_summary(confidence: np.ndarray, correct: np.ndarray, n_bins: int = 10) -> dict[str, Any]:
    """Compute ECE, MCE, Brier score, NLL, and equal-width bin statistics for reliability diagrams."""
    p = np.clip(np.asarray(confidence, dtype=np.float64).ravel(), EPS, 1.0 - EPS)
    y = np.asarray(correct, dtype=np.float64).ravel()
    n = len(y)
    if n == 0:
        return {"ece": 0.0, "mce": 0.0, "brier": 0.0, "nll": 0.0, "count": 0, "bins": []}

    edges = np.linspace(0.0, 1.0, n_bins + 1)
    bins = []
    ece = 0.0
    mce = 0.0
    for i in range(n_bins):
        low, high = float(edges[i]), float(edges[i + 1])
        mask = (p >= low) & (p <= high if i == n_bins - 1 else p < high)
        cnt = int(mask.sum())
        if cnt == 0:
            bins.append({"low": round(low, 2), "high": round(high, 2), "count": 0,
                         "avg_confidence": None, "accuracy": None, "gap": None})
            continue
        avg_conf = float(p[mask].mean())
        acc = float(y[mask].mean())
        gap = abs(acc - avg_conf)
        ece += (cnt / n) * gap
        mce = max(mce, gap)
        bins.append({
            "low": round(low, 2),
            "high": round(high, 2),
            "count": cnt,
            "avg_confidence": round(avg_conf, 4),
            "accuracy": round(acc, 4),
            "gap": round(gap, 4),
        })

    brier = float(np.mean((p - y) ** 2))
    nll = float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))
    return {
        "ece": round(ece, 4),
        "mce": round(mce, 4),
        "brier": round(brier, 4),
        "nll": round(nll, 4),
        "count": n,
        "bins": bins,
    }


def oof_calibrate(
    confidence: np.ndarray,
    true_labels: np.ndarray,
    pred_labels: np.ndarray,
    splits: list[list[tuple[np.ndarray, np.ndarray]]],
    *,
    n_bins: int = 10,
) -> dict[str, Any]:
    """Strictly out-of-fold temperature scaling across repeats × folds, plus full-dev bundle temperature.

    confidence and pred_labels have shape (repeats, documents, groups); true_labels has (documents, groups).
    """
    repeats = confidence.shape[0]
    calibrated = np.zeros_like(confidence, dtype=np.float64)
    temps: list[float] = []
    correct_all = np.zeros_like(confidence, dtype=bool)

    for r in range(repeats):
        correct = pred_labels[r] == true_labels
        correct_all[r] = correct
        fold_splits = splits[r] if r < len(splits) else splits[0]
        for train_idx, test_idx in fold_splits:
            t_fold = fit_temperature(confidence[r, train_idx], correct[train_idx])
            temps.append(t_fold)
            calibrated[r, test_idx] = apply_temperature(confidence[r, test_idx], t_fold)

    final_t = fit_temperature(confidence, correct_all)
    before = calibration_summary(confidence, correct_all, n_bins=n_bins)
    after = calibration_summary(calibrated, correct_all, n_bins=n_bins)
    return {
        "calibrated": calibrated,
        "before": before,
        "after": after,
        "oof_temperature_mean": round(float(np.mean(temps)), 4) if temps else 1.0,
        "oof_temperature_sd": round(float(np.std(temps, ddof=1)), 4) if len(temps) > 1 else 0.0,
        "final_temperature": round(final_t, 4),
    }


def reliability_svg(title: str, before: dict[str, Any], after: dict[str, Any], temperature: float) -> str:
    """Render a clean, dependency-free SVG reliability diagram (before vs after temperature scaling)."""
    w, h = 560, 420
    pad_l, pad_r, pad_t = 62, 24, 46
    plot_w, plot_h = w - pad_l - pad_r, 250
    hist_top, hist_h = pad_t + plot_h + 24, 62

    def sx(v: float) -> float:
        return pad_l + v * plot_w

    def sy(v: float) -> float:
        return pad_t + (1.0 - v) * plot_h

    def polyline(summary: dict[str, Any], color: str, dash: str = "") -> str:
        pts = [(b["avg_confidence"], b["accuracy"]) for b in summary["bins"] if b["count"] > 0]
        if not pts:
            return ""
        coord = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in pts)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        circles = "\n".join(
            f'  <circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="3.5" fill="{color}"/>' for x, y in pts
        )
        return (f'  <polyline fill="none" stroke="{color}" stroke-width="2.2"{dash_attr} points="{coord}"/>\n'
                + circles)

    max_cnt = max((b["count"] for b in after["bins"]), default=1) or 1
    bars = []
    for b in after["bins"]:
        bx = sx(b["low"]) + 2
        bw = max(2.0, sx(b["high"]) - sx(b["low"]) - 4)
        bh = (b["count"] / max_cnt) * hist_h
        by = hist_top + hist_h - bh
        bars.append(f'  <rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" fill="#93c5fd" opacity="0.8"/>')

    grid = []
    for tick in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
        gx, gy = sx(tick), sy(tick)
        grid.append(f'  <line x1="{pad_l}" y1="{gy:.1f}" x2="{pad_l + plot_w}" y2="{gy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        grid.append(f'  <text x="{pad_l - 8}" y="{gy + 4:.1f}" text-anchor="end" font-size="11" fill="#475569">{tick:.1f}</text>')
        grid.append(f'  <text x="{gx:.1f}" y="{hist_top + hist_h + 16}" text-anchor="middle" font-size="11" fill="#475569">{tick:.1f}</text>')

    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="system-ui, -apple-system, sans-serif">',
        f'  <rect width="{w}" height="{h}" fill="#ffffff"/>',
        f'  <text x="{pad_l}" y="26" font-size="14" font-weight="600" fill="#0f172a">{title}</text>',
        *grid,
        f'  <rect x="{pad_l}" y="{pad_t}" width="{plot_w}" height="{plot_h}" fill="none" stroke="#94a3b8"/>',
        f'  <line x1="{sx(0):.1f}" y1="{sy(0):.1f}" x2="{sx(1):.1f}" y2="{sy(1):.1f}" stroke="#94a3b8" stroke-dasharray="4,4"/>',
        polyline(before, "#64748b", dash="5,3"),
        polyline(after, "#2563eb"),
        f'  <rect x="{pad_l}" y="{hist_top}" width="{plot_w}" height="{hist_h}" fill="none" stroke="#cbd5e1"/>',
        *bars,
        f'  <text x="{pad_l + plot_w / 2:.1f}" y="{h - 8}" text-anchor="middle" font-size="12" fill="#334155">Độ tin cậy dự đoán (Confidence)</text>',
        f'  <text x="16" y="{pad_t + plot_h / 2:.1f}" text-anchor="middle" font-size="12" fill="#334155" transform="rotate(-90 16 {pad_t + plot_h / 2:.1f})">Độ chính xác thực tế</text>',
        f'  <text x="{pad_l + 10}" y="{pad_t + 20}" font-size="11" fill="#475569">Trước hiệu chỉnh: ECE={before["ece"]:.4f}, Brier={before["brier"]:.4f}</text>',
        f'  <text x="{pad_l + 10}" y="{pad_t + 36}" font-size="11" fill="#1d4ed8">Sau temperature scaling (T={temperature:.2f}): ECE={after["ece"]:.4f}, Brier={after["brier"]:.4f}</text>',
        "</svg>",
        "",
    ])
