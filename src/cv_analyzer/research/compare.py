"""Compare the tiers on the development set with paired bootstrap intervals (thesis §3.5, §3.6, RQ2).

Reads the run directories of Phase 5 (Tier 0–1), Tier 2 and Tier 3 named in the configuration and evaluates
the chosen models together, so that one bootstrap over documents gives a paired interval for the difference
of every pair. Nothing is retrained and no CV text is written.

The runs are compared only if they evaluated the same snapshot: the manifest hash of each run must match
the development set, every development CV must have exactly one prediction per model and repeat, each run's
folds and seeds must be those of the configuration (a recorded fold hash must match the folds computed now),
and Tier 0, which every run evaluates as its reference, must give the same levels in every run.

The run directory holds config.yaml, environment.json, results.json, comparison.md and details.md. Keep it
under data/cv-private/ with the runs it reads.

Usage: python -m cv_analyzer.research.compare CONFIG.yaml [--out DIR]
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml

from . import baselines
from .dataset import GROUPS
from .eval.data import DevSet, load_dev
from .eval.folds import fold_sha256, repeated_folds

MATRIX_METRICS = ("macro_f1_learnable", "qwk", "mae", "false_evidence_rate")
SUMMARY_METRICS = ("macro_f1", "macro_f1_learnable", "qwk", "mae", "level0_f1", "false_evidence_rate")


def load_run(run_dir: Path) -> dict:
    predictions: dict = {}
    with (run_dir / "predictions.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            p = json.loads(line)
            cells = predictions.setdefault(p["model"], {}).setdefault(p["repeat"], {})
            if p["id"] in cells:
                raise ValueError(f"{run_dir.name}: {p['model']} repeat {p['repeat']} predicts {p['id']} twice")
            cells[p["id"]] = ([p["levels"][g] for g in GROUPS], [p["confidence"][g] for g in GROUPS])
    return {"dir": run_dir,
            "config": yaml.safe_load((run_dir / "config.yaml").read_text(encoding="utf-8")),
            "result": json.loads((run_dir / "results.json").read_text(encoding="utf-8")),
            "environment": json.loads((run_dir / "environment.json").read_text(encoding="utf-8")),
            "predictions": predictions}


def arrays(run: dict, model: str, ids: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """Levels and confidences of one model, shape (repeats, documents, groups), in the order of ids."""
    if model not in run["predictions"]:
        raise ValueError(f"{run['dir'].name} has no model {model}")
    repeats = run["predictions"][model]
    levels, confidence = [], []
    for r in sorted(repeats):
        cells = repeats[r]
        if set(cells) != set(ids):
            missing, extra = len(set(ids) - set(cells)), len(set(cells) - set(ids))
            raise ValueError(f"{run['dir'].name}: {model} repeat {r} misses {missing} development CVs "
                             f"and has {extra} others")
        levels.append([cells[i][0] for i in ids])
        confidence.append([cells[i][1] for i in ids])
    return np.array(levels, dtype=int), np.array(confidence, dtype=float)


def check(dev: DevSet, runs: dict[str, dict], evaluation: dict) -> str:
    """Refuse runs that did not evaluate the same documents with the same folds; return the fold hash."""
    splits = repeated_folds(dev.labels, dev.groups, evaluation["folds"], evaluation["seeds"])
    expected = fold_sha256(splits, dev.ids)
    reference = None
    for key, run in runs.items():
        result, run_eval = run["result"], run["config"]["evaluation"]
        if result["manifest_sha256"] != dev.manifest_sha256:
            raise ValueError(f"run {key} evaluated another manifest ({result['manifest_sha256'][:12]})")
        if run_eval["folds"] != evaluation["folds"] or run_eval["seeds"] != evaluation["seeds"][:len(run_eval["seeds"])]:
            raise ValueError(f"run {key} used {run_eval['folds']} folds with seeds {run_eval['seeds']}, "
                             f"not {evaluation['folds']} folds with seeds {evaluation['seeds']}")
        recorded = result.get("folds_sha256")
        if recorded is not None and len(run_eval["seeds"]) == len(evaluation["seeds"]) and recorded != expected:
            raise ValueError(f"run {key} recorded fold hash {recorded[:12]}, the folds now give {expected[:12]}")
        if "tier0" in run["predictions"]:
            levels = arrays(run, "tier0", dev.ids)[0]
            if reference is None:
                reference = (key, levels[0])
            elif not all(np.array_equal(level, reference[1]) for level in levels):
                raise ValueError(f"Tier 0 gives other levels in run {key} than in run {reference[0]}")
    return expected


def compare(dev: DevSet, runs: dict[str, dict], config: dict) -> dict:
    folds_sha256 = check(dev, runs, config["evaluation"])
    models, chosen = {}, {}
    for entry in config["models"]:
        name = entry["name"]
        if name in models:
            raise ValueError(f"model {name} is listed twice")
        levels, confidence = arrays(runs[entry["run"]], entry["model"], dev.ids)
        models[name] = {"levels": levels, "confidence": confidence, "params": None}
        chosen[name] = {**entry, "repeats": len(levels)}
    return {"dataset": dev.version, "manifest_sha256": dev.manifest_sha256, "documents": len(dev.records),
            "folds_sha256": folds_sha256,
            "runs": {key: {"dir": run["dir"].name, "started_at": run["result"].get("started_at"),
                           "git_commit": run["environment"].get("git_commit"),
                           "git_dirty": run["environment"].get("git_dirty"),
                           "scikit_learn": run["environment"]["libraries"].get("scikit-learn"),
                           "folds_sha256": run["result"].get("folds_sha256")}
                     for key, run in runs.items()},
            "chosen": chosen, **baselines.evaluate(dev, models, config)}


def _difference(result: dict, row: str, column: str, metric: str) -> str:
    low, high = result["differences"][column][row][metric]
    if low is None:
        return "—"
    point = result["models"][row]["metrics"][metric]["mean"] - result["models"][column]["metrics"][metric]["mean"]
    cell = f"{point:+.2f} ({low:+.2f} to {high:+.2f})"
    return f"**{cell}**" if low > 0 or high < 0 else cell


def comparison(result: dict, config: dict) -> str:
    names = list(result["chosen"])
    evaluation = config["evaluation"]
    lines = ["# Comparison of the tiers", "",
             f"{result['dataset']}: {result['documents']} development CVs (train + validation); the locked test set "
             f"was not read. Repeated stratified group {evaluation['folds']}-fold, seeds {evaluation['seeds']} "
             f"(fold hash `{result['folds_sha256'][:12]}`); {evaluation['bootstrap']} paired bootstrap resamples "
             "over documents.", "",
             "## Runs", "", "| Run | Directory | Commit | Clean | scikit-learn | Fold hash |", "|---|---|---|---|---|---|"]
    for key, run in result["runs"].items():
        recorded = f"`{run['folds_sha256'][:12]}`" if run["folds_sha256"] else "not recorded"
        lines.append(f"| {key} | `{run['dir']}` | `{(run['git_commit'] or '')[:7]}` | "
                     f"{'yes' if run['git_dirty'] is False else 'no'} | {run['scikit_learn']} | {recorded} |")
    lines += ["", "## Models (mean ± SD over repeats, 95% CI)", "",
              "| Tier | Model | Repeats | " + " | ".join(SUMMARY_METRICS) + " |",
              "|---|---|---|" + "---|" * len(SUMMARY_METRICS)]
    for name in names:
        entry = result["chosen"][name]
        lines.append(f"| {entry['tier']} | {entry['label']} | {entry['repeats']} | "
                     + " | ".join(baselines._cell(result, name, m) for m in SUMMARY_METRICS) + " |")
    for metric in MATRIX_METRICS:
        lines += ["", f"## Paired differences in {metric} (row − column; mean, 95% CI)", "",
                  "| | " + " | ".join(names[:-1]) + " |", "|---|" + "---|" * (len(names) - 1)]
        for i, row in enumerate(names[1:], 1):
            cells = [_difference(result, row, column, metric) if j < i else "" for j, column in enumerate(names[:-1])]
            lines.append(f"| {row} | " + " | ".join(cells) + " |")
    lines += ["", "- Bold: the interval excludes 0. For MAE and false_evidence_rate lower is better.",
              "- Tier 0's lexicon was written from the train split, so its figures are partly in-sample; "
              "the split=val subgroup in details.md is the fairest comparison with it.",
              "- Repeats are fold seeds for Tiers 0–2 and LLM runs for Tier 3; each model's metric is the mean over "
              "its repeats, and a bootstrap resample applies to every repeat and every model."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, help="parent directory for the run (default: the config's output)")
    args = parser.parse_args()
    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    started = datetime.now(timezone.utc)
    run_name = f"{started:%Y%m%dT%H%M%SZ}-{hashlib.sha256(config_text.encode()).hexdigest()[:8]}"

    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    runs = {key: load_run(baselines._path(path)) for key, path in config["runs"].items()}
    result = {"started_at": started.isoformat(), **compare(dev, runs, config)}

    run_dir = (args.out or baselines._path(config["output"])) / run_name
    run_dir.mkdir(parents=True)
    (run_dir / "config.yaml").write_text(config_text, encoding="utf-8")
    (run_dir / "environment.json").write_text(json.dumps(baselines.environment(), indent=2), encoding="utf-8")
    (run_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    table = comparison(result, config)
    (run_dir / "comparison.md").write_text(table, encoding="utf-8")
    (run_dir / "details.md").write_text(baselines.details(result, "Comparison details"), encoding="utf-8")
    print(table)
    print(f"Run: {run_dir}")


if __name__ == "__main__":
    main()
