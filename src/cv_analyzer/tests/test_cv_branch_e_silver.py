import json

import numpy as np
import pytest

from cv_analyzer.research import branch_e_silver as bs
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval.data import DevSet

DATA = GROUPS.index("DATA")
CONFIG = {"evaluation": {"learnable_groups": ["DATA"], "bootstrap": 200, "bootstrap_seed": 1},
          "criteria": {"max_missed_no_diacritics": 0.33, "min_difference_original": -0.02,
                       "max_missed_original": {"software": 0.29}, "max_false_evidence": 0.1},
          "families": {"software": ["QA"]}}


def dev():
    labels = np.zeros((60, len(GROUPS)), dtype=int)
    labels[::2, DATA] = 1
    records = [{"id": f"cv{i}", "provenance": {"primary_keyword": "QA" if i < 30 else "Data Science"}} for i in range(60)]
    return DevSet("toy", "sha", records, labels, np.arange(60), np.array(["train"] * 60))


def levels(labels, missed):
    """The gold levels without every evidence cell of the first `missed` CVs, in two repeats."""
    predicted = labels.copy()
    predicted[:missed] = 0
    return np.stack([predicted, predicted])


def outcome(nodia, silver, current=(20, 40)):
    d = dev()
    runs = {name: {"clean": levels(d.labels, clean), "no_diacritics": levels(d.labels, bare)}
            for name, (clean, bare) in {"e-current": current, "e-nodia": nodia, "e-silver": silver}.items()}
    config = {**CONFIG, "criteria": {**CONFIG["criteria"], "max_missed_original": {"software": 0.7}}}
    return bs.decide(d, runs, np.ones(60, dtype=bool), config)


def test_the_simpler_version_wins_unless_silver_is_clearly_better():
    assert outcome((20, 10), (20, 10))["chosen"] == "e-nodia"
    assert outcome((20, 10), (0, 0))["chosen"] == "e-silver"


def test_a_version_that_fails_is_not_chosen():
    result = outcome((20, 40), (20, 10))
    assert result["chosen"] == "e-silver" and not result["versions"]["e-nodia"]["criteria"]["1 missed without diacritics"]
    worse = outcome((50, 10), (50, 10))
    assert worse["chosen"] == "e-current" and not worse["versions"]["e-silver"]["criteria"]["3 not worse on the original"]


def test_levels_are_read_back_and_gaps_refused(tmp_path):
    rows = [{"variant": "clean", "repeat": r, "id": i, "levels": {g: r for g in GROUPS}} for r in range(2) for i in "ab"]
    (tmp_path / "predictions.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    assert bs.load_levels(tmp_path, ["b", "a"])["clean"].shape == (2, 2, len(GROUPS))
    (tmp_path / "predictions.jsonl").write_text("\n".join(map(json.dumps, rows[:3])), encoding="utf-8")
    with pytest.raises(ValueError):
        bs.load_levels(tmp_path, ["a", "b"])


def test_a_copy_without_diacritics_keeps_the_evidence_in_place():
    text = "Kỹ sư dữ liệu\n\nGIỚI THIỆU BẢN THÂN\nTôi đã xây dựng mô hình."
    copy = bs.without_diacritics({"id": "a", "text": text})
    start = text.index("xây dựng")
    assert copy["text"][start:start + 8] == "xay dung" and copy["sections"]
