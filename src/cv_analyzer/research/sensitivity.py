"""How levels change when a CV is written differently: proxy signals and robustness (thesis §1.3.4, §2.13, §3.10).

Each development CV is rewritten in ways that leave its evidence of competency unchanged, and the predictions for
the rewritten text are compared with those for the original:

- mask_school, mask_institution: school names, or school and company names, become [ORG]
  (proxy analysis: a model that needs them relies on background, not on evidence);
- typos_2, typos_5: one keyboard-style error in 2% or 5% of the words;
- no_diacritics: Vietnamese text without diacritics;
- flat_format: bullets and line breaks removed, as after a poor text extraction;
- section_shuffle: the sections after the header in another order.

Tier 0 has no training. Tier 1 is refitted in each outer fold of the Phase 5 run with the parameters that run chose,
on the original text, and predicts the held-out CVs in every variant. For the two mask variants it is also trained on
masked text (…+retrained), the comparison thesis §3.10 asks for. Tier 3 labels each CV whose text changed once
(repeat 0) and reuses the Phase 6 replies for the others; the difference between two Phase 6 repeats of the
unchanged text is its noise floor. Branch E is refitted like Tier 1, with the settings of the Phase 7 run; it has no
retrained mask variants, because the gold spans it learns from are positions in the original text. The locked test set
is not read.

Tier 1 and Branch E need model fits (Branch E on a CUDA GPU) and Tier 3 an API key, so tiers run separately, each
into its own run directory with predictions.jsonl, results.json, sensitivity.md, config.yaml and environment.json.
No CV text is written there.

Usage: python -m cv_analyzer.research.sensitivity CONFIG.yaml --tier {tier0,tier1,tier3,branch_e} [--jobs N] [--dry-run]
"""
import argparse
import hashlib
import json
import os
import random
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml

from ..annotation import guard
from ..annotation.framework import from_seed
from ..annotation.llm import AnnotatorProfile
from ..preprocessing.institutions import find_institutions, mask_institutions
from ..preprocessing.sections import segment
from . import baselines, compare, tier0, tier1, tier3
from .dataset import GROUPS
from .eval import metrics
from .eval.data import DevSet, load_dev
from .eval.folds import folds, repeated_folds

MASKS = {"mask_school": ("SCHOOL",), "mask_institution": ("SCHOOL", "COMPANY")}
# Not [SCHOOL]: "school" is a course cue of the Tier 0 lexicon.
MASK_TOKEN = "[ORG]"
METRICS = ("macro_f1_learnable", "qwk", "mae", "false_evidence_rate")
_WORD = re.compile(r"(?<![\w\[])[^\W\d_]{4,}(?![\w\]])")
_BULLET = re.compile(r"^[ \t]*[•\-–*▪●◦]+[ \t]*", re.MULTILINE)


def _mask_line(line: str, types: tuple[str, ...]) -> str:
    spans = []
    for span in find_institutions(line):
        start = span["start"]
        # The English patterns can start at an accented letter inside a word ("t|ại University of …").
        if start and line[start - 1].isalnum():
            gap = re.search(r"\s+", line[start:span["end"]])
            if gap is None:
                continue
            start += gap.end()
        spans.append({**span, "start": start})
    return re.sub(r"\[(?:SCHOOL|COMPANY)\]", MASK_TOKEN, mask_institutions(line, spans, types))


def _mask(text: str, types: tuple[str, ...]) -> str:
    """Line by line, because the English patterns can run on into the next line."""
    return "\n".join(_mask_line(line, types) for line in text.split("\n"))


def _typo(word: str, rng: random.Random) -> str:
    i = rng.randrange(1, len(word) - 1)
    kind = rng.choice(("swap", "drop", "double"))
    if kind == "swap":
        return word[:i] + word[i + 1] + word[i] + word[i + 2:]
    return word[:i] + word[i + 1:] if kind == "drop" else word[:i] + word[i] + word[i:]


def _typos(text: str, rate: float, rng: random.Random) -> str:
    return _WORD.sub(lambda m: _typo(m.group(), rng) if rng.random() < rate else m.group(), text)


def _strip_diacritics(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return unicodedata.normalize("NFC", "".join(ch for ch in decomposed if not unicodedata.combining(ch)))


def _shuffle_sections(text: str, rng: random.Random) -> str:
    parts = [text[s.start:s.end].strip("\n") for s in segment(text)]
    if len(parts) < 3:
        return text
    rest = parts[1:]
    while rest == parts[1:] and len(set(rest)) > 1:
        rng.shuffle(rest)
    return "\n\n".join([parts[0], *rest])


def rewrite(text: str, variant: str, seed: str) -> str:
    """The text of one variant; the same seed gives the same text."""
    rng = random.Random(f"{seed}:{variant}")
    if variant in MASKS:
        return _mask(text, MASKS[variant])
    if variant.startswith("typos_"):
        return _typos(text, int(variant.removeprefix("typos_")) / 100, rng)
    if variant == "no_diacritics":
        return _strip_diacritics(text)
    if variant == "flat_format":
        return re.sub(r"\s+", " ", _BULLET.sub("", text)).strip()
    if variant == "section_shuffle":
        return _shuffle_sections(text, rng)
    raise ValueError(f"unknown variant {variant}")


def variant_records(records: list[dict], variant: str, seed: int) -> list[dict]:
    """Copies with the rewritten text and its sections; labels keep, spans of the original text do not."""
    result = []
    for record in records:
        text = rewrite(record["text"], variant, f"{seed}:{record['id']}")
        result.append({**{k: record[k] for k in ("id", "preprocessing_version", "annotations") if k in record},
                       "text": text, "sections": [s.as_dict() for s in segment(text)]})
    return result


def run_tier0(dev: DevSet, variants: dict[str, list[dict]], config: dict) -> dict[str, np.ndarray]:
    lexicon = tier0.Lexicon.load(baselines._path(config["tier0"]["lexicon"]))
    return {"clean": tier0.predict(dev.records, lexicon)[0][None],
            **{name: tier0.predict(records, lexicon)[0][None] for name, records in variants.items()}}


def _tier1_fold(texts: dict[str, list[str]], labels, train, test, model: str, params: dict, config: dict, seed: int) -> dict:
    name, encoding = model.split("-")
    tfidf = {k: params[k] for k in ("min_df", "max_df")}
    ngrams = {k: config["tfidf"][k] for k in ("word_ngram", "char_ngram")}
    fitted_params = {**config[name].get("fixed", {}), **{k: v for k, v in params.items() if k not in tfidf}}

    def fit_predict(train_texts: list[str], targets: dict[str, list[str]]) -> dict:
        vectorizer = tier1.vectorizer(**tfidf, **ngrams)
        X = vectorizer.fit_transform([train_texts[i] for i in train])
        models = [tier1.GroupModel(name, encoding, fitted_params, config["min_support"], seed).fit(X, labels[train, g])
                  for g in range(len(GROUPS))]
        output = {}
        for variant, target in targets.items():
            X_test = vectorizer.transform([target[i] for i in test])
            output[variant] = np.column_stack([m.predict(X_test)[0] for m in models])
        return output

    output = fit_predict(texts["clean"], texts)
    for mask in MASKS:
        if mask in texts:
            output[f"{mask}+retrained"] = fit_predict(texts[mask], {mask: texts[mask]})[mask]
    return output


def run_tier1(dev: DevSet, variants: dict[str, list[dict]], config: dict, jobs: int) -> tuple[dict[str, np.ndarray], float]:
    """Levels per variant, and the share of clean levels equal to those the Phase 5 run recorded."""
    from joblib import Parallel, delayed
    phase5 = compare.load_run(baselines._path(config["runs"]["tier0-1"]))
    compare.check(dev, {"tier0-1": phase5}, config["evaluation"])
    model, tier1_config = config["tier1"]["model"], phase5["config"]["tier1"]
    params = phase5["result"]["models"][model]["params"]
    seeds = config["evaluation"]["seeds"]
    splits = repeated_folds(dev.labels, dev.groups, config["evaluation"]["folds"], seeds)
    tasks = [(r, train, test) for r, repeat in enumerate(splits) for train, test in repeat]
    if len(params) != len(tasks):
        raise ValueError(f"the Phase 5 run records {len(params)} parameter sets for {len(tasks)} outer folds")
    texts = {"clean": [r["text"] for r in dev.records], **{n: [r["text"] for r in rs] for n, rs in variants.items()}}
    outputs = Parallel(n_jobs=jobs)(
        delayed(_tier1_fold)(texts, dev.labels, train, test, model, chosen, tier1_config, seeds[r])
        for (r, train, test), chosen in zip(tasks, params))
    levels = {name: np.zeros((len(seeds), *dev.labels.shape), dtype=int) for name in outputs[0]}
    for (r, _, test), output in zip(tasks, outputs):
        for name, predicted in output.items():
            levels[name][r, test] = predicted
    recorded = compare.arrays(phase5, model, dev.ids)[0]
    return levels, float((levels["clean"] == recorded).mean())


def run_branch_e(dev: DevSet, variants: dict[str, list[dict]], affected: dict[str, np.ndarray], config: dict, device,
                 encoder=None, bi_encoder=None, copies: dict[int, dict] | None = None,
                 silver: list[dict] | None = None) -> tuple[dict[str, np.ndarray], float, dict]:
    """Levels per variant, the share of clean levels equal to those the Phase 7 run recorded, and the training record.

    The last two arguments change the training data (branch_e_silver.py). `copies` gives CVs, by their position in dev, a
    copy without diacritics that is trained on wherever the CV is. The span model first learns from the `silver` records,
    once per seed; records with the same id stay on one side of its stopping split.
    """
    from . import branch_e, indicators, tier2
    phase7 = compare.load_run(baselines._path(config["runs"]["branch_e"]))
    compare.check(dev, {"branch_e": phase7}, config["evaluation"])
    settings = phase7["config"]
    spec, name = settings["branch_e"], config["branch_e"]["model"]
    variant, training = spec["variants"][name], spec["bio"]["training"]
    bio_spec, bi_spec = spec["bio"]["encoders"][variant["bio_encoder"]], spec["bi_encoders"][variant["bi_encoder"]]
    lexicon = tier0.Lexicon.load(baselines._path(settings["tier0"]["lexicon"]))
    catalog = indicators.catalog(from_seed(baselines._path(settings["framework"]["seed"])))
    encoder = encoder or tier2.load_encoder(variant["bio_encoder"], bio_spec)
    pad = encoder.special[2]
    texts = {"clean": dev.records, **variants}
    rewritten = {"clean": np.ones(len(dev.records), dtype=bool), **affected}

    def tokenize(records):
        return [branch_e.tokenize_for_bio(r, encoder, bio_spec["max_length"], training["max_windows"]) for r in records]

    windows = {n: tokenize(records) for n, records in texts.items()}
    copied = np.array(sorted(copies or {}), dtype=int)
    copy_records = [copies[i] for i in copied]
    training_windows = windows["clean"] + tokenize(copy_records)

    def with_copies(index):
        return np.concatenate([index, len(dev.records) + np.flatnonzero(np.isin(copied, index))])

    rules = {n: [branch_e.rule_spans(r, lexicon, include_weak=spec["include_weak_rule_spans"]) for r in records]
             for n, records in texts.items()}

    seeds = config["evaluation"]["seeds"]
    splits = repeated_folds(dev.labels, dev.groups, config["evaluation"]["folds"], seeds)
    spans = [{n: {} for n in texts} for _ in seeds]
    record = {"pretraining": [], "folds": []}
    silver_windows = tokenize(silver or [])
    for r, seed in enumerate(seeds):
        pretrained = None
        if silver:
            groups = np.unique([s["id"] for s in silver], return_inverse=True)[1]
            labels = np.array([[s["levels"][g] for g in GROUPS] for s in silver])
            fit, stop = folds(labels, groups, training["stop_folds"], seed)[0]
            tier2.seed_everything(seed)
            model = branch_e.BioModel(encoder.build(), dropout=training["dropout"]).to(device)
            record["pretraining"].append({"seed": seed, "fit": len(fit), "stop": len(stop), **branch_e.fine_tune_bio(
                model, silver_windows, fit, stop, {**training, **config["pretraining"]}, pad, device, seed)})
            pretrained = {k: v.detach().to("cpu", copy=True) for k, v in model.state_dict().items()}
            print(f"Pre-training {r + 1} of {len(seeds)}: {record['pretraining'][-1]}", flush=True)
            del model
        for f, (train, test) in enumerate(splits[r]):
            tier2.seed_everything(seed * 100 + f)
            fit, stop = folds(dev.labels[train], dev.groups[train], min(training["stop_folds"], max(2, len(train) // 4)), seed + f)[0]
            model = branch_e.BioModel(encoder.build(), dropout=training["dropout"]).to(device)
            if pretrained:
                model.load_state_dict(pretrained)
            record["folds"].append({"seed": seed, "fold": f, **branch_e.fine_tune_bio(
                model, training_windows, with_copies(train[fit]), with_copies(train[stop]), training, pad, device, seed + f)})
            for n, records in texts.items():
                index = test[rewritten[n][test]]
                probabilities = branch_e.predict_bio_windows(model, windows[n], index, pad, device, training["batch_windows"])
                for i in index:
                    found = branch_e.decode_bio_spans(
                        records[i], windows[n][i], probabilities[i], lexicon, prob_threshold=training["prob_threshold"],
                        min_chars=training["min_span_chars"], min_words=training["min_span_words"])
                    spans[r][n][i] = branch_e.merge_candidate_spans(found, rules[n][i])
            print(f"Span model {r * len(splits[r]) + f + 1} of {len(seeds) * len(splits[r])}", flush=True)
            del model

    bi_encoder = bi_encoder or indicators.BiEncoder.from_spec(variant["bi_encoder"], bi_spec, device=device)
    embeddings = bi_encoder.encode([i.render(bi_spec.get("indicator_language", spec["indicator_language"])) for i in catalog],
                                   kind="passage")
    gold = branch_e._gold_span_records(dev.records + copy_records, lexicon)
    needed = sorted({s.text for repeat in spans for found in repeat.values() for document in found.values() for s in document}
                    | {s.text for document in gold for s, _, _ in document})
    print(f"Encoding {len(needed)} spans", flush=True)
    vectors = dict(zip(needed, bi_encoder.encode(needed, kind="query")))
    base = {**indicators.DEFAULT_MATCH_PARAMS, **spec["matching"], **(variant.get("matching") or {})}

    def match(matcher, document, params):
        return matcher.match(document, np.vstack([vectors[s.text] for s in document]), params=params) if document else []

    levels = {n: np.zeros((len(seeds), *dev.labels.shape), dtype=int) for n in texts}
    for r in range(len(seeds)):
        clean = [spans[r]["clean"][i] for i in range(len(dev.records))]
        extracted = clean + [spans[r]["no_diacritics"][i] for i in copied]
        for train, test in splits[r]:
            matcher = branch_e._fit_fold_supervised_matcher(with_copies(train), gold, extracted, vectors, catalog, embeddings,
                                                            C=variant.get("supervised_C", 1.0))
            loose = [match(matcher, clean[i], {**base, "match_threshold": 0.0}) for i in train]
            tuned = branch_e._tune_thresholds(loose, [clean[i] for i in train], dev.labels[train], catalog, base,
                                              tuple(settings["evaluation"]["learnable_groups"]), spec["threshold_quantiles"])
            for n in texts:
                for i in test:
                    if not rewritten[n][i]:
                        levels[n][r, i] = levels["clean"][r, i]
                        continue
                    document = spans[r][n][i]
                    inferred = indicators.infer_levels(match(matcher, document, tuned), catalog, document, params=tuned)
                    levels[n][r, i] = [inferred[g]["level"] for g in GROUPS]
        print(f"Levels of repeat {r + 1} of {len(seeds)}", flush=True)
    recorded = compare.arrays(phase7, name, dev.ids)[0]
    return levels, float((levels["clean"] == recorded).mean()), record


def _tier3_client(config: dict, api_key: str) -> tuple[tier3.CachedClient, dict]:
    phase6 = yaml.safe_load((baselines._path(config["runs"]["tier3"]) / "config.yaml").read_text(encoding="utf-8"))
    t3 = phase6["tier3"]
    profile = AnnotatorProfile(
        name="tier3", prompt_version=tier3.PROMPT_VERSION, base_url=t3["base_url"], api_key=api_key, model=t3["model"],
        temperature=t3["temperature"], seed=t3["seed"], json_mode=t3["json_mode"], timeout_seconds=t3["timeout_seconds"],
        max_tokens=t3["max_tokens"], extra_body=t3["extra_body"])
    return tier3.CachedClient(profile, baselines._path(t3["cache"])), {**t3, "framework": phase6["framework"]}


def changed(dev: DevSet, records: list[dict]) -> np.ndarray:
    return np.array([a["text"] != b["text"] for a, b in zip(dev.records, records)])


def run_tier3(dev: DevSet, variants: dict[str, list[dict]], affected: dict[str, np.ndarray], config: dict,
              api_key: str) -> tuple[dict[str, np.ndarray], dict]:
    """Levels per variant and the calls made. CVs that may not be sent leave `affected` and keep their level."""
    recorded = compare.arrays(compare.load_run(baselines._path(config["runs"]["tier3"])), config["tier3"]["model"], dev.ids)[0]
    client, t3 = _tier3_client(config, api_key)
    framework = from_seed(baselines._path(t3["framework"]))
    tier3.refuse_annotator_model(dev.records, t3["model"])
    levels, calls = {"clean": recorded[:1], "clean_rerun": recorded[1:2]}, {}
    for name, records in variants.items():
        # Rewriting can join digits into something that looks like a phone number; such a CV is never sent.
        safe = np.array([not guard.residual_identifiers(r["text"]) for r in records])
        affected[name] &= safe
        index = np.flatnonzero(affected[name])
        tier3.refuse_unsafe([records[i] for i in index])
        with ThreadPoolExecutor(max_workers=t3["workers"]) as pool:
            outcomes = list(pool.map(lambda i: tier3.label(client, framework, records[i], [], 0), index))
        predicted = recorded[0].copy()
        if len(index):
            predicted[index] = tier3.arrays(outcomes)[0]
        levels[name] = predicted[None]
        costs = [o["cost_usd"] for o in outcomes]
        calls[name] = {"calls": len(outcomes), "not_sent": int((~safe).sum()), "valid": sum(o["valid"] for o in outcomes),
                       "cost_usd": None if None in costs else float(sum(costs))}
        print(f"{name}: {calls[name]}", flush=True)
    return levels, calls


def summarise(dev: DevSet, levels: dict[str, np.ndarray], affected: dict[str, np.ndarray], config: dict) -> dict:
    """Per variant: metrics, paired differences from the clean text, and how many cells changed level.

    Change rates count only CVs whose text the variant changed. A retrained model changes for every CV.
    """
    evaluation = config["evaluation"]
    learnable = tuple(evaluation["learnable_groups"])
    samples = metrics.bootstrap(dev.labels, {n: list(v) for n, v in levels.items()}, evaluation["bootstrap"],
                                evaluation["bootstrap_seed"], learnable)
    differences = metrics.difference_intervals(samples, "clean")
    clean = levels["clean"]
    result = {}
    for name, predicted in levels.items():
        stats = metrics.repeated(dev.labels, list(predicted), learnable)
        entry = {"metrics": {m: stats[m]["mean"] for m in METRICS}}
        if name != "clean":
            mask = affected.get(name, np.ones(len(dev.labels), dtype=bool))
            before, after = clean[:, mask], predicted[:, mask]
            entry |= {"documents_compared": int(mask.sum()),
                      "difference": {m: entry["metrics"][m] - result["clean"]["metrics"][m] for m in METRICS},
                      "difference_ci95": {m: differences[name][m] for m in METRICS},
                      "cells_changed": float((before != after).mean()) if mask.any() else 0.0,
                      "cells_lower": float((after < before).mean()) if mask.any() else 0.0,
                      "cells_higher": float((after > before).mean()) if mask.any() else 0.0,
                      "evidence_lost": _share(((before > 0) & (after == 0)).sum(), (before > 0).sum())}
        result[name] = entry
    return result


def _share(a, b) -> float | None:
    return float(a / b) if b else None


def render(result: dict, config: dict) -> str:
    lines = [f"# Sensitivity of {result['tier']} to rewritten CVs", "",
             f"{result['dataset']}: {result['documents']} development CVs; the locked test set was not read. "
             f"Difference from the original text with a paired 95% bootstrap interval "
             f"({config['evaluation']['bootstrap']} resamples).", "",
             "| Variant | CVs compared | " + " | ".join(METRICS) + " | Cells changed | Lower / higher | Evidence lost |",
             "|---|---|" + "---|" * len(METRICS) + "---|---|---|"]
    for name, entry in result["variants"].items():
        values = entry["metrics"]
        if name == "clean":
            lines.append(f"| clean | — | " + " | ".join(baselines._fmt(values[m], 3) for m in METRICS) + " | — | — | — |")
            continue
        cells = []
        for m in METRICS:
            low, high = entry["difference_ci95"][m]
            cell = f"{baselines._fmt(values[m], 3)} ({entry['difference'][m]:+.3f}; {low:+.3f} to {high:+.3f})"
            cells.append(f"**{cell}**" if low > 0 or high < 0 else cell)
        lost = "—" if entry["evidence_lost"] is None else f"{entry['evidence_lost'] * 100:.1f}%"
        lines.append(f"| {name} | {entry['documents_compared']} | " + " | ".join(cells)
                     + f" | {entry['cells_changed'] * 100:.1f}% | {entry['cells_lower'] * 100:.1f}% / "
                       f"{entry['cells_higher'] * 100:.1f}% | {lost} |")
    lines += ["", "- Bold: the interval excludes 0. For MAE and false_evidence_rate lower is better.",
              "- Cells changed: CV × group cells with another level than for the original text, among the CVs whose text "
              "the variant changed (all CVs for a retrained model). Evidence lost: cells above level 0 that fall to 0.",
              "- The metrics cover all development CVs, so a variant that changes few CVs moves them little."]
    if "clean_agreement" in result:
        phase = 7 if result["tier"] == "branch_e" else 5
        lines.append(f"- {result['clean_agreement'] * 100:.2f}% of the refitted clean levels equal those of the Phase {phase} run.")
    if "calls" in result:
        lines += ["- clean_rerun is a second Phase 6 run on the original text: the change the LLM shows without any rewriting.",
                  f"- LLM calls: {json.dumps(result['calls'])}"]
    return "\n".join(lines) + "\n"


def write_run(parent: Path, name: str, started: datetime, config_text: str, dev: DevSet, levels: dict[str, np.ndarray],
              result: dict, report: str) -> Path:
    run_dir = parent / f"{started:%Y%m%dT%H%M%SZ}-{name}-{hashlib.sha256(config_text.encode()).hexdigest()[:8]}"
    run_dir.mkdir(parents=True)
    (run_dir / "config.yaml").write_text(config_text, encoding="utf-8")
    (run_dir / "environment.json").write_text(json.dumps(baselines.environment(), indent=2), encoding="utf-8")
    with (run_dir / "predictions.jsonl").open("w", encoding="utf-8") as handle:
        for variant, predicted in levels.items():
            for r, repeat in enumerate(predicted):
                for document, row in zip(dev.ids, repeat):
                    handle.write(json.dumps({"variant": variant, "repeat": r, "id": document,
                                             "levels": dict(zip(GROUPS, row.tolist()))}) + "\n")
    (run_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "sensitivity.md").write_text(report, encoding="utf-8")
    print(report)
    print(f"Run: {run_dir}")
    return run_dir


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--tier", required=True, choices=["tier0", "tier1", "tier3", "branch_e"])
    parser.add_argument("--out", type=Path, help="parent directory for the run (default: the config's output)")
    parser.add_argument("--jobs", type=int, default=-1, help="parallel outer folds of Tier 1 (default: all CPUs)")
    parser.add_argument("--dry-run", action="store_true", help="only count the CVs each variant changes")
    args = parser.parse_args()
    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    variants = {name: variant_records(dev.records, name, config["variants"]["seed"]) for name in config["variants"]["names"]}
    affected = {name: changed(dev, records) for name, records in variants.items()}
    print({name: int(mask.sum()) for name, mask in affected.items()}, flush=True)
    if args.dry_run:
        return

    started = datetime.now(timezone.utc)
    result = {"tier": args.tier, "dataset": dev.version, "manifest_sha256": dev.manifest_sha256,
              "documents": len(dev.records), "started_at": started.isoformat()}
    if args.tier == "tier0":
        levels = run_tier0(dev, variants, config)
    elif args.tier == "tier1":
        levels, result["clean_agreement"] = run_tier1(dev, variants, config, args.jobs)
    elif args.tier == "branch_e":
        import torch
        if not torch.cuda.is_available():
            parser.error("no CUDA GPU: run Branch E on the training PC")
        levels, result["clean_agreement"], _ = run_branch_e(dev, variants, affected, config, torch.device("cuda"))
    else:
        api_key = os.environ.get("CV_TIER3_API_KEY", "").strip()
        if not api_key:
            parser.error("set CV_TIER3_API_KEY")
        levels, result["calls"] = run_tier3(dev, variants, affected, config, api_key)
    result["variants"] = summarise(dev, levels, affected, config)

    write_run(args.out or baselines._path(config["output"]), f"sensitivity-{args.tier}", started, config_text, dev, levels,
              result, render(result, config))


if __name__ == "__main__":
    main()
