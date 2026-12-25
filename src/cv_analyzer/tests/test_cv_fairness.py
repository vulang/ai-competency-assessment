import numpy as np
import pytest

from cv_analyzer.research import fairness
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval.data import DevSet

BANDS = [{"name": "junior", "below": 2}, {"name": "senior", "min": 2}]
CONFIG = {"evaluation": {"bootstrap": 100, "bootstrap_seed": 1, "learnable_groups": ["FOUNDATION"]},
          "minimum": {"documents": 30, "cells_above_0": 20}, "unavailable": ["gender"],
          "attributes": [{"field": "years", "label": "Experience", "reference": "senior", "groups": BANDS}]}


def _dev(juniors: int, seniors: int) -> DevSet:
    n = juniors + seniors
    records = [{"id": f"cv-{i}", "provenance": {"years": 1.0 if i < juniors else 5.0}} for i in range(n)]
    labels = np.zeros((n, len(GROUPS)), dtype=int)
    labels[:, 0] = 1
    labels[::2, 1] = 1
    return DevSet("toy", "hash", records, labels, np.arange(n), np.array(["train"] * n))


def test_group_of_uses_half_open_bands_and_lists():
    assert fairness.group_of(1.9, BANDS) == "junior"
    assert fairness.group_of(2, BANDS) == "senior"
    assert fairness.group_of(None, BANDS) is None
    assert fairness.group_of("en", [{"name": "x", "values": ["en"]}]) == "x"


def test_a_model_that_misses_evidence_of_one_group_is_flagged():
    dev = _dev(40, 60)
    unfair = dev.labels.copy()
    unfair[:30, 0] = 0
    models = {"fair": {"levels": dev.labels[None], "review": None},
              "unfair": {"levels": unfair[None], "review": np.zeros((1, *dev.labels.shape), dtype=bool)}}
    entry = fairness.evaluate(dev, models, CONFIG)["years"]
    junior = entry["groups"]["junior"]["models"]
    assert junior["unfair"]["metrics"]["missed_evidence_rate"] == pytest.approx(0.5)
    low, high = junior["unfair"]["difference_ci95"]["missed_evidence_rate"]
    assert 0 < low < high
    assert junior["fair"]["difference_ci95"]["missed_evidence_rate"] == [0.0, 0.0]
    assert junior["fair"]["metrics"]["review_rate"] is None and junior["unfair"]["metrics"]["review_rate"] == 0
    assert "difference" not in entry["groups"]["senior"]["models"]["unfair"]


def test_small_groups_are_listed_but_not_evaluated():
    dev = _dev(10, 60)
    entry = fairness.evaluate(dev, {"m": {"levels": dev.labels[None], "review": None}}, CONFIG)["years"]
    assert entry["groups"]["junior"] == {"documents": 10, "cells_above_0": 15, "share_above_0": pytest.approx(15 / 70),
                                         "models": {}, "evaluated": False}
