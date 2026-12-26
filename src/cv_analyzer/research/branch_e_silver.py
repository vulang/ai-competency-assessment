"""Branch E trained on copies without diacritics and on silver evidence (docs/branch-e-silver-protocol.md).

train   Fits one version over the folds of the Phase 7 run and predicts the held-out CVs as written and in the rewritten
        variants of sensitivity.py. e-nodia adds a copy without diacritics of every Vietnamese training CV; e-silver also
        trains the span model on the silver CVs (silver_translate.py) and their copies first. Needs a CUDA GPU.
decide  Applies the criteria of the protocol to the two finished runs. Nothing is trained.

The locked test set is not read.

Usage: python -m cv_analyzer.research.branch_e_silver train CONFIG.yaml --version {e-nodia,e-silver}
       python -m cv_analyzer.research.branch_e_silver decide CONFIG.yaml E_NODIA_RUN E_SILVER_RUN
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml

from ..preprocessing.sections import segment
from . import baselines, sensitivity
from .dataset import GROUPS, file_sha256
from .eval import metrics
from .eval.data import DevSet, load_dev
from .silver import missed_rate

VERSIONS = ("e-nodia", "e-silver")
SCORES = ("macro_f1_learnable", "qwk")


def without_diacritics(record: dict) -> dict:
    """A copy without diacritics. The text keeps its length, so the evidence spans stay valid."""
    text = sensitivity.rewrite(record["text"], "no_diacritics", "")
    if len(text) != len(record["text"]):
        raise ValueError(f"{record['id']} changes length without diacritics")
    return {**record, "text": text, "sections": [s.as_dict() for s in segment(text)]}


def gold_copies(dev: DevSet) -> dict[int, dict]:
    return {i: without_diacritics(r) for i, r in enumerate(dev.records) if r["provenance"]["language"] == "vi"}


def silver_training(documents: list[dict]) -> list[dict]:
    """The silver CVs in the form of gold records, each Vietnamese one followed by its copy."""
    result = []
    for document in documents:
        record = {**document, "gold": {g: {"level": document["levels"][g], "spans": document["evidence"].get(g, [])} for g in GROUPS}}
        result += [record, without_diacritics(record)] if document["language"] == "vi" else [record]
    return result


def load_levels(run_dir: Path, ids: list[str]) -> dict[str, np.ndarray]:
    """Levels per variant, as repeats × CVs × groups, of a run written by sensitivity.write_run."""
    position, cells = {document: i for i, document in enumerate(ids)}, {}
    with (run_dir / "predictions.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            p = json.loads(line)
            cells.setdefault(p["variant"], {})[p["repeat"], position[p["id"]]] = [p["levels"][g] for g in GROUPS]
    result = {}
    for variant, rows in cells.items():
        repeats = 1 + max(r for r, _ in rows)
        if len(rows) != repeats * len(ids):
            raise ValueError(f"{run_dir.name} does not cover every CV in {variant}")
        result[variant] = np.array([[rows[r, i] for i in range(len(ids))] for r in range(repeats)])
    return result


def missed(labels: np.ndarray, levels: np.ndarray, rows: np.ndarray) -> float:
    return float(np.mean([missed_rate(labels[rows], repeat[rows]) for repeat in levels]))


def decide(dev: DevSet, runs: dict[str, dict[str, np.ndarray]], changed: np.ndarray, config: dict) -> dict:
    """The criteria per version and the version the protocol chooses; `changed` marks the CVs that have diacritics."""
    evaluation, limits = config["evaluation"], config["criteria"]
    learnable = tuple(evaluation["learnable_groups"])
    keywords = [r["provenance"]["primary_keyword"] for r in dev.records]
    families = {name: np.array([k in members for k in keywords]) for name, members in config["families"].items()}
    everyone = np.ones(len(dev.records), dtype=bool)

    def differences(variant: str, reference: str) -> dict:
        samples = metrics.bootstrap(dev.labels, {n: list(v[variant]) for n, v in runs.items()}, evaluation["bootstrap"],
                                    evaluation["bootstrap_seed"], learnable)
        return {n: {m: d[m] for m in SCORES} for n, d in metrics.difference_intervals(samples, reference).items()}

    against = {v: differences(v, "e-current") for v in ("clean", "no_diacritics")}
    versions = {}
    for name, levels in runs.items():
        scores = {v: metrics.repeated(dev.labels, list(levels[v]), learnable) for v in ("clean", "no_diacritics")}
        entry = {"metrics": {v: {m: s[m]["mean"] for m in sensitivity.METRICS} for v, s in scores.items()},
                 "missed": {"clean": missed(dev.labels, levels["clean"], everyone),
                            "clean, changed CVs": missed(dev.labels, levels["clean"], changed),
                            "no_diacritics, changed CVs": missed(dev.labels, levels["no_diacritics"], changed),
                            **{f"clean, {f}": missed(dev.labels, levels["clean"], rows) for f, rows in families.items()}}}
        if name != "e-current":
            entry["difference_ci95"] = {v: against[v][name] for v in against}
            entry["criteria"] = {
                "1 missed without diacritics": entry["missed"]["no_diacritics, changed CVs"] <= limits["max_missed_no_diacritics"],
                "2 higher without diacritics": all(against["no_diacritics"][name][m][0] > 0 for m in SCORES),
                "3 not worse on the original": all(against["clean"][name][m][0] > limits["min_difference_original"] for m in SCORES),
                "4 missed by job family": all(entry["missed"][f"clean, {f}"] <= limit
                                              for f, limit in limits["max_missed_original"].items()),
                "5 false evidence": all(s["false_evidence_rate"] <= limits["max_false_evidence"] for s in entry["metrics"].values()),
            }
            entry["passed"] = all(entry["criteria"].values())
        versions[name] = entry
    silver_over_nodia = differences("clean", "e-nodia")["e-silver"]
    passed = [n for n in VERSIONS if versions[n]["passed"]]
    if len(passed) == 2:
        chosen = "e-silver" if all(silver_over_nodia[m][0] > 0 for m in SCORES) else "e-nodia"
    else:
        chosen = passed[0] if passed else "e-current"
    return {"versions": versions, "e-silver_over_e-nodia_ci95": silver_over_nodia, "chosen": chosen}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    train = commands.add_parser("train")
    train.add_argument("config", type=Path)
    train.add_argument("--version", required=True, choices=VERSIONS)
    deciding = commands.add_parser("decide")
    deciding.add_argument("config", type=Path)
    deciding.add_argument("runs", type=Path, nargs=2, metavar="RUN")
    args = parser.parse_args()
    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    variants = {n: sensitivity.variant_records(dev.records, n, config["variants"]["seed"]) for n in config["variants"]["names"]}
    affected = {n: sensitivity.changed(dev, records) for n, records in variants.items()}

    if args.command == "decide":
        paths = {"e-current": baselines._path(config["runs"]["e-current"]), **dict(zip(VERSIONS, args.runs))}
        for name, path in paths.items():
            result = json.loads((path / "results.json").read_text(encoding="utf-8"))
            if result["manifest_sha256"] != dev.manifest_sha256 or result.get("version", "e-current") != name:
                parser.error(f"{path} is not a run of {name} on this dataset")
        decision = decide(dev, {n: load_levels(p, dev.ids) for n, p in paths.items()}, affected["no_diacritics"], config)
        decision["runs"] = {n: p.name for n, p in paths.items()}
        target = args.runs[1] / "decision.json"
        target.write_text(json.dumps(decision, indent=2), encoding="utf-8")
        print(json.dumps(decision, indent=2))
        return

    silver = None
    if args.version == "e-silver":
        path = baselines._path(config["silver"]["path"])
        if file_sha256(path) != config["silver"]["sha256"]:
            parser.error(f"{path} does not match the hash in the configuration")
        silver = silver_training([json.loads(line) for line in path.open(encoding="utf-8")])
    import torch
    if not torch.cuda.is_available():
        parser.error("no CUDA GPU: train on the PC")
    started = datetime.now(timezone.utc)
    levels, _, training = sensitivity.run_branch_e(dev, variants, affected, config, torch.device("cuda"),
                                                   copies=gold_copies(dev), silver=silver)
    result = {"tier": f"Branch E, version {args.version}", "version": args.version, "dataset": dev.version,
              "manifest_sha256": dev.manifest_sha256, "documents": len(dev.records), "started_at": started.isoformat(),
              "training": training, "variants": sensitivity.summarise(dev, levels, affected, config)}
    sensitivity.write_run(baselines._path(config["output"]), args.version, started, config_text, dev, levels, result,
                          sensitivity.render(result, config))


if __name__ == "__main__":
    main()
