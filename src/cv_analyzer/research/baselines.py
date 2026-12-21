"""Run Tier 0 and Tier 1 on a locked dataset snapshot and write Table 3.4 (thesis §2.6, §2.7, §3.4).

One command, one YAML configuration: the development set (train + validation) of the manifest is
evaluated by repeated stratified group k-fold, one repeat per seed; Tier 1 chooses its features and
parameters by inner k-fold inside each outer fold (nested CV). The locked test set is not read.

The run directory holds config.yaml, environment.json (library versions, hardware, git commit),
results.json, predictions.jsonl (out-of-fold levels and confidences per document and repeat, no
text), explanations.json (n-grams, SHAP and proxy flags; it quotes CV text), table-3-4.md,
table-3-4.tex and details.md. Every run is also logged to MLflow. Keep both under data/cv-private/,
since explanations quote CV text.

Usage: python -m cv_analyzer.research.baselines CONFIG.yaml [--out DIR] [--jobs N]
"""
import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml
from joblib import Parallel, delayed

from . import explain as explain_
from . import tier0, tier1
from .dataset import GROUP_NAMES_VI, GROUPS, LEVEL_NAMES
from .eval import metrics
from .eval.data import load_dev, subgroup
from .eval.folds import repeated_folds

REPO = Path(__file__).resolve().parents[3]
TABLE_ROWS = {"tier0": "Từ điển + luật", "logreg": "TF-IDF + Logistic Regression",
              "linear_svm": "TF-IDF + Linear SVM", "xgboost": "TF-IDF + XGBoost"}
MIN_SUBGROUP = 10
ENCODING_VI = {"softmax": "softmax 4 lớp", "cumulative": "tích lũy 3 ngưỡng"}


def _path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else REPO / path


def environment() -> dict:
    from importlib.metadata import version
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO,
                                    capture_output=True, text=True).stdout.strip())
    except OSError:
        commit, dirty = None, None
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") if hasattr(os, "sysconf") else None
    return {
        "python": sys.version.split()[0], "platform": platform.platform(), "machine": platform.machine(),
        "processor": platform.processor(), "cpu_count": os.cpu_count(),
        "memory_gb": round(memory / 2 ** 30, 1) if memory else None,
        "libraries": {name: version(name) for name in ("numpy", "scipy", "scikit-learn", "xgboost", "PyYAML", "mlflow")},
        "git_commit": commit, "git_dirty": dirty,
    }


def _outer_task(texts, labels, groups, train, test, config, learnable, seed):
    result = tier1.nested([texts[i] for i in train], labels[train], groups[train], [texts[i] for i in test],
                          config, learnable, seed)
    return test, result


def run_tier1(texts: list[str], labels: np.ndarray, groups: np.ndarray, splits: list, config: dict,
              learnable: tuple[str, ...], seeds: list[int], jobs: int) -> dict:
    tasks = [(r, train, test) for r, repeat in enumerate(splits) for train, test in repeat]
    outputs = Parallel(n_jobs=jobs)(
        delayed(_outer_task)(texts, labels, groups, train, test, config, learnable, seeds[r]) for r, train, test in tasks)
    names = tier1.variants(config)
    shape = (len(splits), *labels.shape)
    result = {name: {"levels": np.zeros(shape, dtype=int), "confidence": np.zeros(shape), "params": []}
              for name in names}
    for (r, _, _), (test, output) in zip(tasks, outputs):
        for name in names:
            result[name]["levels"][r, test] = output[name]["levels"]
            result[name]["confidence"][r, test] = output[name]["confidence"]
            result[name]["params"].append(output[name]["params"])
    return result


def _mean_detail(true: np.ndarray, preds: np.ndarray, learnable) -> dict:
    """Per-group metrics averaged over repeats; confusion matrices summed over repeats."""
    runs = [metrics.summary(true, p, learnable)["by_group"] for p in preds]
    detail = {}
    for group in GROUPS:
        entries = [run[group] for run in runs]
        detail[group] = {
            "macro_f1": float(np.mean([e["macro_f1"] for e in entries])),
            "qwk": float(np.nanmean([e["qwk"] for e in entries])) if not all(np.isnan(e["qwk"]) for e in entries) else None,
            "mae": float(np.mean([e["mae"] for e in entries])),
            "f1_by_level": [None if all(e["f1_by_level"][k] is None for e in entries) else
                            float(np.mean([e["f1_by_level"][k] for e in entries if e["f1_by_level"][k] is not None]))
                            for k in range(metrics.LEVELS)],
            "confusion": np.sum([e["confusion"] for e in entries], axis=0).tolist(),
        }
    return detail


def _subgroups(dev, true: np.ndarray, preds: np.ndarray, learnable) -> dict:
    """Metrics per split, language and sample; subgroups under MIN_SUBGROUP CVs are left out."""
    attributes = [{**subgroup(r), "split": split} for r, split in zip(dev.records, dev.splits)]
    result = {}
    for key in ("split", "language", "sample"):
        for value in sorted({a[key] for a in attributes}):
            mask = np.array([a[key] == value for a in attributes])
            if mask.sum() < MIN_SUBGROUP:
                continue
            stats = metrics.repeated(true[mask], [p[mask] for p in preds], learnable)
            result[f"{key}={value}"] = {"documents": int(mask.sum()),
                                        **{m: stats[m]["mean"] for m in ("macro_f1_learnable", "qwk", "mae", "level0_f1")}}
    return result


def evaluate(dev, models: dict[str, dict], config: dict) -> dict:
    learnable = tuple(config["evaluation"]["learnable_groups"])
    true = dev.labels
    samples = metrics.bootstrap(true, {n: list(m["levels"]) for n, m in models.items()},
                                config["evaluation"]["bootstrap"], config["evaluation"]["bootstrap_seed"], learnable)
    cis = metrics.intervals(samples)
    reference = config["evaluation"]["reference"]
    result = {"reference": reference, "models": {}, "differences": {}}
    for name, model in models.items():
        preds = list(model["levels"])
        result["models"][name] = {
            "metrics": metrics.repeated(true, preds, learnable),
            "ci95": cis[name],
            "by_group": _mean_detail(true, preds, learnable),
            "coverage_accuracy": metrics.coverage_accuracy(np.tile(true, (len(preds), 1)), np.concatenate(preds),
                                                           np.concatenate(list(model["confidence"]))),
            "subgroups": _subgroups(dev, true, preds, learnable),
            "params": model.get("params"),
        }
    for other in models:
        result["differences"][other] = metrics.difference_intervals(samples, other)
    return result


def _fmt(value, digits: int = 2) -> str:
    return "—" if value is None or (isinstance(value, float) and np.isnan(value)) else f"{value:.{digits}f}"


def _cell(result: dict, name: str, metric: str) -> str:
    stats, ci = result["models"][name]["metrics"][metric], result["models"][name]["ci95"][metric]
    return f"{_fmt(stats['mean'])} ± {_fmt(stats['sd'])} ({_fmt(ci[0])}–{_fmt(ci[1])})"


def _row_label(name: str) -> tuple[str, str]:
    if name == "tier0":
        return TABLE_ROWS["tier0"], ""
    model, encoding = name.split("-")
    return TABLE_ROWS[model], ENCODING_VI[encoding]


def table_3_4(result: dict, dev, config: dict) -> str:
    seeds = config["evaluation"]["seeds"]
    lines = ["| Mô hình | Macro-F1 | QWK | MAE | F1 mức 0 | Ghi chú |", "|---|---|---|---|---|---|"]
    for name in result["models"]:
        label, note = _row_label(name)
        lines.append(f"| {label} | " + " | ".join(_cell(result, name, m) for m in ("macro_f1", "qwk", "mae", "level0_f1"))
                     + f" | {note} |")
    lines += ["", f"- {dev.version}: {len(dev.records)} development CVs (train + validation); the locked test set was not read.",
              f"- Repeated stratified group {config['evaluation']['folds']}-fold, {len(seeds)} repeats (seeds {seeds}); "
              "Tier 1 parameters chosen by nested "
              f"{config['tier1']['inner_folds']}-fold CV inside each outer fold.",
              f"- Cells: mean ± SD over repeats (95% bootstrap CI over documents, {config['evaluation']['bootstrap']} resamples).",
              "- Macro-F1 averages the seven groups; groups whose labels and predictions are all 0 score 1.0. "
              f"Macro-F1 over the learnable groups ({', '.join(config['evaluation']['learnable_groups'])}) is in details.md.",
              "- F1 mức 0 pools every CV × group cell, with level 0 as the positive class."]
    return "\n".join(lines) + "\n"


def table_3_4_latex(result: dict) -> str:
    lines = [r"\begin{tabular}{lllll}", r"\hline",
             r"Mô hình & Macro-F1 & QWK & MAE & F1 mức 0 \\", r"\hline"]
    for name in result["models"]:
        label, note = _row_label(name)
        cells = []
        for metric in ("macro_f1", "qwk", "mae", "level0_f1"):
            stats = result["models"][name]["metrics"][metric]
            cells.append(f"{_fmt(stats['mean'])} $\\pm$ {_fmt(stats['sd'])}".replace(".", ","))
        lines.append(f"{label}{' (' + note + ')' if note else ''} & " + " & ".join(cells) + r" \\")
    lines += [r"\hline", r"\end{tabular}"]
    return "\n".join(lines) + "\n"


def details(result: dict, title: str = "Tier 0–1 details") -> str:
    names = list(result["models"])
    lines = [f"# {title}", "", "## Summary (mean ± SD over repeats, 95% CI)", "",
             "| Model | " + " | ".join(metrics.SCALARS) + " |", "|---|" + "---|" * len(metrics.SCALARS)]
    for name in names:
        lines.append(f"| {name} | " + " | ".join(_cell(result, name, m) for m in metrics.SCALARS) + " |")
    reference = result["reference"]
    lines += ["", f"## Differences from {reference} (paired bootstrap, 95% CI)", "",
              "| Model | macro_f1_learnable | qwk | mae | level0_f1 | false_evidence_rate |", "|---|---|---|---|---|---|"]
    for name, diff in result["differences"][reference].items():
        lines.append(f"| {name} | " + " | ".join(f"{_fmt(diff[m][0])} to {_fmt(diff[m][1])}" for m in
                                                ("macro_f1_learnable", "qwk", "mae", "level0_f1", "false_evidence_rate")) + " |")
    lines += ["", "## Macro-F1 and QWK by group", "",
              "| Model | " + " | ".join(GROUP_NAMES_VI[g] for g in GROUPS) + " |", "|---|" + "---|" * len(GROUPS)]
    for name in names:
        by_group = result["models"][name]["by_group"]
        lines.append(f"| {name} | " + " | ".join(f"{_fmt(by_group[g]['macro_f1'])} / {_fmt(by_group[g]['qwk'])}"
                                                for g in GROUPS) + " |")
    lines += ["", "## F1 by level (groups pooled per level: mean of group F1 where the level occurs)", "",
              "| Model | " + " | ".join(LEVEL_NAMES) + " |", "|---|" + "---|" * len(LEVEL_NAMES)]
    for name in names:
        by_group = result["models"][name]["by_group"]
        cells = []
        for k in range(metrics.LEVELS):
            values = [by_group[g]["f1_by_level"][k] for g in GROUPS if by_group[g]["f1_by_level"][k] is not None]
            cells.append(_fmt(float(np.mean(values))) if values else "—")
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    lines += ["", "## Coverage–accuracy (exact level, cells sorted by confidence, all repeats)", "",
              "| Model | " + " | ".join(f"{int(p['coverage'] * 100)}%" for p in
                                        result["models"][names[0]]["coverage_accuracy"]) + " |",
              "|---|" + "---|" * len(result["models"][names[0]]["coverage_accuracy"])]
    for name in names:
        lines.append(f"| {name} | " + " | ".join(_fmt(p["accuracy"]) for p in result["models"][name]["coverage_accuracy"]) + " |")
    subgroups = list(result["models"][names[0]]["subgroups"])
    lines += ["", "## Subgroups (macro_f1_learnable / QWK / MAE)", "",
              "split=val is the fairest comparison with Tier 0, whose lexicon was written from the train split.", "",
              "| Model | " + " | ".join(f"{s} (n={result['models'][names[0]]['subgroups'][s]['documents']})" for s in subgroups) + " |",
              "|---|" + "---|" * len(subgroups)]
    for name in names:
        sub = result["models"][name]["subgroups"]
        lines.append(f"| {name} | " + " | ".join(
            f"{_fmt(sub[s]['macro_f1_learnable'])} / {_fmt(sub[s]['qwk'])} / {_fmt(sub[s]['mae'])}" for s in subgroups) + " |")
    chosen = [f"- {name}: {tier1.modal_params(result['models'][name]['params'])}"
              for name in names if result["models"][name]["params"]]
    if chosen:
        lines += ["", "## Parameters chosen most often", "", *chosen]
    return "\n".join(lines) + "\n"


def _log_mlflow(config: dict, run_dir: Path, result: dict, environment_: dict, run_name: str) -> None:
    import mlflow
    mlflow.set_tracking_uri(f"sqlite:///{_path(config['mlflow']['database'])}")
    experiment = config["mlflow"]["experiment"]
    if mlflow.get_experiment_by_name(experiment) is None:
        mlflow.create_experiment(experiment, artifact_location=_path(config["mlflow"]["artifacts"]).as_uri())
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=run_name):
        mlflow.set_tags({"dataset": result["dataset"], "git_commit": environment_["git_commit"] or "",
                         "lexicon": result["lexicon"]})
        mlflow.log_params({"seeds": config["evaluation"]["seeds"], "folds": config["evaluation"]["folds"],
                           "inner_folds": config["tier1"]["inner_folds"], "min_support": config["tier1"]["min_support"]})
        for name, model in result["models"].items():
            with mlflow.start_run(run_name=name, nested=True):
                if model["params"]:
                    mlflow.log_params({k: str(v) for k, v in tier1.modal_params(model["params"]).items()})
                mlflow.log_metrics({f"{m}_mean": v["mean"] for m, v in model["metrics"].items() if not np.isnan(v["mean"])})
                mlflow.log_metrics({f"{m}_sd": v["sd"] for m, v in model["metrics"].items() if not np.isnan(v["sd"])})
        mlflow.log_artifacts(str(run_dir))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, help="parent directory for the run (default: the config's output)")
    parser.add_argument("--jobs", type=int, default=-1, help="parallel outer folds (default: all CPUs)")
    args = parser.parse_args()
    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    started = datetime.now(timezone.utc)
    run_name = f"{started:%Y%m%dT%H%M%SZ}-{hashlib.sha256(config_text.encode()).hexdigest()[:8]}"
    run_dir = (args.out or _path(config["output"])) / run_name
    run_dir.mkdir(parents=True)
    (run_dir / "config.yaml").write_text(config_text, encoding="utf-8")
    environment_ = environment()
    (run_dir / "environment.json").write_text(json.dumps(environment_, indent=2), encoding="utf-8")

    dev = load_dev(_path(config["dataset"]["manifest"]), _path(config["dataset"]["splits_dir"]))
    evaluation = config["evaluation"]
    learnable = tuple(evaluation["learnable_groups"])
    splits = repeated_folds(dev.labels, dev.groups, evaluation["folds"], evaluation["seeds"])
    print(f"{dev.version}: {len(dev.records)} development CVs, {len(splits)} repeats × {evaluation['folds']} folds", flush=True)

    lexicon = tier0.Lexicon.load(_path(config["tier0"]["lexicon"]))
    levels0, confidence0 = tier0.predict(dev.records, lexicon)
    repeats = len(splits)
    models = {"tier0": {"levels": np.repeat(levels0[None], repeats, 0),
                        "confidence": np.repeat(confidence0[None], repeats, 0), "params": None}}

    texts = [r["text"] for r in dev.records]
    models.update(run_tier1(texts, dev.labels, dev.groups, splits, config["tier1"], learnable,
                            evaluation["seeds"], args.jobs))
    print(f"Tier 1 done in {(datetime.now(timezone.utc) - started).total_seconds():.0f} s", flush=True)

    result = {"dataset": dev.version, "manifest_sha256": dev.manifest_sha256, "lexicon": lexicon.version,
              "started_at": started.isoformat(), "documents": len(dev.records),
              **evaluate(dev, models, config)}
    explained = models["logreg-cumulative"]
    explanations = explain_.explain(
        dev.records, dev.labels, tier1.modal_params(explained["params"]),
        {"word_ngram": config["tier1"]["tfidf"]["word_ngram"], "char_ngram": config["tier1"]["tfidf"]["char_ngram"]},
        config["explain"]["top_ngrams"], explained["levels"][0], explained["confidence"][0],
        learnable, config["explain"]["docs_per_group"])

    with (run_dir / "predictions.jsonl").open("w", encoding="utf-8") as handle:
        for name, model in models.items():
            for r in range(repeats):
                for i, record in enumerate(dev.records):
                    handle.write(json.dumps({"model": name, "repeat": r, "seed": evaluation["seeds"][r], "id": record["id"],
                                             "levels": dict(zip(GROUPS, model["levels"][r, i].tolist())),
                                             "confidence": dict(zip(GROUPS, np.round(model["confidence"][r, i], 4).tolist()))}) + "\n")
    (run_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    (run_dir / "explanations.json").write_text(json.dumps(explanations, ensure_ascii=False, indent=2), encoding="utf-8")
    table = table_3_4(result, dev, config)
    (run_dir / "table-3-4.md").write_text(table, encoding="utf-8")
    (run_dir / "table-3-4.tex").write_text(table_3_4_latex(result), encoding="utf-8")
    (run_dir / "details.md").write_text(details(result), encoding="utf-8")
    _log_mlflow(config, run_dir, result, environment_, run_name)
    print(table)
    print(f"Run: {run_dir}")


if __name__ == "__main__":
    main()
