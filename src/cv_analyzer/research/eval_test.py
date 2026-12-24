"""Single-open final evaluation on the locked cvds-v2 test set (56 CVs) for thesis Table 3.8.

Strictly preserves zero test-set leakage:
- Verifies test.lock.json and every test CV's SHA-256 hash against the locked manifest.
- Every hyperparameter, threshold, temperature T, and abstention cutoff tau is frozen from the
  Phase 5–7 development runs and cv-bundle-v1; nothing is tuned on test.jsonl.
- Reports both all 56 locked test CVs and the 53-CV subset excluding the 3 test CVs that served as
  prompt-example sources (Appendix G.3.3; owner decision 2026-12-20).

Staged CLI so Mac and RTX 5070 Ti PC can each run their native parts into one shared directory:
  1. Mac (fast, <2s):    PYTHONPATH=src python -m cv_analyzer.research.eval_test --stage mac-fast
  2. Mac (Tier 3 API):   CV_TIER3_API_KEY=... PYTHONPATH=src python -m cv_analyzer.research.eval_test --stage tier3
  3. PC (RTX 5070 Ti):   PYTHONPATH=src python -m cv_analyzer.research.eval_test --stage gpu
  4. Mac (final tables): PYTHONPATH=src python -m cv_analyzer.research.eval_test --stage finalize
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import torch
import yaml

from ..annotation.framework import from_seed
from ..annotation.llm import AnnotatorProfile
from ..bundle import verify_bundle
from . import baselines, branch_e, calibration, compare, ensemble, error_analysis, indicators, splits, tier0, tier2, tier3
from .dataset import GROUPS, file_sha256, gold_levels, is_complete, load, text_sha256
from .eval.data import DevSet, load_dev
from .eval.folds import folds

# The three test CVs traced in Appendix G.3.3 as sources of paraphrased boundary-rule examples in guide v4 / Tier 3 prompt.
PROMPT_EXAMPLE_TEST_PREFIXES = ("d407037b", "480486d9", "d6280fd7")


def load_locked_test(manifest_path: Path, lock_path: Path, splits_dir: Path) -> DevSet:
    """Load and cryptographically verify the locked test split (never mutates the lock)."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    test_file = splits_dir / "test.jsonl"
    if not test_file.is_file():
        raise FileNotFoundError(f"Missing locked test split: {test_file}")

    documents = {d["id"]: d for d in manifest["documents"] if d["split"] == "test"}
    records = []
    for record in load(test_file):
        entry = documents.get(record["id"])
        if entry is None:
            raise ValueError(f"{record['id']} in test.jsonl is not a test document of the manifest")
        if text_sha256(record) != entry["text_sha256"]:
            raise ValueError(f"{record['id']}: text does not match manifest hash")
        if not is_complete(record):
            raise ValueError(f"{record['id']}: gold labels are incomplete")
        records.append(record)

    if set(lock.get("test_ids") or []) != {r["id"] for r in records}:
        raise ValueError("test.jsonl document IDs do not match test.lock.json")
    actual_sha = splits.lock_digest([(r["id"], text_sha256(r)) for r in records])
    if lock.get("test_sha256") and actual_sha != lock["test_sha256"]:
        raise ValueError(f"test.jsonl lock digest mismatch: expected {lock['test_sha256'][:12]}, got {actual_sha[:12]}")
    records.sort(key=lambda r: r["id"])
    return DevSet(
        version=manifest["dataset_version"],
        manifest_sha256=file_sha256(manifest_path),
        records=records,
        labels=np.array([[gold_levels(r)[g] for g in GROUPS] for r in records], dtype=int),
        groups=np.array([documents[r["id"]]["group"] for r in records]),
        splits=np.array(["test"] * len(records)),
    )


def _write_pred(out_dir: Path, filename: str, payload: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / filename
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    return path


def stage_mac_fast(test: DevSet, bundle_dir: Path, out_dir: Path) -> None:
    """Evaluate frozen Tier 0 lexicon and frozen full-dev Tier 1 logreg-cumulative from cv-bundle-v1."""
    bundle = verify_bundle(bundle_dir)
    lex = tier0.Lexicon.load(bundle.artifact_path("lexicon"))

    t0 = time.perf_counter()
    t0_levels, t0_conf = tier0.predict(test.records, lex)
    t0_sec = (time.perf_counter() - t0) / len(test.records)
    t0_has_span = np.zeros((len(test.records), len(GROUPS)), dtype=bool)
    for i, rec in enumerate(test.records):
        analysed = tier0.analyse(rec, lex)
        for gi, g in enumerate(GROUPS):
            t0_has_span[i, gi] = len(analysed[g]["hits"]) > 0

    _write_pred(out_dir, "preds_tier0.json", {
        "model": "tier0",
        "bundle_version": bundle.version,
        "ids": test.ids,
        "levels": [t0_levels.tolist()],
        "confidence": [t0_conf.tolist()],
        "has_span": [t0_has_span.tolist()],
        "seconds_per_cv": round(t0_sec, 6),
    })

    t1_art = joblib.load(bundle.artifact_path("tier1_model"))
    vec = t1_art["vectorizer"]
    classifiers = t1_art["classifiers"]
    t1_start = time.perf_counter()
    X_test = vec.transform([r["text"] for r in test.records])
    t1_levels = np.zeros((len(test.records), len(GROUPS)), dtype=int)
    t1_conf = np.zeros((len(test.records), len(GROUPS)), dtype=float)
    for gi, g in enumerate(GROUPS):
        lvl, conf = classifiers[g].predict(X_test)
        t1_levels[:, gi] = lvl
        t1_conf[:, gi] = conf
    t1_sec = (time.perf_counter() - t1_start) / len(test.records)

    _write_pred(out_dir, "preds_tier1.json", {
        "model": "logreg-cumulative",
        "bundle_version": bundle.version,
        "ids": test.ids,
        "levels": [t1_levels.tolist()],
        "confidence": [t1_conf.tolist()],
        "has_span": [np.zeros_like(t1_levels, dtype=bool).tolist()],
        "seconds_per_cv": round(t1_sec, 6),
    })
    print(f"[mac-fast] Wrote preds_tier0.json ({t0_sec*1000:.2f} ms/CV) and preds_tier1.json ({t1_sec*1000:.2f} ms/CV) -> {out_dir}")


def stage_tier3(test: DevSet, tier3_cfg_path: Path, out_dir: Path) -> None:
    """Evaluate Tier 3 (DeepSeek V4.1 Flash zero-shot × 3 repeats) on locked test CVs with PII & annotator guards."""
    cfg = yaml.safe_load(tier3_cfg_path.read_text(encoding="utf-8"))
    t3_cfg = cfg["tier3"]
    api_key = os.environ.get("CV_TIER3_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Set CV_TIER3_API_KEY before running --stage tier3")

    # Enforce Tier 3's exact PII guard and annotator-model guard before sending a single token.
    tier3.refuse_unsafe(test.records)
    tier3.refuse_annotator_model(test.records, t3_cfg["model"])

    framework = from_seed(baselines._path(cfg["framework"]))
    cache_dir = baselines._path(t3_cfg["cache"])
    repeats = int(t3_cfg.get("repeats", 3))
    base_seed = int(t3_cfg.get("seed", 7))
    workers = int(t3_cfg.get("workers", 8))

    base_profile = AnnotatorProfile(
        name="tier3",
        prompt_version=tier3.PROMPT_VERSION,
        base_url=t3_cfg["base_url"],
        api_key=api_key,
        model=t3_cfg["model"],
        temperature=float(t3_cfg.get("temperature", 0.2)),
        seed=base_seed,
        json_mode=bool(t3_cfg.get("json_mode", True)),
        timeout_seconds=float(t3_cfg.get("timeout_seconds", 180)),
        max_tokens=int(t3_cfg.get("max_tokens", 16000)),
        extra_body=t3_cfg.get("extra_body"),
    )
    client = tier3.CachedClient(base_profile, cache_dir)

    tasks = [(r, idx, rec) for r in range(repeats) for idx, rec in enumerate(test.records)]
    outcomes_by_repeat: list[list[dict]] = [[{} for _ in test.records] for _ in range(repeats)]
    levels = np.zeros((repeats, len(test.records), len(GROUPS)), dtype=int)
    confidence = np.zeros((repeats, len(test.records), len(GROUPS)), dtype=float)
    has_span = np.zeros((repeats, len(test.records), len(GROUPS)), dtype=bool)
    calls_log: list[dict[str, Any]] = []

    def _run_one(item):
        r, idx, rec = item
        res = tier3.label(client, framework, rec, [], r)
        return r, idx, res

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for r, idx, res in pool.map(_run_one, tasks):
            outcomes_by_repeat[r][idx] = res
            for gi, g in enumerate(GROUPS):
                g_out = res["groups"][g]
                levels[r, idx, gi] = int(g_out["level"]) if g_out["level"] is not None else 0
                confidence[r, idx, gi] = float(g_out["confidence"]) if (
                    g_out["level"] is not None and g_out["confidence"] is not None
                ) else 0.0
                has_span[r, idx, gi] = bool(g_out["spans"])
            calls_log.append({"mode": "zero_shot", "repeat": r, **res})

    calls_log.sort(key=lambda x: (x["repeat"], x["id"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "calls_tier3.jsonl").open("w", encoding="utf-8") as handle:
        for row in calls_log:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    ops = tier3.operations(outcomes_by_repeat, test.records, t3_cfg.get("price_per_million") or {})
    latencies = [float(c["latency_s"]) for c in calls_log if c.get("latency_s") is not None]

    _write_pred(out_dir, "preds_tier3.json", {
        "model": "tier3-zero_shot",
        "prompt_version": tier3.PROMPT_VERSION,
        "llm_model": t3_cfg["model"],
        "ids": test.ids,
        "levels": levels.tolist(),
        "confidence": confidence.tolist(),
        "has_span": has_span.tolist(),
        "seconds_per_cv": round(float(np.mean(latencies)), 4) if latencies else None,
        "operations": ops,
    })
    print(f"[tier3] Done {ops['calls']} calls, valid={ops['json_valid']*100:.1f}%, "
          f"cost/CV=${ops['cost_per_cv_usd'] or 0:.4f}, stability={ops['stability_all_repeats']*100:.1f}% -> {out_dir}")


def stage_gpu(
    dev: DevSet,
    test: DevSet,
    tier2_cfg_path: Path,
    branch_e_cfg_path: Path,
    branch_e_dev_run: Path,
    out_dir: Path,
    *,
    device: torch.device,
) -> None:
    """Fit 1 final Tier 2 (xlmr-coral) and 1 final Branch E (hybrid-xlmr-bge-m3-sup) on 338 dev CVs, predict 56 test CVs."""
    seed = 11

    # --- 1. Tier 2 final model: xlmr-coral ---
    t2_cfg = yaml.safe_load(tier2_cfg_path.read_text(encoding="utf-8"))
    v_cfg = tier2.variant_config(t2_cfg, "xlmr-coral")
    xlmr_spec = t2_cfg["tier2"]["encoders"]["xlmr"]
    xlmr_enc = tier2.load_encoder("xlmr", xlmr_spec)
    all_records = dev.records + test.records
    all_docs, _ = tier2.document_windows(all_records, xlmr_enc, v_cfg["text"], v_cfg["max_windows"])
    n_dev = len(dev.records)
    dev_docs, test_docs = all_docs[:n_dev], all_docs[n_dev:]

    tier2.seed_everything(seed * 100)
    stop_splits = folds(dev.labels, dev.groups, v_cfg["stop_folds"], seed)
    fit_idx, stop_idx = stop_splits[0]
    head = tier2.Head(v_cfg["head"], dev.labels[fit_idx], v_cfg["min_support"], v_cfg["class_weights"]).tensors(device)
    model = tier2.Model(xlmr_enc.build(), v_cfg["head"], v_cfg["dropout"]).start_at(head.prior).to(device)
    _, _, pad = xlmr_enc.special
    t2_hist = tier2.fine_tune(model, head, dev_docs, head.targets(dev.labels), fit_idx, stop_idx, v_cfg, pad, device, seed)

    t2_inf0 = time.perf_counter()
    test_logits = tier2.predict_logits(model, test_docs, np.arange(len(test.records)), v_cfg["max_tokens"], pad, device).cpu().numpy()
    t2_sec = (time.perf_counter() - t2_inf0) / len(test.records)
    t2_levels, t2_conf = head.predict(test_logits)

    _write_pred(out_dir, "preds_tier2.json", {
        "model": "xlmr-coral",
        "ids": test.ids,
        "levels": [t2_levels.tolist()],
        "confidence": [t2_conf.tolist()],
        "has_span": [np.zeros_like(t2_levels, dtype=bool).tolist()],
        "seconds_per_cv": round(t2_sec, 4),
        "training": t2_hist,
    })
    print(f"[gpu] Tier 2 xlmr-coral done ({t2_hist['epochs']} epochs, best {t2_hist['best_epoch']}, {t2_sec*1000:.1f} ms/CV)")
    del model
    gc.collect()
    if device.type == "cuda":
        torch.cuda.empty_cache()

    # --- 2. Branch E final model: hybrid-xlmr-bge-m3-sup ---
    be_cfg = yaml.safe_load(branch_e_cfg_path.read_text(encoding="utf-8"))
    lex = tier0.Lexicon.load(baselines._path(be_cfg["tier0"]["lexicon"]))
    fw = from_seed(baselines._path(be_cfg["framework"]["seed"]))
    inds = indicators.catalog(fw)
    bio_train_cfg = be_cfg["branch_e"]["bio"]["training"]
    min_chars = int(bio_train_cfg.get("min_span_chars", 20))
    min_words = int(bio_train_cfg.get("min_span_words", 3))
    max_len = int(xlmr_spec["max_length"])
    max_win = int(bio_train_cfg.get("max_windows", 16))

    dev_bio_wins = [branch_e.tokenize_for_bio(r, xlmr_enc, max_len, max_win) for r in dev.records]
    test_bio_wins = [branch_e.tokenize_for_bio(r, xlmr_enc, max_len, max_win) for r in test.records]

    tier2.seed_everything(seed * 100 + 1)
    bio_model = branch_e.BioModel(xlmr_enc.build(), dropout=float(bio_train_cfg.get("dropout", 0.1))).to(device)
    bio_hist = branch_e.fine_tune_bio(bio_model, dev_bio_wins, fit_idx, stop_idx, bio_train_cfg, pad, device, seed)

    # Extract BIO spans on dev (for negative mining) and on test.
    dev_bio_probs = branch_e.predict_bio_windows(bio_model, dev_bio_wins, np.arange(n_dev), pad, device,
                                                 batch_windows=int(bio_train_cfg.get("batch_windows", 16)))
    be_inf0 = time.perf_counter()
    test_bio_probs = branch_e.predict_bio_windows(bio_model, test_bio_wins, np.arange(len(test.records)), pad, device,
                                                  batch_windows=int(bio_train_cfg.get("batch_windows", 16)))

    include_weak = bool(be_cfg["branch_e"].get("include_weak_rule_spans", True))
    dev_spans = [
        branch_e.merge_candidate_spans(
            branch_e.decode_bio_spans(dev.records[i], dev_bio_wins[i], dev_bio_probs[i], lex,
                                      prob_threshold=float(bio_train_cfg.get("prob_threshold", 0.5)),
                                      min_chars=min_chars, min_words=min_words),
            branch_e.rule_spans(dev.records[i], lex, include_weak=include_weak),
        )
        for i in range(n_dev)
    ]
    test_spans = [
        branch_e.merge_candidate_spans(
            branch_e.decode_bio_spans(test.records[i], test_bio_wins[i], test_bio_probs[i], lex,
                                      prob_threshold=float(bio_train_cfg.get("prob_threshold", 0.5)),
                                      min_chars=min_chars, min_words=min_words),
            branch_e.rule_spans(test.records[i], lex, include_weak=include_weak),
        )
        for i in range(len(test.records))
    ]
    del bio_model
    gc.collect()
    if device.type == "cuda":
        torch.cuda.empty_cache()

    # Load BGE-M3 and fit SupervisedIndicatorMatcher strictly on all 338 dev CVs.
    bi_spec = be_cfg["branch_e"]["bi_encoders"]["bge-m3"]
    bi = indicators.BiEncoder.from_spec("bge-m3", bi_spec, device=device)
    ind_lang = be_cfg["branch_e"].get("indicator_language", "bilingual")
    ind_embs = bi.encode([ind.render(ind_lang) for ind in inds], kind="passage")

    gold_dev = branch_e._gold_span_records(dev.records, lex)
    dev_texts = sorted({sp.text for sl in dev_spans for sp in sl} | {sp.text for items in gold_dev for sp, _, _ in items})
    dev_vecs = bi.encode(dev_texts, kind="query") if dev_texts else np.zeros((0, ind_embs.shape[1]), dtype=np.float32)
    text_to_vec = {t: dev_vecs[i] for i, t in enumerate(dev_texts)}

    sup = branch_e._fit_fold_supervised_matcher(
        np.arange(n_dev), gold_dev, dev_spans, text_to_vec, inds, ind_embs, C=1.0
    )

    # Tune thresholds ONLY on dev (or use frozen median threshold from dev run).
    base_match = {**indicators.DEFAULT_MATCH_PARAMS, **(be_cfg["branch_e"].get("matching") or {})}
    loose = {**base_match, "match_threshold": 0.0}
    dev_matches = [
        sup.match(dev_spans[i], np.vstack([text_to_vec[sp.text] for sp in dev_spans[i]]), params=loose)
        if dev_spans[i] else []
        for i in range(n_dev)
    ]
    tune_q = [float(x) for x in be_cfg["branch_e"].get("threshold_quantiles", [0.30, 0.45, 0.60, 0.72, 0.82, 0.90])]
    learnable = tuple(be_cfg["evaluation"]["learnable_groups"])
    frozen_params = branch_e._tune_thresholds(dev_matches, dev_spans, dev.labels, inds, base_match, learnable, tune_q)

    # Predict on 56 locked test CVs using the frozen dev-tuned parameters.
    test_texts = sorted({sp.text for sl in test_spans for sp in sl})
    test_vecs = bi.encode(test_texts, kind="query") if test_texts else np.zeros((0, ind_embs.shape[1]), dtype=np.float32)
    t_vec_map = {t: test_vecs[i] for i, t in enumerate(test_texts)}

    be_levels = np.zeros((len(test.records), len(GROUPS)), dtype=int)
    be_conf = np.zeros((len(test.records), len(GROUPS)), dtype=float)
    be_has_span = np.zeros((len(test.records), len(GROUPS)), dtype=bool)
    be_pred_spans: list[dict[str, list[dict]]] = []

    for i in range(len(test.records)):
        sp_i = test_spans[i]
        m_list = sup.match(sp_i, np.vstack([t_vec_map[sp.text] for sp in sp_i]), params=frozen_params) if sp_i else []
        inferred = indicators.infer_levels(m_list, inds, sp_i, params=frozen_params)
        be_pred_spans.append({g: inferred[g]["spans"] for g in GROUPS})
        for gi, g in enumerate(GROUPS):
            be_levels[i, gi] = inferred[g]["level"]
            be_conf[i, gi] = inferred[g]["confidence"]
            be_has_span[i, gi] = bool(inferred[g]["spans"])
    be_sec = (time.perf_counter() - be_inf0) / len(test.records)

    span_ev = branch_e.evaluate_spans(test.records, be_pred_spans, be_levels, raw_extracted_by_doc=test_spans)
    _write_pred(out_dir, "preds_branch_e.json", {
        "model": "hybrid-xlmr-bge-m3-sup",
        "ids": test.ids,
        "levels": [be_levels.tolist()],
        "confidence": [be_conf.tolist()],
        "has_span": [be_has_span.tolist()],
        "spans": be_pred_spans,
        "evidence_metrics": span_ev,
        "frozen_match_threshold": frozen_params["match_threshold"],
        "frozen_level_thresholds": frozen_params["level_thresholds"],
        "seconds_per_cv": round(be_sec, 4),
        "bio_training": bio_hist,
    })
    print(f"[gpu] Branch E done (Span P/R/F1={span_ev['precision']:.2f}/{span_ev['recall']:.2f}/{span_ev['f1']:.2f}, "
          f"{be_sec*1000:.1f} ms/CV) -> {out_dir}")


def _load_test_member(path: Path, expected_ids: list[str]) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["ids"] != expected_ids:
        raise ValueError(f"{path} document IDs do not match locked test set")
    return {
        "levels": np.array(data["levels"], dtype=int),
        "confidence": np.array(data["confidence"], dtype=float),
        "has_span": np.array(data["has_span"], dtype=bool),
        "seconds_per_cv": data.get("seconds_per_cv"),
        "raw": data,
    }


def _fit_dev_stackers(dev: DevSet, ens_cfg_path: Path) -> dict[str, tuple[list[str], list]]:
    """Fit final offline and full ordinal stackers strictly on the 338 dev OOF predictions (zero test data)."""
    cfg = yaml.safe_load(ens_cfg_path.read_text(encoding="utf-8"))
    runs = {k: compare.load_run(baselines._path(p)) for k, p in cfg["runs"].items() if p}
    lexicon_path = baselines._path(cfg["tier0"]["lexicon"])
    t0_sp = ensemble._has_spans_from_tier0(dev, lexicon_path)[None, :, :]

    dev_members: dict[str, dict[str, np.ndarray]] = {}
    for entry in cfg["base_models"]:
        name = entry["name"]
        run = runs[entry["run"]]
        levels, conf = compare.arrays(run, entry["model"], dev.ids)
        if entry.get("span_source") == "tier0":
            hs = np.broadcast_to(t0_sp, levels.shape).copy()
        elif entry.get("span_source") == "tier3":
            sp, _ = ensemble._has_spans_from_tier3(run["dir"], entry.get("tier3_mode", "zero_shot"), dev.ids)
            hs = sp if sp.shape == levels.shape else np.broadcast_to(sp[:1], levels.shape).copy()
        elif entry.get("span_source") == "predictions":
            sp = ensemble._has_spans_from_predictions(run["dir"], entry["model"], dev.ids)
            hs = sp if sp is not None else np.zeros_like(levels, dtype=bool)
        else:
            hs = np.zeros_like(levels, dtype=bool)
        dev_members[name] = {"levels": levels, "confidence": conf, "has_span": hs}

    stack_cfg = cfg["ensembles"]
    C = float(stack_cfg.get("C", 0.5))
    min_sup = int(stack_cfg.get("min_support", 3))
    cw = stack_cfg.get("class_weight", None)
    all_idx = np.arange(len(dev.records))

    fitted = {}
    for ens_name, spec in stack_cfg["definitions"].items():
        members = [m for m in spec["members"] if m in dev_members]
        X_dev = ensemble._build_cell_features(members, dev_members, all_idx, 0)
        parts = ensemble.fit_ordinal_stacker(X_dev, dev.labels, C=C, min_support=min_sup, class_weight=cw)
        fitted[ens_name] = (members, parts)
    return fitted


def stage_finalize(
    dev: DevSet,
    test: DevSet,
    ens_cfg_path: Path,
    ens_dev_run: Path,
    bundle_dir: Path,
    out_dir: Path,
) -> dict[str, Any]:
    """Assemble all tiers on 56 locked test CVs using frozen dev stackers, temperatures T, and taus."""
    bundle = verify_bundle(bundle_dir)
    ens_cfg = yaml.safe_load(ens_cfg_path.read_text(encoding="utf-8"))
    ens_dev = json.loads((ens_dev_run / "results.json").read_text(encoding="utf-8"))
    learnable = tuple(ens_cfg["evaluation"]["learnable_groups"])

    loaded: dict[str, dict[str, Any]] = {}
    for key, fname in [
        ("tier0", "preds_tier0.json"),
        ("logreg-cumulative", "preds_tier1.json"),
        ("xlmr-coral", "preds_tier2.json"),
        ("branch-e", "preds_branch_e.json"),
        ("tier3-zero_shot", "preds_tier3.json"),
    ]:
        p = out_dir / fname
        if p.is_file():
            loaded[key] = _load_test_member(p, test.ids)

    missing_req = [k for k in ("tier0", "logreg-cumulative", "xlmr-coral", "branch-e", "tier3-zero_shot") if k not in loaded]
    if missing_req:
        raise FileNotFoundError(f"Missing test stage outputs for: {missing_req}. Run mac-fast, tier3, and gpu first.")

    # Apply frozen dev-fitted stackers to test predictions.
    dev_stackers = _fit_dev_stackers(dev, ens_cfg_path)
    n_test = len(test.records)
    test_idx = np.arange(n_test)
    for ens_name, (members, parts) in dev_stackers.items():
        n_rep = max(len(loaded[m]["levels"]) for m in members)
        lvls = np.zeros((n_rep, n_test, len(GROUPS)), dtype=int)
        confs = np.zeros((n_rep, n_test, len(GROUPS)), dtype=float)
        hspans = np.zeros((n_rep, n_test, len(GROUPS)), dtype=bool)
        for r in range(n_rep):
            X_te = ensemble._build_cell_features(members, loaded, test_idx, r)
            l_r, c_r, _ = ensemble.predict_ordinal_stacker(parts, X_te, n_test)
            lvls[r], confs[r] = l_r, c_r
            u_sp = np.zeros((n_test, len(GROUPS)), dtype=bool)
            for m in members:
                u_sp |= ensemble._repeat_slice(loaded[m]["has_span"], r)
            hspans[r] = u_sp
        m_times = [loaded[m]["seconds_per_cv"] for m in members if loaded[m].get("seconds_per_cv") is not None]
        loaded[ens_name] = {
            "levels": lvls, "confidence": confs, "has_span": hspans,
            "seconds_per_cv": round(float(sum(m_times)), 4) if m_times else None,
        }

    # Build tier3-evidence-gated (Tier 3 predictions + Tier 3 ∪ Branch E ∪ Tier 0 aligned spans).
    t3 = loaded["tier3-zero_shot"]
    union_sp = (t3["has_span"]
                | np.broadcast_to(loaded["branch-e"]["has_span"][:1], t3["has_span"].shape)
                | np.broadcast_to(loaded["tier0"]["has_span"][:1], t3["has_span"].shape))
    loaded["tier3-evidence-gated"] = {
        "levels": t3["levels"].copy(),
        "confidence": t3["confidence"].copy(),
        "has_span": union_sp,
        "seconds_per_cv": t3["seconds_per_cv"],
    }

    # Apply FROZEN dev temperatures T and FROZEN dev taus (zero tuning on test!).
    cal_report: dict[str, Any] = {}
    ab_report: dict[str, Any] = {}
    timings: dict[str, float | None] = {}
    eval_models: dict[str, dict[str, Any]] = {}
    svg_dir = out_dir / "reliability-test"
    svg_dir.mkdir(parents=True, exist_ok=True)

    for name, data in loaded.items():
        dev_cal = (ens_dev.get("calibration") or {}).get(name) or {}
        dev_ab = (ens_dev.get("abstention") or {}).get(name) or {}
        frozen_t = float(dev_cal.get("final_temperature", 1.0))
        frozen_tau = float(dev_ab.get("final_tau", bundle.abstention_tau))
        req_span = bool(dev_ab.get("require_span", name not in ("logreg-cumulative", "xlmr-coral")))

        cal_conf = calibration.apply_temperature(data["confidence"], frozen_t)
        tiled_true = np.broadcast_to(test.labels[None, :, :], data["levels"].shape)
        correct = data["levels"] == tiled_true
        before = calibration.calibration_summary(data["confidence"], correct)
        after = calibration.calibration_summary(cal_conf, correct)
        cal_report[name] = {"frozen_temperature": frozen_t, "before": before, "after": after}
        (svg_dir / f"{name}.svg").write_text(
            calibration.reliability_svg(f"Locked test reliability — {name}", before, after, frozen_t),
            encoding="utf-8",
        )

        ab = ensemble.apply_abstention(data["levels"], cal_conf, data["has_span"], frozen_tau, require_span=req_span)
        sel = ensemble.selective_metrics(tiled_true, data["levels"], ab["abstained"])
        ab_report[name] = {
            "frozen_tau": frozen_tau,
            "require_span": req_span,
            "oof_selective": sel,  # key name kept compatible with ensemble.table_3_8
            "low_conf_rate": round(float(ab["cond_low_conf"].mean()), 4),
            "no_span_rate": round(float(ab["cond_no_span"].mean()), 4),
        }
        timings[name] = data.get("seconds_per_cv")
        eval_models[name] = {"levels": data["levels"], "confidence": cal_conf, "params": None}

    # Evaluate on ALL 56 test CVs.
    eval_all = baselines.evaluate(test, eval_models, ens_cfg)

    # Evaluate on the 53 clean test CVs (excluding the 3 Appendix G.3.3 prompt-example test CVs).
    clean_mask = np.array([not any(doc_id.startswith(pref) for pref in PROMPT_EXAMPLE_TEST_PREFIXES) for doc_id in test.ids])
    excluded_ids = [doc_id for doc_id, keep in zip(test.ids, clean_mask) if not keep]
    clean_idx = np.where(clean_mask)[0]
    test_53 = test.subset(clean_idx)
    models_53 = {
        name: {"levels": m["levels"][:, clean_mask, :], "confidence": m["confidence"][:, clean_mask, :], "params": None}
        for name, m in eval_models.items()
    }
    eval_53 = baselines.evaluate(test_53, models_53, ens_cfg)

    # Error analysis on the 56 locked test CVs.
    lex = tier0.Lexicon.load(bundle.artifact_path("lexicon"))
    t0_analysed = [tier0.analyse(rec, lex) for rec in test.records]
    err_models = {
        name: error_analysis.analyze_model(test, eval_models[name]["levels"], eval_models[name]["confidence"], t0_analysed)
        for name in eval_models
    }
    err_report = {"dataset": f"{test.version} (locked test)", "documents": n_test, "run_dir": out_dir.name, "models": err_models}
    (out_dir / "error-analysis-test.json").write_text(json.dumps(err_report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "error-analysis-test.md").write_text(error_analysis.render_markdown(err_report), encoding="utf-8")

    result = {
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": f"{test.version} (locked test)",
        "manifest_sha256": test.manifest_sha256,
        "folds_sha256": "locked-test-56",
        "bundle_version": bundle.version,
        "documents": n_test,
        "excluded_prompt_example_ids": excluded_ids,
        "clean_documents": int(clean_mask.sum()),
        "timings": timings,
        "calibration": cal_report,
        "abstention": ab_report,
        "branch_e_evidence_test": loaded["branch-e"]["raw"].get("evidence_metrics"),
        "tier3_operations_test": loaded["tier3-zero_shot"]["raw"].get("operations"),
        **eval_all,
        "clean_53": eval_53,
    }

    (out_dir / "results-test.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float), encoding="utf-8")

    # Render Table 3.8 (all 56 test CVs) + addendum for 53 clean test CVs.
    rows_spec = ens_cfg["table_3_8"]
    tbl_md = ensemble.table_3_8(result, rows_spec).replace(
        f"- {result['dataset']}: {result['documents']} CV phát triển (OOF 5-fold × 5-seed, fold hash `locked-test-`); tập test khóa chưa được mở.",
        f"- {result['dataset']}: {result['documents']} CV test khóa kín mở một lần duy nhất (bundle `{bundle.version}`, toàn bộ tham số/nhiệt độ T/ngưỡng τ đóng băng từ tập phát triển 338 CV).",
    )
    tbl_md += "\n### Kiểm tra độ nhạy khi loại 3 CV nguồn ví dụ trong prompt (Phụ lục G.3.3, n = 53)\n\n"
    tbl_md += "| Mô hình | Macro-F1 (7g / 5g) trên 56 CV | Macro-F1 (7g / 5g) trên 53 CV | QWK (56 → 53) | MAE (56 → 53) |\n|---|---|---|---|---|\n"
    for name in ("tier0", "logreg-cumulative", "xlmr-coral", "branch-e", "tier3-zero_shot", "ensemble-offline", "ensemble-full", "tier3-evidence-gated"):
        m56 = eval_all["models"][name]["metrics"]
        m53 = eval_53["models"][name]["metrics"]
        tbl_md += (
            f"| {name} | {m56['macro_f1']['mean']:.2f} ({m56['macro_f1_learnable']['mean']:.2f}) | "
            f"{m53['macro_f1']['mean']:.2f} ({m53['macro_f1_learnable']['mean']:.2f}) | "
            f"{m56['qwk']['mean']:.2f} → {m53['qwk']['mean']:.2f} | "
            f"{m56['mae']['mean']:.2f} → {m53['mae']['mean']:.2f} |\n"
        )

    (out_dir / "table-3-8-test.md").write_text(tbl_md, encoding="utf-8")
    (out_dir / "table-3-8-test.tex").write_text(ensemble.table_3_8_latex(result, rows_spec), encoding="utf-8")

    det = [
        "# Locked Test Set Evaluation Details (cvds-v2, n = 56)",
        "",
        f"Bundle: `{bundle.version}` · Excluded prompt-example IDs (Appendix G.3.3): `{excluded_ids}`",
        "",
        "## Calibration (frozen dev temperature T, 10 bins)",
        "",
        "| Model | Frozen T | ECE before | ECE after | Brier before | Brier after |",
        "|---|---|---|---|---|---|",
    ]
    for name, c in cal_report.items():
        det.append(f"| {name} | {c['frozen_temperature']:.2f} | {c['before']['ece']:.4f} | {c['after']['ece']:.4f} | "
                   f"{c['before']['brier']:.4f} | {c['after']['brier']:.4f} |")
    det += [
        "",
        "## Two-condition abstention (frozen dev τ)",
        "",
        "| Model | Frozen τ | Require span | Coverage | Selective Acc | Selective MAE | Selective FER |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, a in ab_report.items():
        s = a["oof_selective"]
        det.append(f"| {name} | {a['frozen_tau']:.2f} | {'yes' if a['require_span'] else 'no'} | "
                   f"{s['coverage']*100:.1f}% | {s['selective_accuracy']*100:.2f}% | {s['selective_mae']:.4f} | {s['selective_fer']*100:.2f}% |")
    det.append("")
    det.append(baselines.details(eval_all, "Locked test (n = 56) full metrics"))
    det.append("")
    det.append(baselines.details(eval_53, "Locked test excluding 3 prompt-example CVs (n = 53)"))
    (out_dir / "details-test.md").write_text("\n".join(det), encoding="utf-8")

    print(tbl_md)
    print(f"Final locked-test evaluation written to {out_dir}")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--stage", required=True, choices=["mac-fast", "tier3", "gpu", "finalize"])
    parser.add_argument("--out", type=Path, default=Path("data/cv-private/runs/test-eval-cvds-v2"))
    parser.add_argument("--manifest", type=Path, default=Path("data/cv-dataset/cvds-v2/manifest.json"))
    parser.add_argument("--lock", type=Path, default=Path("data/cv-dataset/cvds-v2/test.lock.json"))
    parser.add_argument("--splits-dir", type=Path, default=Path("data/cv-private/cvds-v2"))
    parser.add_argument("--bundle", type=Path, default=Path("data/cv-private/bundles/cv-bundle-v1"))
    parser.add_argument("--tier2-config", type=Path, default=Path("src/cv_analyzer/research/configs/tier2-cvds-v2.yaml"))
    parser.add_argument("--tier3-config", type=Path, default=Path("src/cv_analyzer/research/configs/tier3-cvds-v2.yaml"))
    parser.add_argument("--branch-e-config", type=Path, default=Path("src/cv_analyzer/research/configs/branch-e-cvds-v2.yaml"))
    parser.add_argument("--branch-e-dev-run", type=Path, default=Path("data/cv-private/runs/20261222T144333Z-1696282d"))
    parser.add_argument("--ensemble-config", type=Path, default=Path("src/cv_analyzer/research/configs/ensemble-cvds-v2.yaml"))
    parser.add_argument("--ensemble-dev-run", type=Path, default=Path("data/cv-private/runs/20261223T013049Z-ab4c03c4"))
    parser.add_argument("--device", default=None)
    args = parser.parse_args()

    out_dir = baselines._path(str(args.out))
    manifest_p = baselines._path(str(args.manifest))
    lock_p = baselines._path(str(args.lock))
    splits_p = baselines._path(str(args.splits_dir))
    test = load_locked_test(manifest_p, lock_p, splits_p)

    if args.stage == "mac-fast":
        stage_mac_fast(test, baselines._path(str(args.bundle)), out_dir)
    elif args.stage == "tier3":
        stage_tier3(test, baselines._path(str(args.tier3_config)), out_dir)
    elif args.stage == "gpu":
        dev = load_dev(manifest_p, splits_p)
        stage_gpu(
            dev, test,
            baselines._path(str(args.tier2_config)),
            baselines._path(str(args.branch_e_config)),
            baselines._path(str(args.branch_e_dev_run)),
            out_dir,
            device=tier2.pick_device(args.device),
        )
    elif args.stage == "finalize":
        dev = load_dev(manifest_p, splits_p)
        stage_finalize(
            dev, test,
            baselines._path(str(args.ensemble_config)),
            baselines._path(str(args.ensemble_dev_run)),
            baselines._path(str(args.bundle)),
            out_dir,
        )


if __name__ == "__main__":
    main()
