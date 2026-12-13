import json
from pathlib import Path

import numpy as np
import pytest
from sklearn.metrics import cohen_kappa_score, f1_score

from cv_analyzer.research import explain, tier0, tier1
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval import data, folds, metrics

REPO = Path(__file__).resolve().parents[3]
LEXICON = tier0.Lexicon.load(REPO / "data/dictionary/cv-lexicon-v1.yaml")


def random_labels(seed, n=60):
    rng = np.random.default_rng(seed)
    return rng.choice(4, size=(n, len(GROUPS)), p=[0.6, 0.25, 0.1, 0.05])


def test_group_metrics_match_scikit_learn():
    true, pred = random_labels(1), random_labels(2)
    for g in range(len(GROUPS)):
        cm = metrics.confusion(true[:, g], pred[:, g])
        assert metrics.qwk(cm) == pytest.approx(cohen_kappa_score(true[:, g], pred[:, g], weights="quadratic"))
        assert metrics.macro_f1(cm) == pytest.approx(f1_score(true[:, g], pred[:, g], average="macro"))


def test_summary_conventions():
    true = np.zeros((4, len(GROUPS)), dtype=int)
    pred = true.copy()
    true[0, 0], pred[1, 0], pred[2, 1] = 1, 1, 2
    result = metrics.summary(true, pred, learnable=("FOUNDATION",))
    ethics = result["by_group"]["ETHICS"]
    assert ethics["macro_f1"] == 1.0 and np.isnan(ethics["qwk"])
    assert result["macro_f1_learnable"] == result["by_group"]["FOUNDATION"]["macro_f1"]
    assert result["exact_match"] == 0.25
    assert result["hamming_loss"] == pytest.approx(3 / 28)
    # 27 cells labelled 0; 25 predicted 0 correctly; 2 labelled-0 cells predicted with evidence.
    assert result["level0_recall"] == pytest.approx(25 / 27)
    assert result["level0_precision"] == pytest.approx(25 / 26)
    assert result["false_evidence_rate"] == pytest.approx(2 / 27)


def test_coverage_accuracy_keeps_the_most_confident_cells_first():
    true = np.array([[0, 0], [1, 1]])
    pred = np.array([[0, 1], [1, 0]])
    confidence = np.array([[0.9, 0.2], [0.8, 0.1]])
    curve = metrics.coverage_accuracy(true, pred, confidence, points=2)
    assert curve == [{"coverage": 0.5, "accuracy": 1.0}, {"coverage": 1.0, "accuracy": 0.5}]


def test_bootstrap_difference_of_a_model_with_itself_is_zero():
    true, pred = random_labels(3), random_labels(4)
    samples = metrics.bootstrap(true, {"a": [pred], "b": [pred.copy()]}, iterations=20, seed=0)
    diff = metrics.difference_intervals(samples, "a")["b"]
    assert diff["macro_f1"] == [0.0, 0.0] and diff["mae"] == [0.0, 0.0]


def test_folds_keep_leak_groups_together_and_cover_every_document_once():
    labels = random_labels(5, n=80)
    groups = np.array([f"g{i // 2}" for i in range(80)])
    for repeat in folds.repeated_folds(labels, groups, n_splits=5, seeds=[1, 2]):
        seen = np.concatenate([test for _, test in repeat])
        assert sorted(seen) == list(range(80))
        for train, test in repeat:
            assert not set(groups[train]) & set(groups[test])


def _write_split(directory: Path, split: str, records: list[dict]) -> None:
    with (directory / f"{split}.jsonl").open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")


def _dev_record(doc_id: str, text: str) -> dict:
    gold = {g: {"level": 0, "spans": []} for g in GROUPS}
    return {"id": doc_id, "text": text, "state": "complete", "gold": gold}


def test_load_dev_checks_hashes_and_never_needs_the_test_split(tmp_path):
    train, val = _dev_record("t1", "train text"), _dev_record("v1", "validation text")
    manifest = {"dataset_version": "x", "documents": [
        {"id": "t1", "split": "train", "group": "t1", "text_sha256": data.text_sha256(train)},
        {"id": "v1", "split": "val", "group": "v1", "text_sha256": data.text_sha256(val)},
        {"id": "s1", "split": "test", "group": "s1", "text_sha256": "0"}]}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    _write_split(tmp_path, "train", [train])
    _write_split(tmp_path, "val", [val])
    dev = data.load_dev(tmp_path / "manifest.json", tmp_path)
    assert dev.ids == ["t1", "v1"] and list(dev.splits) == ["train", "val"]
    _write_split(tmp_path, "val", [{**val, "text": "edited"}])
    with pytest.raises(ValueError, match="hash"):
        data.load_dev(tmp_path / "manifest.json", tmp_path)


def levels_of(text: str, section: str = "EXPERIENCE") -> dict[str, int]:
    record = {"text": text, "sections": [{"start": 0, "end": len(text), "label": section}]}
    return {g: v["level"] for g, v in tier0.analyse(record, LEXICON).items()}


def test_tier0_follows_the_guide_boundary_examples():
    assert levels_of("Skills: ChatGPT, Python.", "SKILLS")["TOOLS"] == 0
    assert levels_of("Used ChatGPT to draft product descriptions and checked each output.")["TOOLS"] == 1
    assert levels_of("Built a churn classifier with XGBoost and evaluated its recall.")["FOUNDATION"] == 2
    assert levels_of("Built a churn classifier for the sales team.")["FOUNDATION"] == 1
    assert levels_of("Managed an AI team.")["APPLICATION"] <= 1
    assert levels_of("Phân tích dữ liệu bán hàng bằng SQL và tạo dashboard Power BI.")["DATA"] == 1


def test_tier0_needs_a_scope_cue_for_advanced():
    without = "Built a fraud detection model with random forest and compared its accuracy."
    assert levels_of(without)["FOUNDATION"] == 2
    assert levels_of("Led the team that " + without[0].lower() + without[1:])["FOUNDATION"] == 3


def test_tier0_does_not_read_the_vietnamese_word_ai_as_artificial_intelligence():
    assert levels_of("Tôi đã xây dựng quy trình cho bất kỳ ai trong nhóm.")["FOUNDATION"] == 0


def test_tier0_counts_ai_courses_in_list_sections_for_future_of_work_only():
    levels = levels_of("Coursera: Deep Learning Specialization, 2021", "CERTIFICATIONS")
    assert levels["FUTURE_OF_WORK"] == 1 and levels["FOUNDATION"] == 0


def test_clip_rare_merges_rare_levels_downwards():
    y = np.array([0] * 5 + [1] * 4 + [2] * 1 + [3])
    assert list(tier1.clip_rare(y, 3)) == [0] * 5 + [1] * 6
    y = np.array([0] * 5 + [1] * 4 + [2] * 2 + [3])
    assert list(tier1.clip_rare(y, 3)) == [0] * 5 + [1] * 4 + [2] * 3


@pytest.mark.parametrize("model", tier1.MODELS)
@pytest.mark.parametrize("encoding", tier1.ENCODINGS)
def test_tier1_predicts_levels_with_ordered_probabilities(model, encoding):
    rng = np.random.default_rng(0)
    words = {0: "sales marketing client", 1: "sql dashboard report", 2: "trained classifier xgboost recall"}
    y = rng.choice(3, size=60, p=[0.5, 0.3, 0.2])
    texts = [f"{words[level]} note {rng.integers(1000)}" for level in y]
    Y = np.zeros((60, len(GROUPS)), dtype=int)
    Y[:, 0] = y
    vec = tier1.vectorizer(1, 1.0)
    X = vec.fit_transform(texts)
    params = {"C": 1.0, "max_depth": 2, "learning_rate": 0.3, "n_estimators": 20, "early_stopping_rounds": 5,
              "subsample": 1.0, "colsample_bytree": 1.0, "validation_fraction": 0.2, "max_features": 50}
    group = tier1.GroupModel(model, encoding, params, min_support=3, seed=0).fit(X, y)
    proba = group.level_proba(X)
    assert np.allclose(proba.sum(axis=1), 1) and (proba >= -1e-9).all()
    levels, confidence = tier1.fit_predict(X, Y, X, model, encoding, params, min_support=3, seed=0)
    assert (levels[:, 1:] == 0).all()
    assert (levels[:, 0] == y).mean() > 0.8
    assert ((confidence > 0) & (confidence <= 1)).all()


def test_proxy_flags_mark_job_titles_headings_and_placeholders():
    text = "Project Manager\nKINH NGHIỆM\nUsed SQL at [COMPANY] as a project lead on project X."
    record = {"text": text, "institutions": [],
              "sections": [{"start": 0, "end": 15, "label": "HEADER", "heading": ""},
                           {"start": 16, "end": len(text), "label": "EXPERIENCE", "heading": "KINH NGHIỆM"}]}
    vocabulary = explain.proxy_vocabulary([record])
    assert explain.proxy_flags("word__project manager", vocabulary) == ["header_title"]
    assert explain.proxy_flags("word__project", vocabulary) == []
    assert explain.proxy_flags("word__kinh", vocabulary) == ["section_heading"]
    assert explain.proxy_flags("char__ manager ", vocabulary) == ["header_title"]
    assert explain.proxy_flags("word__sql", vocabulary) == []
    assert explain.proxy_flags("word__company", vocabulary) == ["placeholder"]
