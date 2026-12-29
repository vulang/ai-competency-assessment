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


def test_items_hold_the_served_result_and_a_fallback_is_refused(monkeypatch):
    records = [{"id": "a", "text": "Dùng SQL"}, {"id": "b", "text": "Dùng Excel"}]

    def analyse(record, loaded, complete_fn):
        cell = {"group": "DATA", "level": 1, "status": "SCORED", "evidence": [{"start": 5, "end": 8}], "missing_indicators": ["DATA.2.1"]}
        return {"fallback": loaded == "broken", "tier_used": "tier0", "attempts": [], "groups": [cell]}

    monkeypatch.setattr(review.inference, "analyse", analyse)
    served = review.profiles(records, "bundle", None)
    framework = {"groups": [{"indicators": [{"code": "DATA.2.1", "text_vi": "Phân tích dữ liệu"}]}]}
    item, = review.build_items({r["id"]: r for r in records}, [("b", "DATA")], served, framework)
    assert (item["item_id"], item["predicted_level"], item["evidence"]) == ("b:DATA", 1, [[5, 8]])
    assert item["recommended"] == [{"code": "DATA.2.1", "text": "Phân tích dữ liệu"}] and item["text"] == "Dùng Excel"
    with pytest.raises(SystemExit, match="a was answered by tier0"):
        review.profiles(records, "broken", None)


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
