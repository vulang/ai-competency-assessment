"""Silver-labelled public resumes for pre-training Tier 2.

prepare  De-identifies the profiles of a public_resumes sample with the analysis pipeline and keeps those that
         are safe to send, are no near-duplicate of a used or reserved profile or of an earlier kept one, and
         share no long sentence with a used or reserved profile. The used profiles include the sources of the
         locked test CVs: their English originals are read here for this check only, never their labels. The order
         is a seeded hash, so the first N documents are a random part of all.
check    Labels a fixed sample of development CVs, the same number per job family, with the silver labeller and
         compares it with the gold labels and with Tier 0. The labeller passes if it reaches the thresholds
         fixed in the configuration.
label    Labels the prepared documents in order with the zero-shot prompt of Tier 3 and writes silver.jsonl. It needs
         a passed check of the same labeller. A document without a valid level for all seven groups is replaced
         by the next one.

The labeller must be neither an annotator of the dataset nor the Tier 3 model. Replies are cached, so a stopped
run continues without paying again. Everything is written under data/cv-private/.

Usage: CV_SILVER_API_KEY=... python -m cv_analyzer.research.silver {prepare,check,label} CONFIG.yaml
"""
import argparse
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import yaml

from ..annotation.framework import from_seed
from ..annotation.guard import residual_identifiers
from ..annotation.llm import AnnotatorProfile
from ..preprocessing import PREPROCESSING_VERSION, preprocess_text
from . import baselines, leakage, splits, tier0, tier3
from .dataset import GROUPS, file_sha256
from .eval import metrics
from .eval.data import DevSet, load_dev
from .public_resumes import _rank, source_text

METRICS = ("macro_f1_learnable", "qwk", "mae", "false_evidence_rate")


def _read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _write(path: Path, records: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def profile(config: dict) -> AnnotatorProfile:
    labeller = config["labeller"]
    return AnnotatorProfile(name="silver", base_url=labeller["base_url"], model=labeller["model"],
                            api_key=os.environ.get("CV_SILVER_API_KEY", "").strip(),
                            prompt_version=tier3.PROMPT_VERSION, temperature=None, seed=None, json_mode=False,
                            max_tokens=labeller["max_tokens"], extra_body=labeller["extra_body"],
                            timeout_seconds=labeller["timeout_seconds"])


def order_key(seed: int, record_id: str) -> str:
    """Differs from the hash that drew the sample: in that order, profiles of a large pool come first."""
    return _rank(seed, f"order:{record_id}")


def prepare(rows: list[dict], others: list[dict], seed: int, limits: dict) -> tuple[list[dict], Counter]:
    """Documents in seeded order and why profiles were dropped; others are the used and reserved profiles."""
    dropped: Counter = Counter()
    documents = []
    for row in sorted(rows, key=lambda r: order_key(seed, r["id"])):
        done = preprocess_text(source_text(row))
        if residual_identifiers(done.text):
            dropped["identifier"] += 1
            continue
        documents.append({"id": row["id"], "primary_keyword": row["Primary Keyword"], "text": done.text,
                          "sections": done.sections, "preprocessing_version": PREPROCESSING_VERSION})
    other_texts = {f"other:{row['id']}": preprocess_text(source_text(row)).text for row in others}
    texts = {**{d["id"]: d["text"] for d in documents}, **other_texts}
    similar: dict[str, set[str]] = {}
    for a, b, _ in splits.near_duplicates(texts, limits["jaccard"], limits["cosine"]):
        similar.setdefault(a, set()).add(b)
        similar.setdefault(b, set()).add(a)
    known = {s for text in other_texts.values() for s in leakage.long_sentences(text, limits["sentence_words"])}
    kept: dict[str, dict] = {}
    for document in documents:
        near = similar.get(document["id"], set())
        if near & set(other_texts):
            dropped["near-duplicate of a used or reserved profile"] += 1
        elif near & set(kept):
            dropped["near-duplicate of a kept profile"] += 1
        elif known & leakage.long_sentences(document["text"], limits["sentence_words"]):
            dropped["sentence shared with a used or reserved profile"] += 1
        else:
            kept[document["id"]] = document
    return list(kept.values()), dropped


def label_all(client: tier3.CachedClient, framework: dict, records: list[dict], workers: int, log=print) -> list[dict]:
    tier3.refuse_unsafe(records)
    outcomes = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, outcome in enumerate(pool.map(lambda r: tier3.label(client, framework, r, [], 0), records), 1):
            outcomes.append(outcome)
            if n % 100 == 0 or n == len(records):
                log(f"{n}/{len(records)} labelled, ${_cost(outcomes) or 0:.2f}", flush=True)
    return outcomes


def _cost(outcomes: list[dict]) -> float | None:
    costs = [o["cost_usd"] for o in outcomes]
    return None if None in costs else float(sum(costs))


def _family(families: dict[str, list[str]], keyword: str) -> str | None:
    return next((name for name, keywords in families.items() if keyword in keywords), None)


def check_sample(dev: DevSet, families: dict[str, list[str]], per_family: int, seed: int) -> dict[str, np.ndarray]:
    order = sorted(range(len(dev.records)), key=lambda i: _rank(seed, dev.records[i]["id"]))
    family = [_family(families, (r.get("provenance") or {}).get("primary_keyword")) for r in dev.records]
    return {name: np.array([i for i in order if family[i] == name][:per_family], dtype=int) for name in families}


def missed_rate(gold: np.ndarray, levels: np.ndarray) -> float | None:
    positive = gold > 0
    return float((levels[positive] == 0).mean()) if positive.any() else None


def check_report(dev: DevSet, sample: dict[str, np.ndarray], outcomes: dict[str, dict], tier0_levels: np.ndarray,
                 config: dict) -> dict:
    index = np.concatenate(list(sample.values()))
    levels = np.zeros_like(dev.labels)
    levels[index] = tier3.arrays([outcomes[dev.records[i]["id"]] for i in index])[0]
    learnable = tuple(config["evaluation"]["learnable_groups"])
    outside = np.concatenate([rows for name, rows in sample.items() if name != config["check"]["reference_family"]])
    report = {"documents": len(index), "models": {}}
    for name, predicted in (("silver", levels), ("tier0", tier0_levels)):
        summary = metrics.summary(dev.labels[index], predicted[index], learnable)
        report["models"][name] = {
            **{m: summary[m] for m in METRICS},
            "missed_by_family": {f: missed_rate(dev.labels[rows], predicted[rows]) for f, rows in sample.items()},
            "missed_outside_reference": missed_rate(dev.labels[outside], predicted[outside])}
    silver, rules = report["models"]["silver"], report["models"]["tier0"]
    report["valid"] = float(np.mean([o["valid"] for o in outcomes.values()]))
    report["cost_usd"] = _cost(list(outcomes.values()))
    report["passed"] = bool(silver["qwk"] >= config["check"]["min_qwk"]
                            and silver["missed_outside_reference"] <= rules["missed_outside_reference"])
    return report


def label_until(client: tier3.CachedClient, framework: dict, documents: list[dict], wanted: int,
                workers: int) -> tuple[list[dict], list[dict]]:
    """The first `wanted` documents with a valid reply, and every outcome."""
    records, outcomes = [], []
    while len(records) < wanted and len(outcomes) < len(documents):
        batch = documents[len(outcomes):len(outcomes) + wanted - len(records)]
        labelled = label_all(client, framework, batch, workers)
        outcomes += labelled
        records += silver_records(batch, labelled)
    return records, outcomes


def silver_records(documents: list[dict], outcomes: list[dict]) -> list[dict]:
    return [{**document, "levels": {g: outcome["groups"][g]["level"] for g in GROUPS}}
            for document, outcome in zip(documents, outcomes) if outcome["valid"]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["prepare", "check", "label"])
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    config = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    out = baselines._path(config["output"])
    out.mkdir(parents=True, exist_ok=True)

    if args.command == "prepare":
        others = [row for path in config["other_samples"] for row in _read(baselines._path(path))]
        documents, dropped = prepare(_read(baselines._path(config["sample"])), others, config["seed"], config["duplicates"])
        _write(out / "documents.jsonl", documents)
        print(json.dumps({"documents": len(documents), "dropped": dropped,
                          "by_family": Counter(_family(config["families"], d["primary_keyword"]) for d in documents)}, indent=2))
        return

    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    labeller = profile(config)
    if not labeller.api_key:
        parser.error("set CV_SILVER_API_KEY")
    if labeller.model == config["tier3_model"]:
        parser.error(f"{labeller.model} is the Tier 3 model")
    tier3.refuse_annotator_model(dev.records, labeller.model)
    framework = from_seed(baselines._path(config["framework"]))
    client = tier3.CachedClient(labeller, baselines._path(config["cache"]))
    workers = config["labeller"]["workers"]
    identity = {**config["labeller"], "prompt_version": tier3.PROMPT_VERSION}

    if args.command == "check":
        sample = check_sample(dev, config["families"], config["check"]["per_family"], config["seed"])
        records = [dev.records[i] for rows in sample.values() for i in rows]
        outcomes = {o["id"]: o for o in label_all(client, framework, records, workers)}
        lexicon = tier0.Lexicon.load(baselines._path(config["tier0"]["lexicon"]))
        report = check_report(dev, sample, outcomes, tier0.predict(dev.records, lexicon)[0], config)
        report["labeller"] = identity
        (out / "check.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        return

    checked = json.loads((out / "check.json").read_text(encoding="utf-8")) if (out / "check.json").exists() else {}
    if not checked.get("passed") or checked["labeller"] != identity:
        parser.error("run check first: this labeller has not passed it")
    records, outcomes = label_until(client, framework, _read(out / "documents.jsonl"), config["documents"], workers)
    _write(out / "silver.jsonl", records)
    levels = np.array([[r["levels"][g] for g in GROUPS] for r in records])
    manifest = {"documents": len(records), "invalid": len(outcomes) - len(records), "cost_usd": _cost(outcomes),
                "sha256": file_sha256(out / "silver.jsonl"), "labeller": identity,
                "by_family": Counter(_family(config["families"], r["primary_keyword"]) for r in records),
                "levels": {g: np.bincount(levels[:, k], minlength=4).tolist() for k, g in enumerate(GROUPS)}}
    (out / "silver.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
