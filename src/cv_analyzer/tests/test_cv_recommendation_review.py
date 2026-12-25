import json

import pytest

from cv_analyzer.research import recommendation_review as review
from cv_analyzer.research.dataset import GROUPS


def test_sample_balances_groups_and_evidence_without_repeating_a_cv():
    levels = {f"cv-{i:02}": {g: (i + k) % 3 for k, g in enumerate(GROUPS)} for i in range(90)}
    pairs = review.choose(levels, per_group=4, seed=1)
    assert len(pairs) == len({cv for cv, _ in pairs}) == 4 * len(GROUPS)
    for group in GROUPS:
        chosen = [levels[cv][group] for cv, g in pairs if g == group]
        assert sum(level > 0 for level in chosen) == 2
    assert pairs == review.choose(levels, per_group=4, seed=1)


def test_replay_answers_only_from_recorded_replies(tmp_path):
    class Client:
        cache_dir = tmp_path

        def key(self, conversation, repeat):
            return conversation[0]

    (tmp_path / "known.json").write_text(json.dumps({"reply": "{}", "usage": {"cost": 0}}), encoding="utf-8")
    complete = review.replay(Client())
    assert complete(None, ["known"]) == ("{}", {"cost": 0})
    with pytest.raises(review.LlmUnavailable):
        complete(None, ["unknown"])


def test_worksheet_escapes_cv_text_and_marks_evidence():
    item = {"item_id": "cv:DATA", "group": "DATA", "predicted_level": 1, "status": "SCORED", "evidence": [[3, 6]],
            "recommended": [{"code": "x", "text": "Làm sạch dữ liệu"}], "text": "<b>SQL</b>"}
    page = review.worksheet([item], "b1")
    assert "&lt;b&gt;<mark>SQL</mark>&lt;/b&gt;" in page and "Làm sạch dữ liệu" in page


def test_score_splits_by_evidence_and_refuses_other_ratings(tmp_path):
    (tmp_path / "items.json").write_text(json.dumps({"items": [{"item_id": "a"}, {"item_id": "b"}]}), encoding="utf-8")
    ratings = [{"item_id": "a", "predicted_level": 0, "verdict": "accept"}, {"item_id": "b", "predicted_level": 2, "verdict": "reject"}]
    path = tmp_path / "review.json"
    path.write_text(json.dumps({"ratings": ratings}), encoding="utf-8")
    stats = review.score(tmp_path, path)
    assert stats["all"]["accept_rate"] == 0.5
    assert stats["without_evidence"]["accept"] == 1 and stats["with_evidence"]["reject"] == 1
    assert "| Tất cả | 2 | 1 | 0 | 1 | 50.0%" in review.render(stats)
    path.write_text(json.dumps({"ratings": ratings[:1]}), encoding="utf-8")
    with pytest.raises(SystemExit):
        review.score(tmp_path, path)
