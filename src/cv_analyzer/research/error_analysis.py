"""Structured error analysis for thesis §3.8.

Categorizes out-of-fold prediction errors across models into the priority buckets of thesis §3.8:
1. Severe ordinal errors (|pred - gold| >= 2)
2. False high evidence (gold == 0 -> pred >= 2: 0 -> Intermediate/Advanced)
3. False basic evidence (gold == 0 -> pred == 1: 0 -> Basic)
4. Keyword-listing shortcut errors (gold == 0, pred >= 1, and Tier 0 sees weak/list hits only with no strong action hit)
5. Missed evidence (gold >= 1 -> pred == 0) and under-leveled high competence (gold >= 2 -> pred == 1)

Writes error-analysis.json and error-analysis.md inside the target run directory (under data/cv-private/
because representative cases quote de-identified CV text).

Usage: python -m cv_analyzer.research.error_analysis RUN_DIR [--manifest PATH] [--splits-dir PATH] [--lexicon PATH]
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from . import baselines, compare, tier0
from .dataset import GROUP_NAMES_VI, GROUPS
from .eval.data import DevSet, load_dev


def analyze_model(
    dev: DevSet,
    levels: np.ndarray,
    confidence: np.ndarray,
    tier0_analysed: list[dict[str, dict]],
    *,
    max_cases: int = 12,
) -> dict[str, Any]:
    """Analyze repeat-0 (or modal across repeats) predictions of one model into §3.8 error buckets."""
    # Use the first repeat for deterministic case inspection; compute rates averaged across all repeats.
    n_repeats, n_docs, n_groups = levels.shape
    counts = Counter()
    by_group_severe = Counter()
    by_group_shortcut = Counter()
    cases: dict[str, list[dict[str, Any]]] = {
        "severe_gap_ge2": [],
        "false_high_0_to_23": [],
        "shortcut_keyword_list": [],
        "missed_high_23_to_0": [],
    }

    for r in range(n_repeats):
        for i, rec in enumerate(dev.records):
            text = rec.get("text") or ""
            lang = (rec.get("languages") or {}).get("primary") or "und"
            for g_i, g in enumerate(GROUPS):
                gold = int(dev.labels[i, g_i])
                pred = int(levels[r, i, g_i])
                conf = float(confidence[r, i, g_i])
                if gold == pred:
                    counts["exact"] += 1
                    continue
                counts["total_errors"] += 1
                gap = abs(pred - gold)
                t0_g = tier0_analysed[i][g]
                has_weak_only = bool(t0_g["weak"]) and not bool(t0_g["hits"])

                def _case() -> dict[str, Any]:
                    weak_snippets = [text[h.start:h.end].strip()[:180] for h in t0_g["weak"][:2]]
                    gold_snippets = [
                        text[int(s["start"]):int(s["end"])].strip()[:180]
                        for s in ((rec.get("gold") or {}).get(g, {}).get("spans") or [])[:2]
                    ]
                    return {
                        "doc_id": rec["id"],
                        "language": lang,
                        "group": g,
                        "gold": gold,
                        "pred": pred,
                        "confidence": round(conf, 4),
                        "weak_only_in_tier0": has_weak_only,
                        "weak_snippets": weak_snippets,
                        "gold_snippets": gold_snippets,
                    }

                if gap >= 2:
                    counts["severe_gap_ge2"] += 1
                    by_group_severe[g] += 1
                    if r == 0:
                        cases["severe_gap_ge2"].append(_case())
                if gold == 0 and pred >= 2:
                    counts["false_high_0_to_23"] += 1
                    if r == 0:
                        cases["false_high_0_to_23"].append(_case())
                if gold == 0 and pred == 1:
                    counts["false_basic_0_to_1"] += 1
                if gold == 0 and pred >= 1 and has_weak_only:
                    counts["shortcut_keyword_list"] += 1
                    by_group_shortcut[g] += 1
                    if r == 0:
                        cases["shortcut_keyword_list"].append(_case())
                if gold >= 1 and pred == 0:
                    counts["missed_evidence"] += 1
                    if gold >= 2 and r == 0:
                        cases["missed_high_23_to_0"].append(_case())
                if gold >= 2 and pred == 1:
                    counts["underleveled_high"] += 1

    total_cells = n_repeats * n_docs * n_groups
    for k in cases:
        cases[k].sort(key=lambda c: (-abs(c["pred"] - c["gold"]), -c["confidence"], c["doc_id"]))
        cases[k] = cases[k][:max_cases]

    return {
        "total_cells": total_cells,
        "repeats": n_repeats,
        "counts_per_repeat": {k: round(v / n_repeats, 2) for k, v in counts.items()},
        "rates": {
            "error_rate": round(counts["total_errors"] / total_cells, 4),
            "severe_gap_ge2_rate": round(counts["severe_gap_ge2"] / total_cells, 4),
            "false_high_0_to_23_rate": round(counts["false_high_0_to_23"] / total_cells, 4),
            "shortcut_keyword_list_rate": round(counts["shortcut_keyword_list"] / total_cells, 4),
            "missed_evidence_rate": round(counts["missed_evidence"] / total_cells, 4),
        },
        "severe_by_group_per_repeat": {g: round(by_group_severe[g] / n_repeats, 2) for g in GROUPS},
        "shortcut_by_group_per_repeat": {g: round(by_group_shortcut[g] / n_repeats, 2) for g in GROUPS},
        "cases": cases,
    }


def render_markdown(report: dict[str, Any]) -> str:
    cells = report["documents"] * len(GROUPS)
    lines = [
        "# Phân tích lỗi chi tiết (§3.8)",
        "",
        f"Bộ dữ liệu: `{report['dataset']}` ({report['documents']} CV; {cells:,} ô CV × nhóm mỗi lượt).".replace(",", "."),
        "",
        f"## Tổng hợp số lỗi trung bình mỗi lượt lặp (trên {cells:,} ô)".replace(",", "."),
        "",
        "| Mô hình | Tổng lỗi | Lệch ≥ 2 mức | 0 → Interm/Adv | 0 → Basic | Lỗi shortcut (chỉ liệt kê công cụ) | Bỏ sót bằng chứng (≥1 → 0) |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, info in report["models"].items():
        c = info["counts_per_repeat"]
        lines.append(
            f"| {name} | {c.get('total_errors', 0):.1f} | {c.get('severe_gap_ge2', 0):.1f} | "
            f"{c.get('false_high_0_to_23', 0):.1f} | {c.get('false_basic_0_to_1', 0):.1f} | "
            f"{c.get('shortcut_keyword_list', 0):.1f} | {c.get('missed_evidence', 0):.1f} |"
        )

    lines += ["", "## Phân bố lỗi nghiêm trọng (lệch ≥ 2 mức) theo nhóm năng lực", "",
              "| Mô hình | " + " | ".join(GROUP_NAMES_VI[g] for g in GROUPS) + " |",
              "|---|" + "---|" * len(GROUPS)]
    for name, info in report["models"].items():
        lines.append(f"| {name} | " + " | ".join(f"{info['severe_by_group_per_repeat'][g]:.1f}" for g in GROUPS) + " |")

    for name, info in report["models"].items():
        severe = info["cases"]["severe_gap_ge2"]
        shortcut = info["cases"]["shortcut_keyword_list"]
        if not severe and not shortcut:
            continue
        lines += ["", f"## Ca lỗi tiêu biểu — `{name}`"]
        if severe:
            lines += ["", "### Lệch ≥ 2 mức (repeat 0)", ""]
            for c in severe[:6]:
                snip = "; ".join(c["gold_snippets"] or c["weak_snippets"]) or "(không trích đoạn)"
                lines.append(
                    f"- `{c['doc_id'][:8]}` ({c['language']}) · **{c['group']}**: gold={c['gold']} → pred={c['pred']} "
                    f"(conf={c['confidence']:.2f}) — {snip}"
                )
        if shortcut:
            lines += ["", "### Lỗi shortcut từ khóa (gold=0, pred≥1, chỉ có tín hiệu yếu/liệt kê)", ""]
            for c in shortcut[:6]:
                snip = "; ".join(c["weak_snippets"]) or "(tín hiệu yếu)"
                lines.append(
                    f"- `{c['doc_id'][:8]}` ({c['language']}) · **{c['group']}**: gold=0 → pred={c['pred']} "
                    f"(conf={c['confidence']:.2f}) — {snip}"
                )
    return "\n".join(lines) + "\n"


def run_error_analysis(dev: DevSet, run_dir: Path, lexicon_path: Path, *, models: list[str] | None = None) -> dict[str, Any]:
    run = compare.load_run(run_dir)
    lex = tier0.Lexicon.load(lexicon_path)
    t0_analysed = [tier0.analyse(rec, lex) for rec in dev.records]
    target_models = models or sorted(run["predictions"])
    out_models = {}
    for name in target_models:
        if name not in run["predictions"]:
            continue
        levels, conf = compare.arrays(run, name, dev.ids)
        out_models[name] = analyze_model(dev, levels, conf, t0_analysed)
    return {"dataset": dev.version, "documents": len(dev.records), "run_dir": run_dir.name, "models": out_models}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--manifest", type=Path, default=Path("data/cv-dataset/cvds-v2/manifest.json"))
    parser.add_argument("--splits-dir", type=Path, default=Path("data/cv-private/cvds-v2"))
    parser.add_argument("--lexicon", type=Path, default=Path("data/dictionary/cv-lexicon-v1.yaml"))
    parser.add_argument("--models", nargs="*", default=None)
    args = parser.parse_args()

    dev = load_dev(baselines._path(str(args.manifest)), baselines._path(str(args.splits_dir)))
    report = run_error_analysis(dev, args.run_dir, baselines._path(str(args.lexicon)), models=args.models)
    (args.run_dir / "error-analysis.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md = render_markdown(report)
    (args.run_dir / "error-analysis.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
