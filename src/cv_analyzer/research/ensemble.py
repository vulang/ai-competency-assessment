"""OOF ensemble/stacking, probability calibration, two-condition abstention, and Table 3.8 (thesis §2.11, §3.8).

Reads out-of-fold predictions from finished Phase 5–7 runs (verifying identical manifest, folds,
seeds, and Tier 0 reference), trains ordinal cumulative logistic stackers strictly inside each outer
fold (both an offline/fallback ensemble without LLM and a full ensemble including Tier 3 + Branch E),
applies OOF temperature scaling, evaluates two-condition abstention (confidence < tau OR missing valid
evidence span), selects tau on the validation coverage–accuracy curve, and writes Table 3.8.

Usage: python -m cv_analyzer.research.ensemble CONFIG.yaml [--out DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from sklearn.linear_model import LogisticRegression

from . import baselines, calibration, compare, tier0
from .dataset import GROUPS
from .eval import metrics
from .eval.data import DevSet, load_dev
from .eval.folds import fold_sha256, repeated_folds
from .tier1 import LEVELS


def _has_spans_from_tier0(dev: DevSet, lexicon_path: Path) -> np.ndarray:
    """Boolean array (documents, 7): True when Tier 0 found >= 1 supporting hit."""
    lex = tier0.Lexicon.load(lexicon_path)
    out = np.zeros((len(dev.records), len(GROUPS)), dtype=bool)
    for i, rec in enumerate(dev.records):
        analysed = tier0.analyse(rec, lex)
        for g_i, g in enumerate(GROUPS):
            out[i, g_i] = len(analysed[g]["hits"]) > 0
    return out


def _has_spans_from_tier3(run_dir: Path, mode: str, ids: list[str]) -> tuple[np.ndarray, float | None]:
    """Boolean array (repeats, documents, 7) of whether Tier 3 found >= 1 aligned quote, plus mean latency/CV."""
    calls_path = run_dir / "calls.jsonl"
    if not calls_path.exists():
        return np.zeros((1, len(ids), len(GROUPS)), dtype=bool), None
    by_repeat: dict[int, dict[str, list[bool]]] = {}
    latencies: list[float] = []
    with calls_path.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row.get("mode") != mode:
                continue
            r = int(row["repeat"])
            groups = row.get("groups") or {}
            by_repeat.setdefault(r, {})[row["id"]] = [bool((groups.get(g) or {}).get("spans")) for g in GROUPS]
            if row.get("latency_s") is not None:
                latencies.append(float(row["latency_s"]))
    if not by_repeat:
        return np.zeros((1, len(ids), len(GROUPS)), dtype=bool), None
    arr = np.array([[by_repeat[r].get(doc_id, [False] * len(GROUPS)) for doc_id in ids]
                    for r in sorted(by_repeat)], dtype=bool)
    mean_lat = float(np.mean(latencies)) if latencies else None
    return arr, mean_lat


def _has_spans_from_predictions(run_dir: Path, model: str, ids: list[str]) -> np.ndarray | None:
    """Extract boolean (repeats, documents, 7) from a predictions.jsonl that includes a `spans` field (e.g. Branch E)."""
    by_repeat: dict[int, dict[str, list[bool]]] = {}
    found_any = False
    with (run_dir / "predictions.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row.get("model") != model or "spans" not in row:
                continue
            found_any = True
            r = int(row["repeat"])
            sp = row["spans"] or {}
            by_repeat.setdefault(r, {})[row["id"]] = [bool(sp.get(g)) for g in GROUPS]
    if not found_any:
        return None
    return np.array([[by_repeat[r].get(doc_id, [False] * len(GROUPS)) for doc_id in ids]
                     for r in sorted(by_repeat)], dtype=bool)


def _repeat_slice(arr: np.ndarray, r: int) -> np.ndarray:
    return arr[r % len(arr)]


def _build_cell_features(
    member_names: list[str],
    member_data: dict[str, dict[str, np.ndarray]],
    doc_indices: np.ndarray,
    repeat_idx: int,
) -> np.ndarray:
    """Feature matrix of shape (len(doc_indices) * 7, F) for pooled ordinal stacking."""
    n_docs = len(doc_indices)
    n_groups = len(GROUPS)
    feats_per_member = []
    for name in member_names:
        lvl = _repeat_slice(member_data[name]["levels"], repeat_idx)[doc_indices]  # (D, 7)
        conf = _repeat_slice(member_data[name]["confidence"], repeat_idx)[doc_indices]  # (D, 7)
        has_sp = _repeat_slice(member_data[name]["has_span"], repeat_idx)[doc_indices].astype(float)
        p_ev = np.where(lvl >= 1, conf, 1.0 - conf)
        member_feat = np.stack([
            lvl.astype(float) / 3.0,
            (lvl >= 1).astype(float),
            (lvl >= 2).astype(float),
            (lvl >= 3).astype(float),
            conf,
            p_ev,
            has_sp,
        ], axis=-1)  # (D, 7, 7)
        feats_per_member.append(member_feat)

    group_eye = np.broadcast_to(np.eye(n_groups, dtype=float)[None, :, :], (n_docs, n_groups, n_groups))
    combined = np.concatenate([*feats_per_member, group_eye], axis=-1)
    return combined.reshape(n_docs * n_groups, -1)


def fit_ordinal_stacker(
    X: np.ndarray,
    y: np.ndarray,
    *,
    C: float = 0.5,
    min_support: int = 3,
    class_weight: str | None = None,
) -> list[tuple[str, Any]]:
    """Fit 3 cumulative binary logistic models P(y >= 1), P(y >= 2), P(y >= 3)."""
    parts = []
    y_flat = y.ravel()
    for k in range(1, LEVELS):
        pos = (y_flat >= k).astype(int)
        if min(int(pos.sum()), int(len(pos) - pos.sum())) < min_support:
            parts.append(("constant", float(pos.mean())))
        else:
            clf = LogisticRegression(alpha=1.0 / C, class_weight=class_weight, max_iter=2000)
            clf.fit(X, pos)
            parts.append(("fitted", clf))
    return parts


def predict_ordinal_stacker(parts: list[tuple[str, Any]], X: np.ndarray, n_docs: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (levels, confidence, proba4) with shapes (D, 7), (D, 7), (D, 7, 4)."""
    n_rows = X.shape[0]
    at_least = np.column_stack([
        np.full(n_rows, val, dtype=float) if kind == "constant" else val.predict_proba(X)[:, 1]
        for kind, val in parts
    ])
    at_least = np.minimum.accumulate(at_least, axis=1)
    bounds = np.concatenate([np.ones((n_rows, 1)), at_least, np.zeros((n_rows, 1))], axis=1)
    proba4 = np.clip(bounds[:, :-1] - bounds[:, 1:], 0.0, 1.0)
    levels = (at_least >= 0.5).sum(axis=1)
    conf = proba4[np.arange(n_rows), levels]
    return (
        levels.reshape(n_docs, len(GROUPS)).astype(int),
        conf.reshape(n_docs, len(GROUPS)),
        proba4.reshape(n_docs, len(GROUPS), LEVELS),
    )


def oof_stack(
    member_names: list[str],
    member_data: dict[str, dict[str, np.ndarray]],
    true_labels: np.ndarray,
    splits: list[list[tuple[np.ndarray, np.ndarray]]],
    *,
    C: float = 0.5,
    min_support: int = 3,
    class_weight: str | None = None,
) -> dict[str, Any]:
    """Train and evaluate an OOF ordinal stacker strictly inside each outer fold of repeated k-fold."""
    n_repeats = len(splits)
    n_docs, n_groups = true_labels.shape
    oof_levels = np.zeros((n_repeats, n_docs, n_groups), dtype=int)
    oof_conf = np.zeros((n_repeats, n_docs, n_groups), dtype=float)
    oof_proba = np.zeros((n_repeats, n_docs, n_groups, LEVELS), dtype=float)
    oof_has_span = np.zeros((n_repeats, n_docs, n_groups), dtype=bool)

    for r, repeat_splits in enumerate(splits):
        # Union of valid evidence spans across any evidence-bearing member model.
        union_span = np.zeros((n_docs, n_groups), dtype=bool)
        for name in member_names:
            union_span |= _repeat_slice(member_data[name]["has_span"], r)
        oof_has_span[r] = union_span

        for train_idx, test_idx in repeat_splits:
            X_tr = _build_cell_features(member_names, member_data, train_idx, r)
            X_te = _build_cell_features(member_names, member_data, test_idx, r)
            parts = fit_ordinal_stacker(X_tr, true_labels[train_idx], C=C, min_support=min_support,
                                        class_weight=class_weight)
            lvl, conf, p4 = predict_ordinal_stacker(parts, X_te, len(test_idx))
            oof_levels[r, test_idx] = lvl
            oof_conf[r, test_idx] = conf
            oof_proba[r, test_idx] = p4

    # Final stacker fit on all development documents for model bundle export.
    all_idx = np.arange(n_docs)
    X_all = _build_cell_features(member_names, member_data, all_idx, 0)
    final_parts = fit_ordinal_stacker(X_all, true_labels, C=C, min_support=min_support, class_weight=class_weight)
    return {
        "levels": oof_levels,
        "confidence": oof_conf,
        "proba": oof_proba,
        "has_span": oof_has_span,
        "members": list(member_names),
        "final_parts": final_parts,
    }


# --- Two-condition abstention (§2.11) ---

def apply_abstention(
    levels: np.ndarray,
    calibrated_conf: np.ndarray,
    has_valid_span: np.ndarray,
    tau: float,
    *,
    require_span: bool = True,
) -> dict[str, np.ndarray]:
    """Two-condition abstention: abstain when calibrated_conf < tau OR (level >= 1 and no valid span).

    Returns:
      abstained: boolean mask (cells routed to NEEDS_REVIEW)
      cond_low_conf: boolean mask for condition 1
      cond_no_span: boolean mask for condition 2
      conservative_levels: levels with abstained positive predictions downgraded to 0 (never forced to Basic)
    """
    cond_low_conf = calibrated_conf < float(tau)
    cond_no_span = (levels >= 1) & (~has_valid_span) if require_span else np.zeros_like(levels, dtype=bool)
    abstained = cond_low_conf | cond_no_span
    conservative = np.where(abstained & (levels >= 1), 0, levels)
    return {
        "abstained": abstained,
        "cond_low_conf": cond_low_conf,
        "cond_no_span": cond_no_span,
        "conservative_levels": conservative,
    }


def selective_metrics(
    true_labels: np.ndarray,
    pred_labels: np.ndarray,
    abstained: np.ndarray,
) -> dict[str, float]:
    """Evaluate exact accuracy, MAE, and false-evidence rate on the covered (non-abstained) cells."""
    covered = ~abstained
    total = int(abstained.size)
    kept = int(covered.sum())
    coverage = kept / total if total else 0.0
    if kept == 0:
        return {"coverage": 0.0, "selective_accuracy": 0.0, "selective_mae": 0.0, "selective_fer": 0.0}
    t = true_labels[covered]
    p = pred_labels[covered]
    zero_t = t == 0
    fer = float(np.sum(zero_t & (p >= 1)) / zero_t.sum()) if zero_t.sum() else 0.0
    return {
        "coverage": round(coverage, 4),
        "selective_accuracy": round(float((t == p).mean()), 4),
        "selective_mae": round(float(np.abs(t - p).mean()), 4),
        "selective_fer": round(fer, 4),
    }


def abstention_curve(
    true_labels: np.ndarray,
    pred_labels: np.ndarray,
    calibrated_conf: np.ndarray,
    has_valid_span: np.ndarray,
    taus: list[float],
    *,
    require_span: bool = True,
) -> list[dict[str, float]]:
    """Sweep tau across all repeats and return the coverage–accuracy–FER trade-off curve."""
    tiled_true = np.broadcast_to(true_labels[None, :, :], pred_labels.shape)
    rows = []
    for tau in taus:
        ab = apply_abstention(pred_labels, calibrated_conf, has_valid_span, tau, require_span=require_span)
        sel = selective_metrics(tiled_true, pred_labels, ab["abstained"])
        rows.append({
            "tau": round(float(tau), 3),
            **sel,
            "low_conf_rate": round(float(ab["cond_low_conf"].mean()), 4),
            "no_span_rate": round(float(ab["cond_no_span"].mean()), 4),
        })
    return rows


def select_tau_oof(
    true_labels: np.ndarray,
    pred_labels: np.ndarray,
    calibrated_conf: np.ndarray,
    has_valid_span: np.ndarray,
    splits: list[list[tuple[np.ndarray, np.ndarray]]],
    *,
    taus: list[float],
    target_accuracy: float = 0.96,
    min_coverage: float = 0.70,
    require_span: bool = True,
) -> dict[str, Any]:
    """Select tau strictly inside each training fold (OOF) and report held-out selective performance."""
    repeats = pred_labels.shape[0]
    oof_abstained = np.zeros_like(pred_labels, dtype=bool)
    oof_conservative = np.zeros_like(pred_labels, dtype=int)
    chosen_taus: list[float] = []

    def _pick_tau(t: np.ndarray, p: np.ndarray, c: np.ndarray, s: np.ndarray) -> float:
        # Pick the lowest tau (highest coverage) meeting target_accuracy and min_coverage;
        # fallback to maximizing selective_accuracy * sqrt(coverage) above min_coverage.
        best_meeting = None
        best_utility, best_fallback = -1.0, taus[0]
        for tau in sorted(taus):
            ab = apply_abstention(p, c, s, tau, require_span=require_span)
            sel = selective_metrics(t, p, ab["abstained"])
            if sel["coverage"] < min_coverage:
                continue
            if sel["selective_accuracy"] >= target_accuracy and best_meeting is None:
                best_meeting = float(tau)
            utility = sel["selective_accuracy"] * np.sqrt(sel["coverage"]) - 0.5 * sel["selective_fer"]
            if utility > best_utility:
                best_utility, best_fallback = utility, float(tau)
        return best_meeting if best_meeting is not None else best_fallback

    for r in range(repeats):
        fold_splits = splits[r] if r < len(splits) else splits[0]
        for train_idx, test_idx in fold_splits:
            tau_f = _pick_tau(
                true_labels[train_idx],
                pred_labels[r, train_idx],
                calibrated_conf[r, train_idx],
                has_valid_span[r, train_idx],
            )
            chosen_taus.append(tau_f)
            ab_te = apply_abstention(
                pred_labels[r, test_idx],
                calibrated_conf[r, test_idx],
                has_valid_span[r, test_idx],
                tau_f,
                require_span=require_span,
            )
            oof_abstained[r, test_idx] = ab_te["abstained"]
            oof_conservative[r, test_idx] = ab_te["conservative_levels"]

    tiled_true = np.broadcast_to(true_labels[None, :, :], pred_labels.shape)
    final_tau = _pick_tau(tiled_true, pred_labels, calibrated_conf, has_valid_span)
    oof_sel = selective_metrics(tiled_true, pred_labels, oof_abstained)
    return {
        "oof_tau_median": round(float(np.median(chosen_taus)), 3) if chosen_taus else final_tau,
        "oof_tau_values": chosen_taus,
        "final_tau": round(final_tau, 3),
        "oof_selective": oof_sel,
        "oof_abstained": oof_abstained,
        "oof_conservative_levels": oof_conservative,
        "curve": abstention_curve(true_labels, pred_labels, calibrated_conf, has_valid_span, taus,
                                  require_span=require_span),
    }


def _fmt_sec(sec: float | None) -> str:
    if sec is None:
        return "—"
    if sec < 0.01:
        return f"{sec * 1000:.1f} ms"
    if sec < 1.0:
        return f"{sec * 1000:.0f} ms"
    return f"{sec:.2f} s"


def table_3_8(result: dict, rows_spec: list[dict[str, Any]]) -> str:
    lines = [
        "| Mô hình | Macro-F1 | QWK | MAE | Coverage | Thời gian/CV |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows_spec:
        name = row["name"]
        if name not in result["models"]:
            continue
        m = result["models"][name]["metrics"]
        ci = result["models"][name]["ci95"]
        cov = result["abstention"].get(name, {}).get("oof_selective", {}).get("coverage", 1.0)
        sec = result["timings"].get(name)
        f1_str = f"{m['macro_f1']['mean']:.2f} ({m['macro_f1_learnable']['mean']:.2f})"
        qwk_str = f"{m['qwk']['mean']:.2f} ({ci['qwk'][0]:.2f}–{ci['qwk'][1]:.2f})"
        mae_str = f"{m['mae']['mean']:.2f}"
        lines.append(f"| {row['label']} | {f1_str} | {qwk_str} | {mae_str} | {cov * 100:.1f}% | {_fmt_sec(sec)} |")
    lines += [
        "",
        f"- {result['dataset']}: {result['documents']} CV phát triển (OOF 5-fold × 5-seed, fold hash `{result['folds_sha256'][:12]}`); tập test khóa chưa được mở.",
        "- Cột Macro-F1 ghi: trung bình 7 nhóm (trong ngoặc là trung bình 5 nhóm học được `macro_f1_learnable`).",
        "- Coverage là tỷ lệ ô CV × nhóm được trả lời tự động sau cơ chế abstention hai điều kiện (độ tin cậy hiệu chỉnh ≥ τ và có ≥ 1 span hợp lệ khi mức ≥ 1).",
    ]
    return "\n".join(lines) + "\n"


def table_3_8_latex(result: dict, rows_spec: list[dict[str, Any]]) -> str:
    lines = [
        r"\begin{tabular}{llllll}",
        r"\hline",
        r"Mô hình & Macro-F1 (7g / 5g) & QWK & MAE & Coverage & Thời gian/CV \\",
        r"\hline",
    ]
    for row in rows_spec:
        name = row["name"]
        if name not in result["models"]:
            continue
        m = result["models"][name]["metrics"]
        cov = result["abstention"].get(name, {}).get("oof_selective", {}).get("coverage", 1.0)
        sec = _fmt_sec(result["timings"].get(name))
        f1_s = f"{m['macro_f1']['mean']:.2f} / {m['macro_f1_learnable']['mean']:.2f}".replace(".", ",")
        qwk_s = f"{m['qwk']['mean']:.2f}".replace(".", ",")
        mae_s = f"{m['mae']['mean']:.2f}".replace(".", ",")
        cov_s = f"{cov * 100:.1f}\\%".replace(".", ",")
        lines.append(f"{row['label']} & {f1_s} & {qwk_s} & {mae_s} & {cov_s} & {sec} \\\\")
    lines += [r"\hline", r"\end{tabular}"]
    return "\n".join(lines) + "\n"


def run_ensemble(dev: DevSet, runs: dict[str, dict], config: dict, *, run_dir: Path) -> dict[str, Any]:
    ev_cfg = config["evaluation"]
    splits = repeated_folds(dev.labels, dev.groups, ev_cfg["folds"], ev_cfg["seeds"])
    f_hash = compare.check(dev, runs, ev_cfg)
    assert f_hash == fold_sha256(splits, dev.ids)

    lexicon_path = baselines._path(config["tier0"]["lexicon"])
    tier0_spans = _has_spans_from_tier0(dev, lexicon_path)[None, :, :]  # (1, D, 7)

    # Load base member models with levels, confidences, span availability, and per-CV timings.
    member_data: dict[str, dict[str, np.ndarray]] = {}
    timings: dict[str, float | None] = {}
    for entry in config["base_models"]:
        name = entry["name"]
        run_key = entry["run"]
        if run_key not in runs:
            if entry.get("optional"):
                continue
            raise ValueError(f"Missing required run {run_key!r} for model {name!r}")
        run = runs[run_key]
        if entry["model"] not in run["predictions"]:
            if entry.get("optional"):
                continue
            raise ValueError(f"Model {entry['model']!r} not found in run {run_key!r}")
        levels, conf = compare.arrays(run, entry["model"], dev.ids)

        # Resolve span availability per model.
        has_span: np.ndarray
        timing: float | None = entry.get("seconds_per_cv")
        if entry.get("span_source") == "tier0":
            has_span = np.broadcast_to(tier0_spans, levels.shape).copy()
        elif entry.get("span_source") == "tier3":
            sp, lat = _has_spans_from_tier3(run["dir"], entry.get("tier3_mode", "zero_shot"), dev.ids)
            has_span = sp if sp.shape == levels.shape else np.broadcast_to(sp[:1], levels.shape).copy()
            if timing is None:
                timing = lat
        elif entry.get("span_source") == "predictions":
            sp = _has_spans_from_predictions(run["dir"], entry["model"], dev.ids)
            has_span = sp if sp is not None else np.zeros_like(levels, dtype=bool)
            if timing is None and entry["model"] in (run["result"].get("variants") or {}):
                timing = run["result"]["variants"][entry["model"]].get("seconds_per_cv")
        else:
            # End-to-end classifiers without native span output (Tier 1, Tier 2) have no span of their own.
            has_span = np.zeros_like(levels, dtype=bool)

        member_data[name] = {"levels": levels, "confidence": conf, "has_span": has_span}
        timings[name] = timing

    # Train OOF stacking ensembles defined in config.
    stack_cfg = config.get("ensembles") or {}
    stack_C = float(stack_cfg.get("C", 0.5))
    stack_min_support = int(stack_cfg.get("min_support", 3))
    stack_weight = stack_cfg.get("class_weight", None)
    trained_ensembles: dict[str, dict[str, Any]] = {}
    for ens_name, ens_spec in (stack_cfg.get("definitions") or {}).items():
        members = [m for m in ens_spec["members"] if m in member_data]
        if len(members) < 2:
            continue
        stacked = oof_stack(members, member_data, dev.labels, splits, C=stack_C, min_support=stack_min_support,
                            class_weight=stack_weight)
        trained_ensembles[ens_name] = stacked
        member_data[ens_name] = {
            "levels": stacked["levels"],
            "confidence": stacked["confidence"],
            "has_span": stacked["has_span"],
        }
        member_times = [timings[m] for m in members if timings.get(m) is not None]
        timings[ens_name] = round(float(sum(member_times)), 4) if member_times else None

    # Also build evidence-gated Tier 3 (Tier 3 predictions paired with Tier 3 ∪ Branch E / Tier 0 valid spans).
    if "tier3-zero_shot" in member_data:
        t3 = member_data["tier3-zero_shot"]
        extra_span = np.zeros_like(t3["has_span"], dtype=bool)
        for sp_name in ("branch-e", "tier0"):
            if sp_name in member_data:
                extra_span |= np.broadcast_to(member_data[sp_name]["has_span"][:1], t3["has_span"].shape)
        member_data["tier3-evidence-gated"] = {
            "levels": t3["levels"].copy(),
            "confidence": t3["confidence"].copy(),
            "has_span": t3["has_span"] | extra_span,
        }
        timings["tier3-evidence-gated"] = timings.get("tier3-zero_shot")

    # OOF temperature calibration & two-condition abstention for every evaluated model.
    cal_cfg = config.get("calibration") or {}
    n_bins = int(cal_cfg.get("bins", 10))
    ab_cfg = config.get("abstention") or {}
    taus = [float(x) for x in ab_cfg.get("tau_grid", [0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95])]
    target_acc = float(ab_cfg.get("target_accuracy", 0.96))
    min_cov = float(ab_cfg.get("min_coverage", 0.70))

    calibration_out: dict[str, Any] = {}
    abstention_out: dict[str, Any] = {}
    eval_models: dict[str, dict[str, Any]] = {}
    svg_dir = run_dir / "reliability"
    svg_dir.mkdir(parents=True, exist_ok=True)

    for name, data in member_data.items():
        cal = calibration.oof_calibrate(data["confidence"], dev.labels, data["levels"], splits, n_bins=n_bins)
        calibration_out[name] = {
            "before": cal["before"],
            "after": cal["after"],
            "oof_temperature_mean": cal["oof_temperature_mean"],
            "oof_temperature_sd": cal["oof_temperature_sd"],
            "final_temperature": cal["final_temperature"],
        }
        svg = calibration.reliability_svg(f"Reliability diagram — {name}", cal["before"], cal["after"], cal["final_temperature"])
        (svg_dir / f"{name}.svg").write_text(svg, encoding="utf-8")

        require_span = name in ("tier0", "branch-e", "tier3-zero_shot", "tier3-evidence-gated") or name in trained_ensembles
        ab = select_tau_oof(
            dev.labels,
            data["levels"],
            cal["calibrated"],
            data["has_span"],
            splits,
            taus=taus,
            target_accuracy=target_acc,
            min_coverage=min_cov,
            require_span=require_span,
        )
        abstention_out[name] = {
            "require_span": require_span,
            "oof_tau_median": ab["oof_tau_median"],
            "final_tau": ab["final_tau"],
            "oof_selective": ab["oof_selective"],
            "curve": ab["curve"],
        }

        eval_models[name] = {"levels": data["levels"], "confidence": cal["calibrated"], "params": None}
        # Also evaluate the conservative fallback-to-0 abstention variant for the main recommendation models.
        if name in ("tier3-evidence-gated", "ensemble-full", "ensemble-offline"):
            cons_name = f"{name}-abstain0"
            eval_models[cons_name] = {
                "levels": ab["oof_conservative_levels"],
                "confidence": cal["calibrated"],
                "params": None,
            }
            timings[cons_name] = timings.get(name)

    evaluated = baselines.evaluate(dev, eval_models, config)

    # Save OOF predictions of ensembles and calibrated confidences for downstream error_analysis & bundle packaging.
    with (run_dir / "predictions.jsonl").open("w", encoding="utf-8") as handle:
        for name in eval_models:
            levels = eval_models[name]["levels"]
            conf = eval_models[name]["confidence"]
            for r in range(len(levels)):
                for i, doc_id in enumerate(dev.ids):
                    handle.write(json.dumps({
                        "model": name,
                        "repeat": r,
                        "id": doc_id,
                        "levels": {g: int(levels[r, i, gi]) for gi, g in enumerate(GROUPS)},
                        "confidence": {g: round(float(conf[r, i, gi]), 4) for gi, g in enumerate(GROUPS)},
                    }, ensure_ascii=False) + "\n")

    return {
        "dataset": dev.version,
        "manifest_sha256": dev.manifest_sha256,
        "folds_sha256": f_hash,
        "documents": len(dev.records),
        "runs": {k: run["dir"].name for k, run in runs.items()},
        "timings": timings,
        "calibration": calibration_out,
        "abstention": abstention_out,
        "ensembles": {k: {"members": v["members"]} for k, v in trained_ensembles.items()},
        **evaluated,
    }


def _ensemble_details(result: dict) -> str:
    lines = [
        "# Ensemble, Calibration, and Abstention Details",
        "",
        "## Probability calibration (OOF temperature scaling, 10 bins)",
        "",
        "| Model | ECE before | ECE after | Brier before | Brier after | OOF T (mean ± SD) | Bundle T |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, cal in result["calibration"].items():
        lines.append(
            f"| {name} | {cal['before']['ece']:.4f} | {cal['after']['ece']:.4f} | "
            f"{cal['before']['brier']:.4f} | {cal['after']['brier']:.4f} | "
            f"{cal['oof_temperature_mean']:.2f} ± {cal['oof_temperature_sd']:.2f} | {cal['final_temperature']:.2f} |"
        )
    lines += [
        "",
        "## Two-condition abstention (OOF tau selection)",
        "",
        "| Model | Require span | OOF τ (median) | Bundle τ | Coverage | Selective Acc | Selective MAE | Selective FER |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, ab in result["abstention"].items():
        sel = ab["oof_selective"]
        lines.append(
            f"| {name} | {'yes' if ab['require_span'] else 'no'} | {ab['oof_tau_median']:.2f} | {ab['final_tau']:.2f} | "
            f"{sel['coverage']*100:.1f}% | {sel['selective_accuracy']*100:.2f}% | {sel['selective_mae']:.4f} | {sel['selective_fer']*100:.2f}% |"
        )
    lines.append("")
    lines.append(baselines.details(result, "All tiers and ensembles"))
    return "\n".join(lines)


def _log_mlflow(config: dict, run_dir: Path, result: dict, env: dict, run_name: str) -> None:
    import mlflow
    mlflow.set_tracking_uri(f"sqlite:///{baselines._path(config['mlflow']['database'])}")
    experiment = config["mlflow"]["experiment"]
    if mlflow.get_experiment_by_name(experiment) is None:
        mlflow.create_experiment(experiment, artifact_location=baselines._path(config["mlflow"]["artifacts"]).as_uri())
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=run_name):
        mlflow.set_tags({
            "dataset": result["dataset"],
            "git_commit": env.get("git_commit") or "",
            "folds_sha256": result["folds_sha256"][:16],
        })
        mlflow.log_params({
            "folds": config["evaluation"]["folds"],
            "seeds": str(config["evaluation"]["seeds"]),
            "stack_C": config.get("ensembles", {}).get("C", 0.5),
            "target_accuracy": config.get("abstention", {}).get("target_accuracy", 0.96),
        })
        for name, model in result["models"].items():
            with mlflow.start_run(run_name=name, nested=True):
                logged = {f"{m}_mean": v["mean"] for m, v in model["metrics"].items() if not np.isnan(v["mean"])}
                if name in result["calibration"]:
                    cal = result["calibration"][name]
                    logged["ece_before"] = cal["before"]["ece"]
                    logged["ece_after"] = cal["after"]["ece"]
                    logged["temperature"] = cal["final_temperature"]
                if name in result["abstention"]:
                    ab = result["abstention"][name]
                    logged["abstention_tau"] = ab["final_tau"]
                    logged["coverage"] = ab["oof_selective"]["coverage"]
                    logged["selective_accuracy"] = ab["oof_selective"]["selective_accuracy"]
                mlflow.log_metrics(logged)
        mlflow.log_artifacts(str(run_dir))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, help="parent directory for the run")
    args = parser.parse_args()

    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    started = datetime.now(timezone.utc)
    run_name = f"{started:%Y%m%dT%H%M%SZ}-{hashlib.sha256(config_text.encode()).hexdigest()[:8]}"
    run_dir = (args.out or baselines._path(config["output"])) / run_name
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "config.yaml").write_text(config_text, encoding="utf-8")

    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    runs = {}
    for key, path in config["runs"].items():
        if not path:
            continue
        p = baselines._path(path)
        if p.exists():
            runs[key] = compare.load_run(p)
        elif key != "branch_e":
            raise FileNotFoundError(f"Run directory {p} for {key!r} does not exist")

    env = baselines.environment()
    result = {"started_at": started.isoformat(), **run_ensemble(dev, runs, config, run_dir=run_dir)}
    (run_dir / "environment.json").write_text(json.dumps(env, indent=2), encoding="utf-8")
    (run_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float), encoding="utf-8")

    tbl_md = table_3_8(result, config["table_3_8"])
    tbl_tex = table_3_8_latex(result, config["table_3_8"])
    (run_dir / "table-3-8.md").write_text(tbl_md, encoding="utf-8")
    (run_dir / "table-3-8.tex").write_text(tbl_tex, encoding="utf-8")
    (run_dir / "details.md").write_text(_ensemble_details(result), encoding="utf-8")
    if config.get("mlflow"):
        _log_mlflow(config, run_dir, result, env, run_name)
    print(tbl_md)
    print(f"Run: {run_dir}")


if __name__ == "__main__":
    main()
