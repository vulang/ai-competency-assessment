import json
from pathlib import Path

import numpy as np
import pytest

from cv_analyzer.bundle import BundleError, verify_bundle
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval.data import DevSet
from cv_analyzer.research.package_bundle import package_bundle


def _tiny_dev(n=12):
    records, labels = [], np.zeros((n, len(GROUPS)), dtype=int)
    for i in range(n):
        text = "Built machine learning data pipeline with SQL" if i % 2 == 0 else "Managed office schedule"
        if i % 2 == 0:
            labels[i, GROUPS.index("DATA")] = 1
        records.append({"id": f"cv-{i}", "text": text})
    return DevSet("cvds-v2", "abc123", records, labels, np.array([f"g{i}" for i in range(n)]), np.array(["train"] * n))


def test_package_and_verify_bundle_round_trip_and_tamper_detection(tmp_path):
    dev = _tiny_dev()
    ens_result = {
        "calibration": {
            "tier3-zero_shot": {"final_temperature": 1.35, "before": {"ece": 0.08}, "after": {"ece": 0.02}},
            "logreg-cumulative": {"final_temperature": 1.80, "before": {"ece": 0.14}, "after": {"ece": 0.04}},
            "tier0": {"final_temperature": 1.25, "before": {"ece": 0.10}, "after": {"ece": 0.03}},
        },
        "abstention": {
            "tier3-evidence-gated": {"final_tau": 0.75, "require_span": True, "oof_selective": {"coverage": 0.88}},
        },
    }
    out = tmp_path / "cv-bundle-v1"
    package_bundle(
        bundle_version="cv-bundle-v1",
        dev=dev,
        out_dir=out,
        lexicon_path=Path("data/dictionary/cv-lexicon-v1.yaml"),
        framework_path=Path("data/frameworks/cv-v1.yaml"),
        tier1_params={"min_df": 1, "max_df": 1.0, "C": 1.0, "min_support": 2},
        ensemble_result=ens_result,
        tier3_config={"model": "deepseek/deepseek-v4.1-flash-1017", "base_url": "https://openrouter.ai/api/v1",
                      "api_key": "should-be-stripped"},
        primary_model="tier3-evidence-gated",
    )

    bundle = verify_bundle(out)
    assert bundle.version == "cv-bundle-v1"
    assert bundle.framework_version == "cv-v1"
    assert bundle.dictionary_version == "cv-lexicon-v1"
    assert bundle.temperature("tier3") == pytest.approx(1.35)
    assert bundle.abstention_tau == pytest.approx(0.75)
    assert bundle.require_valid_span is True
    assert bundle.artifact_path("tier1_model").is_file()

    # Tampering with an artifact must fail SHA-256 verification.
    lex_path = bundle.artifact_path("lexicon")
    lex_path.write_text(lex_path.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
    with pytest.raises(BundleError, match="hash mismatch"):
        verify_bundle(out)


def test_verify_bundle_refuses_embedded_credentials(tmp_path):
    manifest = {
        "schema_version": "1.0",
        "bundle_version": "bad",
        "created_at": "2026-12-22T00:00:00Z",
        "framework_version": "cv-v1",
        "preprocessing_version": "pp-v1",
        "dictionary_version": "cv-lexicon-v1",
        "dataset_version": "cvds-v2",
        "manifest_sha256": "abc",
        "primary_tier": "tier3",
        "fallback_chain": ["tier3", "tier1", "tier0"],
        "tier3": {"api_key": "sk-or-secret"},
        "calibration": {},
        "abstention": {"tau": 0.7, "require_valid_span": True},
        "artifacts": {"lexicon": {"path": "a", "sha256": "b"}, "framework": {"path": "c", "sha256": "d"}},
    }
    (tmp_path / "bundle.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(BundleError, match="credential"):
        verify_bundle(tmp_path)
