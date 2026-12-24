#!/usr/bin/env python3
"""Package a tiny model bundle from made-up sentences for the compose acceptance test; it is not a real model.

Runs inside the cv-analyzer container: python smoke-bundle.py LEXICON FRAMEWORK OUT
"""
import sys
from pathlib import Path

import numpy as np
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval.data import DevSet
from cv_analyzer.research.package_bundle import package_bundle

lexicon, framework, out = map(Path, sys.argv[1:])
records = [{"id": f"cv-{i}", "text": "Huấn luyện mô hình XGBoost, fine-tuned a PhoBERT classifier" if i % 2 else "Quản lý lịch họp"}
           for i in range(12)]
labels = np.zeros((12, len(GROUPS)), dtype=int)
labels[1::2, GROUPS.index("FOUNDATION")] = 1
scores = {"final_temperature": 1.0, "before": {"ece": 0.0}, "after": {"ece": 0.0}}
package_bundle(
    bundle_version=out.name, out_dir=out, lexicon_path=lexicon, framework_path=framework,
    dev=DevSet("smoke", "0" * 64, records, labels, np.array([r["id"] for r in records]), np.array(["train"] * 12)),
    tier1_params={"min_df": 1, "max_df": 1.0, "C": 10.0, "min_support": 2},
    ensemble_result={"calibration": {"tier0": scores, "logreg-cumulative": scores},
                     "abstention": {"tier0": {"final_tau": 0.5}, "logreg-cumulative": {"final_tau": 0.5}}},
    tier3_config={"model": "not-configured", "base_url": "http://127.0.0.1:9/v1"})
