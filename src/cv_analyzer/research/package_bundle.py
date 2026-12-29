"""Package a versioned inference model bundle (Phase 7 completion criterion -> Phase 8 serving).

Fits the final fallback Tier 1 model (TF-IDF + Logistic Regression cumulative) on all 338 development
CVs using the modal nested-CV hyperparameters from Phase 5, copies the pinned lexicon (cv-lexicon-v1)
and framework (cv-v1), records calibrator temperatures (T) and two-condition abstention threshold (tau)
from the Phase 7 ensemble run, optionally includes Branch E indicator embeddings (.npz), and writes a
SHA-256-verified bundle.json. With --base-bundle it fits nothing: the new version is that bundle plus the
Branch E models written by `export_branch_e`, or, with --ensemble-run, a bundle without an LLM in which the
Branch E models of the base bundle decide the levels and Tier 0 answers if they fail.

No API keys and no CV text are written into the bundle.

Usage:
  python -m cv_analyzer.research.package_bundle \\
    --version cv-bundle-v1 \\
    --ensemble-run data/cv-private/runs/<ensemble_run> \\
    --out data/cv-private/bundles/cv-bundle-v1
  python -m cv_analyzer.research.package_bundle \\
    --version cv-bundle-v1.2 --base-bundle data/cv-private/bundles/cv-bundle-v1.1 \\
    --branch-e-export data/cv-private/branch-e/v1 --out data/cv-private/bundles/cv-bundle-v1.2
  python -m cv_analyzer.research.package_bundle \\
    --version cv-bundle-v1.3 --base-bundle data/cv-private/bundles/cv-bundle-v1.2 \\
    --ensemble-run data/cv-private/runs/<ensemble_run> --branch-e-tau 0.5 --out data/cv-private/bundles/cv-bundle-v1.3
"""
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import yaml

from ..bundle import BRANCH_E_FOLDER, BRANCH_E_PREFIX, BUNDLE_SCHEMA_VERSION, BundleError, sha256_file, verify_bundle
from ..preprocessing.pipeline import PREPROCESSING_VERSION
from . import baselines, tier0, tier1
from .dataset import GROUPS
from .eval.data import DevSet, load_dev


def fit_tier1_artifact(dev: DevSet, params: dict[str, Any], *, seed: int = 11) -> dict[str, Any]:
    """Fit the fallback TF-IDF + Logistic Regression (cumulative) model on the full development set."""
    vec = tier1.vectorizer(int(params["min_df"]), float(params["max_df"]))
    X = vec.fit_transform([r["text"] for r in dev.records])
    group_models = {}
    for g_i, g in enumerate(GROUPS):
        gm = tier1.GroupModel(
            model="logreg",
            encoding="cumulative",
            params={"C": float(params["C"])},
            min_support=int(params.get("min_support", 3)),
            seed=seed,
        ).fit(X, dev.labels[:, g_i])
        group_models[g] = gm
    return {
        "model": "logreg",
        "encoding": "cumulative",
        "params": params,
        "groups": list(GROUPS),
        "vectorizer": vec,
        "classifiers": group_models,
    }


def package_bundle(
    *,
    bundle_version: str,
    dev: DevSet,
    out_dir: Path,
    lexicon_path: Path,
    framework_path: Path,
    tier1_params: dict[str, Any],
    ensemble_result: dict[str, Any],
    tier3_config: dict[str, Any] | None = None,
    branch_e_run_dir: Path | None = None,
    primary_model: str = "tier3-evidence-gated",
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, dict[str, str]] = {}

    def _add(key: str, dest_rel: str, src: Path | None = None) -> Path:
        dest = out_dir / dest_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src is not None:
            shutil.copy2(src, dest)
        artifacts[key] = {"path": dest_rel, "sha256": sha256_file(dest)}
        return dest

    lex = tier0.Lexicon.load(lexicon_path)
    fw = json.loads(framework_path.read_text(encoding="utf-8"))
    _add("lexicon", "artifacts/lexicon.yaml", lexicon_path)
    _add("framework", "artifacts/framework.yaml", framework_path)

    # Fit & serialize fallback Tier 1 artifact.
    t1_art = fit_tier1_artifact(dev, tier1_params)
    t1_dest = out_dir / "artifacts/tier1-logreg-cumulative.joblib"
    t1_dest.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(t1_art, t1_dest, compress=3)
    artifacts["tier1_model"] = {"path": "artifacts/tier1-logreg-cumulative.joblib", "sha256": sha256_file(t1_dest)}

    # Optional Branch E indicator embeddings + config metadata.
    branch_e_meta: dict[str, Any] | None = None
    if branch_e_run_dir is not None and (branch_e_run_dir / "indicator-embeddings.npz").is_file():
        _add("indicator_embeddings", "artifacts/indicator-embeddings.npz", branch_e_run_dir / "indicator-embeddings.npz")
        be_res = json.loads((branch_e_run_dir / "results.json").read_text(encoding="utf-8"))
        be_cfg = yaml.safe_load((branch_e_run_dir / "config.yaml").read_text(encoding="utf-8"))
        pv = be_res["primary_variant"]
        pv_info = be_res["variants"][pv]
        branch_e_meta = {
            "primary_variant": pv,
            "bi_encoder": be_cfg["branch_e"]["bi_encoders"][pv_info["bi_encoder"]],
            "reranker": be_cfg["branch_e"]["rerankers"].get(pv_info["reranker"]) if pv_info.get("reranker") else None,
            "match_threshold": pv_info.get("median_match_threshold"),
            "matching": be_cfg["branch_e"]["matching"],
        }

    # Calibration temperatures per tier from ensemble_result.
    cal_map = {}
    for key, src_name in [
        ("tier3", "tier3-zero_shot"),
        ("tier3_evidence_gated", "tier3-evidence-gated"),
        ("tier1", "logreg-cumulative"),
        ("tier0", "tier0"),
        ("branch_e", "branch-e"),
        ("ensemble_offline", "ensemble-offline"),
        ("ensemble_full", "ensemble-full"),
    ]:
        if src_name in (ensemble_result.get("calibration") or {}):
            c = ensemble_result["calibration"][src_name]
            cal_map[key] = {
                "method": "temperature_scaling",
                "temperature": float(c["final_temperature"]),
                "oof_ece_before": float(c["before"]["ece"]),
                "oof_ece_after": float(c["after"]["ece"]),
            }

    ab_entry = (ensemble_result.get("abstention") or {}).get(primary_model) or next(
        iter((ensemble_result.get("abstention") or {}).values()),
        {"final_tau": 0.70, "require_span": True, "oof_selective": {}},
    )

    abstention = ensemble_result.get("abstention") or {}
    tau_by_tier = {tier: float(abstention[name]["final_tau"]) for tier, name in
                   [("tier3", primary_model), ("tier1", "logreg-cumulative"), ("tier0", "tier0")] if name in abstention}

    # Sanitize Tier 3 runtime settings (strip any api_key_env or credentials if present).
    tier3_safe = None
    if tier3_config:
        prof = dict(tier3_config.get("profile") or tier3_config)
        prof.pop("api_key", None)
        tier3_safe = {
            "prompt_version": tier3_config.get("prompt_version", "tier3-v1"),
            "mode": "zero_shot",
            "model": prof.get("model"),
            "base_url": prof.get("base_url"),
            "temperature": prof.get("temperature", 0.2),
            "max_tokens": prof.get("max_tokens", 16000),
            "extra_body": prof.get("extra_body"),
            "timeout_seconds": prof.get("timeout_seconds", 180),
        }

    manifest = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "bundle_version": bundle_version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "framework_version": fw["version"],
        "preprocessing_version": PREPROCESSING_VERSION,
        "dictionary_version": lex.version,
        "dataset_version": dev.version,
        "manifest_sha256": dev.manifest_sha256,
        "primary_tier": "tier3",
        "primary_model": primary_model,
        "fallback_chain": ["tier3", "tier1", "tier0"],
        "tier3": tier3_safe,
        "tier1": {"model": "logreg", "encoding": "cumulative", "params": tier1_params},
        "branch_e": branch_e_meta,
        "calibration": cal_map,
        "abstention": {
            "tau": float(ab_entry["final_tau"]),
            "tau_by_tier": tau_by_tier,
            "require_valid_span": bool(ab_entry.get("require_span", True)),
            "abstain_action": "NEEDS_REVIEW",
            "oof_selective": ab_entry.get("oof_selective"),
        },
        "artifacts": artifacts,
    }
    (out_dir / "bundle.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    # Self-verify immediately after packaging.
    verify_bundle(out_dir)
    return out_dir


def add_branch_e(base: Path, export: Path, bundle_version: str, out_dir: Path) -> Path:
    """A new version of a bundle: its artifacts and settings unchanged, plus exported Branch E models."""
    manifest = json.loads(json.dumps(verify_bundle(base).manifest))
    shutil.copytree(export, out_dir / BRANCH_E_FOLDER)
    for entry in manifest["artifacts"].values():
        (out_dir / entry["path"]).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(base / entry["path"], out_dir / entry["path"])
    for source in sorted(p for p in export.rglob("*") if p.is_file()):
        name = source.relative_to(export).as_posix()
        manifest["artifacts"][f"{BRANCH_E_PREFIX}{name}"] = {"path": f"{BRANCH_E_FOLDER}/{name}", "sha256": sha256_file(source)}
    manifest.update(bundle_version=bundle_version, created_at=datetime.now(timezone.utc).isoformat(),
                    base_bundle=manifest["bundle_version"],
                    branch_e=json.loads((export / "branch-e.json").read_text(encoding="utf-8")))
    (out_dir / "bundle.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    verify_bundle(out_dir)
    return out_dir


def branch_e_decides(base: Path, ensemble_result: dict[str, Any], tau: float, bundle_version: str, out_dir: Path) -> Path:
    """A new version of a bundle with Branch E models: Branch E decides the levels, Tier 0 is the fallback, and no LLM
    or Tier 1 model is included. `tau` is the review threshold of Branch E, one of those on the curve of the ensemble
    run; the threshold that run selected is recorded beside it."""
    source = verify_bundle(base)
    if source.branch_e_folder is None:
        raise BundleError(f"{source.version} holds no Branch E models")
    manifest = json.loads(json.dumps(source.manifest))
    for key in ("tier3", "tier1"):
        manifest.pop(key, None)
    manifest["artifacts"].pop("tier1_model", None)
    for entry in manifest["artifacts"].values():
        (out_dir / entry["path"]).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(base / entry["path"], out_dir / entry["path"])
    selected = ensemble_result["abstention"]["branch-e"]
    measured = next((point for point in selected["curve"] if point["tau"] == tau), None)
    if measured is None:
        raise BundleError(f"the ensemble run did not measure the threshold {tau}")
    taus = {"branch_e": tau, "tier0": float(ensemble_result["abstention"]["tier0"]["final_tau"])}
    manifest.update(
        bundle_version=bundle_version, created_at=datetime.now(timezone.utc).isoformat(), base_bundle=source.version,
        primary_tier="branch_e", primary_model="branch-e", fallback_chain=["branch_e", "tier0"],
        calibration={tier: manifest["calibration"][tier] for tier in taus},
        abstention={**manifest["abstention"], "tau": tau, "tau_by_tier": taus, "ensemble_run_tau": selected["final_tau"],
                    "oof_selective": {k: v for k, v in measured.items() if k != "tau"}})
    (out_dir / "bundle.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    verify_bundle(out_dir)
    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", required=True, help="bundle version id, e.g. cv-bundle-v1")
    parser.add_argument("--ensemble-run", type=Path, help="finished Phase 7 ensemble run directory")
    parser.add_argument("--base-bundle", type=Path, help="existing bundle to derive the new version from")
    parser.add_argument("--branch-e-run", type=Path, default=None, help="optional finished Phase 7 Branch E run directory")
    parser.add_argument("--branch-e-export", type=Path, help="folder written by export_branch_e, with --base-bundle")
    parser.add_argument("--branch-e-tau", type=float, help="review threshold of Branch E, with --base-bundle and --ensemble-run")
    parser.add_argument("--tier3-config", type=Path, default=Path("src/cv_analyzer/research/configs/tier3-cvds-v2.yaml"))
    parser.add_argument("--tier1-run", type=Path, default=Path("data/cv-private/runs/20261213T121810Z-62ba118a"))
    parser.add_argument("--manifest", type=Path, default=Path("data/cv-dataset/cvds-v2/manifest.json"))
    parser.add_argument("--splits-dir", type=Path, default=Path("data/cv-private/cvds-v2"))
    parser.add_argument("--lexicon", type=Path, default=Path("data/dictionary/cv-lexicon-v1.yaml"))
    parser.add_argument("--framework", type=Path, default=Path("data/frameworks/cv-v1.yaml"))
    parser.add_argument("--primary-model", default="tier3-evidence-gated")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if bool(args.branch_e_export) == bool(args.ensemble_run) or (args.branch_e_export and not args.base_bundle):
        parser.error("give --ensemble-run, or --base-bundle with either --branch-e-export or --ensemble-run")
    if (args.branch_e_tau is not None) != bool(args.base_bundle and args.ensemble_run):
        parser.error("--branch-e-tau is needed with --base-bundle and --ensemble-run, and only there")
    if args.base_bundle:
        if args.branch_e_export:
            dest = add_branch_e(args.base_bundle, args.branch_e_export, args.version, args.out)
        else:
            result = json.loads((args.ensemble_run / "results.json").read_text(encoding="utf-8"))
            dest = branch_e_decides(args.base_bundle, result, args.branch_e_tau, args.version, args.out)
        print(f"Packaged and verified bundle {args.version} at {dest}")
        return

    dev = load_dev(baselines._path(str(args.manifest)), baselines._path(str(args.splits_dir)))
    ens_res = json.loads((args.ensemble_run / "results.json").read_text(encoding="utf-8"))

    # Recover modal Tier 1 hyperparameters from the Phase 5 run, or use defaults.
    t1_params: dict[str, Any] = {"min_df": 2, "max_df": 0.9, "C": 1.0, "min_support": 3}
    t1_res_path = baselines._path(str(args.tier1_run)) / "results.json"
    if t1_res_path.is_file():
        t1_res = json.loads(t1_res_path.read_text(encoding="utf-8"))
        raw_params = (t1_res.get("models") or {}).get("logreg-cumulative", {}).get("params")
        if raw_params:
            t1_params = {**t1_params, **tier1.modal_params(raw_params)}

    t3_cfg = None
    t3_path = baselines._path(str(args.tier3_config))
    if t3_path.is_file():
        t3_raw = yaml.safe_load(t3_path.read_text(encoding="utf-8"))
        t3_cfg = t3_raw.get("tier3")

    dest = package_bundle(
        bundle_version=args.version,
        dev=dev,
        out_dir=args.out,
        lexicon_path=baselines._path(str(args.lexicon)),
        framework_path=baselines._path(str(args.framework)),
        tier1_params=t1_params,
        ensemble_result=ens_res,
        tier3_config=t3_cfg,
        branch_e_run_dir=args.branch_e_run,
        primary_model=args.primary_model,
    )
    print(f"Packaged and verified bundle {args.version} at {dest}")


if __name__ == "__main__":
    main()
