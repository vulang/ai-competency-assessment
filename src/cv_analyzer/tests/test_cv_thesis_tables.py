from pathlib import Path

import numpy as np
import pytest

from cv_analyzer.research import thesis_tables
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval import metrics
from cv_analyzer.research.eval.data import DevSet

LEARNABLE = ("FOUNDATION", "DATA")


@pytest.fixture
def dev_and_run():
    rng = np.random.default_rng(1)
    labels = rng.integers(0, 4, (12, len(GROUPS)))
    levels = np.stack([np.where(rng.random(labels.shape) < 0.3, 0, labels) for _ in range(2)])
    ids = [f"cv-{i}" for i in range(12)]
    dev = DevSet("toy", "hash", [{"id": i} for i in ids], labels, np.arange(12), np.array(["train"] * 12))
    predictions = {"m": {repeat: {cv: (levels[repeat][i].tolist(), [0.5] * len(GROUPS)) for i, cv in enumerate(ids)}
                         for repeat in range(2)}}
    stats = metrics.repeated(labels, list(levels), LEARNABLE)
    return dev, {"dir": Path("run"), "config": {"evaluation": {"learnable_groups": list(LEARNABLE)}},
                 "result": {"manifest_sha256": "hash", "models": {"m": {"metrics": stats}}}, "predictions": predictions}


def test_recorded_metrics_that_match_the_predictions_pass(dev_and_run):
    assert thesis_tables.verify_metrics(*dev_and_run) == 1


def test_a_changed_metric_stops_the_build(dev_and_run):
    dev, run = dev_and_run
    run["result"]["models"]["m"]["metrics"]["qwk"]["mean"] += 0.001
    with pytest.raises(thesis_tables.TableMismatch, match="qwk"):
        thesis_tables.verify_metrics(dev, run)


def test_another_manifest_stops_the_build(dev_and_run):
    dev, run = dev_and_run
    run["result"]["manifest_sha256"] = "other"
    with pytest.raises(thesis_tables.TableMismatch, match="manifest"):
        thesis_tables.verify_metrics(dev, run)


def test_a_changed_table_stops_the_build(tmp_path):
    stored = tmp_path / "table.md"
    stored.write_text("| 0.50 |\n", encoding="utf-8")
    assert thesis_tables.same("| 0.50 |\n", stored) == "| 0.50 |\n"
    with pytest.raises(thesis_tables.TableMismatch):
        thesis_tables.same("| 0.51 |\n", stored)
