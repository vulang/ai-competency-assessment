"""Differences in error between background groups of CVs (thesis §1.3.4, §1.6, §3.10, RQ5).

Reads finished runs, as compare.py does, and evaluates each model separately on groups of development CVs that
share a background attribute recorded in the dataset: experience, English level, language of the text and job
family. The dataset has no gender, graduation year or school of the author, so the thesis attributes that need them
are listed as unavailable; they are never guessed from the text. No attribute is a feature of any model.

For each group: macro-F1, MAE, the missed-evidence rate (a level above 0 predicted as 0), the false-evidence rate
(level 0 predicted above 0) and, for the served configuration, the share of cells sent to review. Each group is
compared with the attribute's reference group; as the groups share no CVs, their bootstrap samples are drawn
separately. A group with too few CVs or labels above 0 is listed but not evaluated.

Groups differ in how much evidence their CVs hold, which changes macro-F1 and MAE even for a model that treats
everyone alike. The share of cells above level 0 is therefore given for each group, and the two error rates, which
are conditional on the gold label, are the ones to read first.

Usage: python -m cv_analyzer.research.fairness CONFIG.yaml [--out DIR]
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml
from joblib import Parallel, delayed

from . import baselines, calibration, compare
from .eval import metrics
from .eval.data import DevSet, load_dev

METRICS = ("macro_f1_learnable", "mae", "missed_evidence_rate", "false_evidence_rate", "review_rate")


def group_of(value, groups: list[dict]) -> str | None:
    """The configured group a provenance value belongs to: `values` lists members, `min`/`below` bound a number."""
    for group in groups:
        if "values" in group:
            if value in group["values"]:
                return group["name"]
        elif value is not None and group.get("min", -np.inf) <= value < group.get("below", np.inf):
            return group["name"]
    return None


def _values(true: np.ndarray, levels: np.ndarray, review: np.ndarray | None, learnable: tuple[str, ...]) -> np.ndarray:
    """METRICS averaged over repeats, for one set of documents."""
    rows = []
    for r, predicted in enumerate(levels):
        summary = metrics.summary(true, predicted, learnable)
        above = true > 0
        rows.append([summary["macro_f1_learnable"], summary["mae"],
                     float((predicted[above] == 0).mean()) if above.any() else np.nan, summary["false_evidence_rate"],
                     np.nan if review is None else float(review[r].mean())])
    return np.mean(rows, axis=0)


def _samples(true, levels, review, learnable, iterations: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    result = np.empty((iterations, len(METRICS)))
    for b in range(iterations):
        index = rng.integers(0, len(true), len(true))
        result[b] = _values(true[index], levels[:, index], None if review is None else review[:, index], learnable)
    return result


def _named(values) -> dict:
    return {m: None if np.isnan(v) else float(v) for m, v in zip(METRICS, values)}


def evaluate(dev: DevSet, models: dict[str, dict], config: dict, jobs: int = 1) -> dict:
    """models: name -> {"levels": (repeats, documents, 7), "review": the same shape, or None}."""
    evaluation, minimum = config["evaluation"], config["minimum"]
    learnable = tuple(evaluation["learnable_groups"])
    result = {}
    for attribute in config["attributes"]:
        member = np.array([group_of((r.get("provenance") or {}).get(attribute["field"]), attribute["groups"])
                           for r in dev.records], dtype=object)
        entry = {"label": attribute["label"], "reference": attribute["reference"], "groups": {},
                 "unassigned": int(sum(m is None for m in member))}
        samples: dict[str, dict[str, np.ndarray]] = {}
        for number, group in enumerate(attribute["groups"]):
            mask = member == group["name"]
            true = dev.labels[mask]
            stats = {"documents": int(mask.sum()), "cells_above_0": int((true > 0).sum()),
                     "share_above_0": float((true > 0).mean()) if mask.any() else None, "models": {}}
            entry["groups"][group["name"]] = stats
            stats["evaluated"] = stats["documents"] >= minimum["documents"] and stats["cells_above_0"] >= minimum["cells_above_0"]
            if not stats["evaluated"]:
                continue
            views = {name: (model["levels"][:, mask], None if model["review"] is None else model["review"][:, mask])
                     for name, model in models.items()}
            drawn = Parallel(n_jobs=jobs)(
                delayed(_samples)(true, levels, review, learnable, evaluation["bootstrap"], evaluation["bootstrap_seed"] + number)
                for levels, review in views.values())
            for (name, (levels, review)), sample in zip(views.items(), drawn):
                samples.setdefault(name, {})[group["name"]] = sample
                stats["models"][name] = {"metrics": _named(_values(true, levels, review, learnable))}
        reference = entry["groups"][entry["reference"]]
        if not reference["evaluated"]:
            raise ValueError(f"reference group {entry['reference']} of {attribute['field']} is too small")
        for name in models:
            for group, stats in entry["groups"].items():
                if group == entry["reference"] or not stats["evaluated"]:
                    continue
                ours, theirs = stats["models"][name]["metrics"], reference["models"][name]["metrics"]
                gap = samples[name][group] - samples[name][entry["reference"]]
                stats["models"][name] |= {
                    "difference": {m: None if ours[m] is None else ours[m] - theirs[m] for m in METRICS},
                    "difference_ci95": {m: metrics.interval(gap[:, i]) for i, m in enumerate(METRICS)}}
        result[attribute["field"]] = entry
    return result


def load_models(dev: DevSet, config: dict) -> tuple[dict[str, dict], dict]:
    """Levels per model, and which cells the served configuration sends to review, plus the runs they come from."""
    runs = {key: compare.load_run(baselines._path(path)) for key, path in config["runs"].items()}
    compare.check(dev, runs, config["evaluation"])
    models = {}
    for entry in config["models"]:
        run = runs[entry["run"]]
        levels = compare.arrays(run, entry["model"], dev.ids)[0]
        review = None
        if "served_with" in entry:
            # The served rule (thesis §2.11): calibrated confidence under the tier's threshold. Its second condition, a
            # level above 0 without evidence, never applied to Tier 3 on these CVs (ensemble run, no_span_rate 0).
            ensemble, name = runs[entry["served_with"]]["result"], entry["served_model"]
            confidence = calibration.apply_temperature(compare.arrays(run, entry["model"], dev.ids)[1],
                                                       ensemble["calibration"][name]["final_temperature"])
            review = confidence < ensemble["abstention"][name]["final_tau"]
        models[entry["name"]] = {"levels": levels, "review": review}
    return models, runs


def render(result: dict, config: dict) -> str:
    lines = ["# Differences between background groups", "",
             f"{result['dataset']}: {result['documents']} development CVs; the locked test set was not read. A group needs "
             f"{config['minimum']['documents']} CVs and {config['minimum']['cells_above_0']} labels above 0. Differences are "
             f"from the reference group, with a 95% bootstrap interval ({config['evaluation']['bootstrap']} resamples)."]
    for entry in result["attributes"].values():
        lines += ["", f"## {entry['label']}", "",
                  "| Model | Group | CVs | Labels > 0 | " + " | ".join(METRICS) + " |", "|---|---|---|---|" + "---|" * len(METRICS)]
        for name in result["models"]:
            for group, stats in entry["groups"].items():
                size = f"{stats['documents']} | {stats['cells_above_0']} ({stats['share_above_0'] * 100:.0f}%)" \
                    if stats["documents"] else "0 | 0"
                if not stats["evaluated"]:
                    lines.append(f"| {name} | {group} | {size} | " + " | ".join("too few" for _ in METRICS) + " |")
                    continue
                model, cells = stats["models"][name], []
                for m in METRICS:
                    value = baselines._fmt(model["metrics"][m])
                    if "difference" in model and model["difference"][m] is not None:
                        low, high = model["difference_ci95"][m]
                        value = f"{value} ({low:+.2f} to {high:+.2f})"
                        value = f"**{value}**" if low > 0 or high < 0 else value
                    cells.append(value)
                mark = " (reference)" if group == entry["reference"] else ""
                lines.append(f"| {name} | {group}{mark} | {size} | " + " | ".join(cells) + " |")
        if entry["unassigned"]:
            lines.append(f"\n{entry['unassigned']} CVs have no value for this attribute.")
    flagged, total = result["intervals_excluding_0"], result["intervals"]
    lines += ["", "## Reading the tables", "",
              "- Bold: the interval of the difference from the reference group excludes 0.",
              f"- {flagged} of {total} intervals exclude 0; about {total * 0.05:.0f} would by chance alone if no group differed. "
              "The intervals are not corrected for the number of comparisons.",
              "- Labels > 0: groups with more evidence have more cells that can be wrong by a level, so macro-F1 and MAE differ "
              "between groups even for a model that treats them alike. Read the two error rates first.",
              "- The gold labels come from two LLMs and one adjudicator. A bias shared by the labels and a model does not show here.",
              "- Not available in this dataset: " + "; ".join(config["unavailable"]) + "."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, help="parent directory for the run (default: the config's output)")
    args = parser.parse_args()
    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    started = datetime.now(timezone.utc)
    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    models, runs = load_models(dev, config)
    attributes = evaluate(dev, models, config, jobs=-1)
    intervals = [model["difference_ci95"][m] for entry in attributes.values() for stats in entry["groups"].values()
                 for model in stats["models"].values() if "difference_ci95" in model for m in METRICS
                 if model["difference_ci95"][m][0] is not None]
    result = {"started_at": started.isoformat(), "dataset": dev.version, "manifest_sha256": dev.manifest_sha256,
              "documents": len(dev.records), "runs": {key: run["dir"].name for key, run in runs.items()},
              "models": list(models), "attributes": attributes, "intervals": len(intervals),
              "intervals_excluding_0": sum(low > 0 or high < 0 for low, high in intervals)}

    run_dir = (args.out or baselines._path(config["output"])) / (
        f"{started:%Y%m%dT%H%M%SZ}-fairness-{hashlib.sha256(config_text.encode()).hexdigest()[:8]}")
    run_dir.mkdir(parents=True)
    (run_dir / "config.yaml").write_text(config_text, encoding="utf-8")
    (run_dir / "environment.json").write_text(json.dumps(baselines.environment(), indent=2), encoding="utf-8")
    (run_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    report = render(result, config)
    (run_dir / "fairness.md").write_text(report, encoding="utf-8")
    print(report)
    print(f"Run: {run_dir}")


if __name__ == "__main__":
    main()
