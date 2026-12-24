"""Fit the final Branch E models on the development CVs and save them for a model bundle (thesis §2.10, §2.15).

The fit is the one evaluated on the locked test set (`eval_test.stage_gpu`): the primary variant, the same
seed and early-stopping split, and thresholds tuned on the development CVs. The test set is not read.

It fine-tunes XLM-R, so it runs on a CUDA machine only:
  PYTHONPATH=src python -m cv_analyzer.research.export_branch_e --out data/cv-private/branch-e/v1
  PYTHONPATH=src python -m cv_analyzer.research.package_bundle ... --branch-e-export data/cv-private/branch-e/v1
"""
import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import sklearn
import torch
import transformers
import yaml
from safetensors.torch import save_file

from ..annotation.framework import from_seed
from ..serving import evidence
from . import baselines, branch_e, indicators, tier0, tier2
from .dataset import GROUPS
from .eval.data import DevSet, load_dev
from .eval.folds import folds

SEED = 11


def export(dev: DevSet, config: dict, out: Path, device: torch.device, *, encoder: tier2.Encoder | None = None,
           bi_encoder: indicators.BiEncoder | None = None) -> dict:
    """Fit, save and reload the models; returns the settings with the training history and the reload check."""
    out.mkdir(parents=True)
    spec = config["branch_e"]
    variant = spec["variants"][spec["primary_variant"]]
    training = spec["bio"]["training"]
    lexicon = tier0.Lexicon.load(baselines._path(config["tier0"]["lexicon"]))
    framework = from_seed(baselines._path(config["framework"]["seed"]))
    catalog = indicators.catalog(framework)
    encoder = encoder or tier2.load_encoder(variant["bio_encoder"], spec["bio"]["encoders"][variant["bio_encoder"]])
    bi_spec = spec["bi_encoders"][variant["bi_encoder"]]
    settings = {
        "variant": spec["primary_variant"], "dataset_version": dev.version, "seed": SEED,
        "max_length": int(encoder.spec["max_length"]), "max_windows": int(training["max_windows"]),
        "batch_windows": int(training["batch_windows"]), "prob_threshold": float(training["prob_threshold"]),
        "min_span_chars": int(training["min_span_chars"]), "min_span_words": int(training["min_span_words"]),
        "include_weak_rule_spans": bool(spec["include_weak_rule_spans"]),
        "libraries": {"torch": torch.__version__, "transformers": transformers.__version__, "scikit-learn": sklearn.__version__},
    }

    windows = [branch_e.tokenize_for_bio(r, encoder, settings["max_length"], settings["max_windows"]) for r in dev.records]
    fit, stop = folds(dev.labels, dev.groups, training["stop_folds"], SEED)[0]
    tier2.seed_everything(SEED * 100 + 1)
    bio = branch_e.BioModel(encoder.build(), dropout=float(training["dropout"])).to(device)
    settings["training"] = branch_e.fine_tune_bio(bio, windows, fit, stop, training, encoder.special[2], device, SEED)
    print(f"BIO model: {settings['training']}", flush=True)

    bi = bi_encoder or indicators.BiEncoder.from_spec(variant["bi_encoder"], bi_spec, device=device)
    settings["bi_encoder"] = {**bi_spec, "revision": getattr(bi.model.config, "_commit_hash", None)}
    embeddings = bi.encode([i.render(spec["indicator_language"]) for i in catalog], kind="passage")
    unfitted = indicators.SupervisedIndicatorMatcher(catalog, embeddings)
    model = evidence.EvidenceModel(settings, encoder, bio.eval(), bi, unfitted, lexicon, device)
    spans = [model.candidates(r) for r in dev.records]
    gold = branch_e._gold_span_records(dev.records, lexicon)
    texts = sorted({s.text for doc in spans for s in doc} | {s.text for doc in gold for s, _, _ in doc})
    vectors = dict(zip(texts, bi.encode(texts, kind="query")))
    matcher = branch_e._fit_fold_supervised_matcher(np.arange(len(dev.records)), gold, spans, vectors, catalog, embeddings)

    base = {**indicators.DEFAULT_MATCH_PARAMS, **spec["matching"]}
    loose = [matcher.match(doc, np.vstack([vectors[s.text] for s in doc]), params={**base, "match_threshold": 0.0}) if doc else []
             for doc in spans]
    settings["matching"] = branch_e._tune_thresholds(loose, spans, dev.labels, catalog, base,
                                                     tuple(config["evaluation"]["learnable_groups"]), spec["threshold_quantiles"])
    print(f"Level thresholds: {settings['matching']['level_thresholds']}", flush=True)

    (out / evidence.BIO).mkdir()
    save_file({k: v.half().contiguous().cpu() for k, v in bio.state_dict().items()}, out / evidence.BIO / evidence.BIO_WEIGHTS)
    bio.encoder.config.save_pretrained(out / evidence.BIO)
    encoder.tokenizer.save_pretrained(out / evidence.BIO)
    joblib.dump(matcher, out / evidence.MATCHER, compress=3)
    (out / evidence.SETTINGS).write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    fitted = evidence.EvidenceModel(settings, encoder, bio, bi, matcher, lexicon, device)
    before = [fitted.predict(r) for r in dev.records]
    bi.model.half().save_pretrained(out / evidence.BI_ENCODER)
    bi.tokenizer.save_pretrained(out / evidence.BI_ENCODER)

    reloaded = evidence.EvidenceModel.load(out, framework, lexicon, str(device))
    after = [reloaded.predict(r) for r in dev.records]

    def located(prediction, group):
        return {(s["start"], s["end"], s["indicator"]) for s in prediction[group]}

    changed = sum(located(a, g) != located(b, g) for a, b in zip(before, after) for g in GROUPS)
    return {**settings, "reload_check": {"groups": len(before) * len(GROUPS), "changed": changed}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", type=Path, default=Path("src/cv_analyzer/research/configs/branch-e-cvds-v2.yaml"))
    parser.add_argument("--out", type=Path, required=True, help="new folder below data/cv-private")
    args = parser.parse_args()
    if not torch.cuda.is_available():
        parser.error("no CUDA GPU: run this on the training PC")
    if args.out.exists():
        parser.error(f"{args.out} already exists")
    config = yaml.safe_load(baselines._path(str(args.config)).read_text(encoding="utf-8"))
    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    result = export(dev, config, args.out, torch.device("cuda"))
    print(f"Reload check: {result['reload_check']}")
    print(f"Export: {args.out}")


if __name__ == "__main__":
    main()
