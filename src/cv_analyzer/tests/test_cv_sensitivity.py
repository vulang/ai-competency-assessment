import json

import numpy as np
import pytest
import yaml

from cv_analyzer.preprocessing.pipeline import preprocess_text
from cv_analyzer.research import compare, sensitivity, tier0
from cv_analyzer.research.baselines import REPO
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval.data import DevSet

CV = """Data Scientist

KINH NGHIỆM
• Xây dựng mô hình phân loại tại Đại học Bách khoa Hà Nội, 2021
• Built a churn model with scikit-learn at Example Software JSC

HỌC VẤN
Tốt nghiệp tại University of Bath.

KỸ NĂNG
Python, SQL"""


def test_masks_remove_only_the_names():
    school = sensitivity.rewrite(CV, "mask_school", "s")
    assert "Bách khoa" not in school and "Bath" not in school and "Example Software JSC" in school
    assert "• Xây dựng mô hình phân loại tại [ORG], 2021" in school
    assert "Tốt nghiệp tại [ORG]" in school  # the span starts inside "tại"
    assert "Example Software" not in sensitivity.rewrite(CV, "mask_institution", "s")
    assert school.count("\n") == CV.count("\n")


def test_the_mask_token_is_no_lexicon_cue():
    lexicon = tier0.Lexicon.load(REPO / "data/dictionary/cv-lexicon-v1.yaml")
    assert lexicon.kinds(f"tại {sensitivity.MASK_TOKEN} năm") == {}


def test_rewrites_are_reproducible_and_keep_the_content():
    for variant in ("typos_2", "typos_5", "no_diacritics", "flat_format", "section_shuffle"):
        assert sensitivity.rewrite(CV, variant, "s") == sensitivity.rewrite(CV, variant, "s")
    assert "Xay dung mo hinh phan loai tai Dai hoc" in sensitivity.rewrite(CV, "no_diacritics", "s")
    flat = sensitivity.rewrite(CV, "flat_format", "s")
    assert "\n" not in flat and "•" not in flat
    shuffled = sensitivity.rewrite(CV, "section_shuffle", "s")
    assert shuffled != CV and shuffled.startswith("Data Scientist")
    assert sorted(line for line in shuffled.splitlines() if line) == sorted(line for line in CV.splitlines() if line)


def test_typos_skip_tokens_and_follow_the_rate():
    text = "[NAME] " + "xây dựng pipeline machine learning " * 400
    rewritten = sensitivity.rewrite(text, "typos_5", "s")
    words = list(zip(text.split(), rewritten.split()))
    eligible = [(a, b) for a, b in words if len(a) >= 4 and a != "[NAME]"]
    assert rewritten.startswith("[NAME] ")
    assert 0.02 < np.mean([a != b for a, b in eligible]) < 0.08


def _dev(n=40):
    records = []
    for i in range(n):
        positive = i % 2 == 0
        text = CV if positive else "Kế toán\n\nKINH NGHIỆM\n• Lập báo cáo thuế và sổ sách hằng tháng"
        document = preprocess_text(text).document()
        records.append({"id": f"cv-{i:03d}", "text": document["text"], "sections": document["sections"],
                        "preprocessing_version": document["preprocessing_version"], "annotations": []})
    labels = np.zeros((n, len(GROUPS)), dtype=int)
    labels[::2, 0] = 1
    return DevSet("toy", "manifest-hash", records, labels, np.array([f"g{i}" for i in range(n)]), np.array(["train"] * n))


EVALUATION = {"folds": 2, "seeds": [11], "bootstrap": 20, "bootstrap_seed": 1, "learnable_groups": ["FOUNDATION"]}


def test_tier1_refits_the_recorded_folds_and_adds_the_retrained_masks(tmp_path):
    dev = _dev()
    run = tmp_path / "phase5"
    run.mkdir()
    tier1 = {"tfidf": {"word_ngram": [1, 2], "char_ngram": [3, 5]}, "min_support": 3, "logreg": {"grid": {"C": [1.0]}}}
    (run / "config.yaml").write_text(yaml.safe_dump({"evaluation": EVALUATION, "tier1": tier1}))
    (run / "environment.json").write_text("{}")
    params = {"min_df": 1, "max_df": 1.0, "C": 1.0}
    (run / "results.json").write_text(json.dumps({
        "manifest_sha256": "manifest-hash", "models": {"logreg-cumulative": {"params": [params, params]}}}))
    with (run / "predictions.jsonl").open("w") as handle:
        for record, row in zip(dev.records, dev.labels):
            handle.write(json.dumps({"model": "logreg-cumulative", "repeat": 0, "id": record["id"],
                                     "levels": dict(zip(GROUPS, row.tolist())), "confidence": dict.fromkeys(GROUPS, 0.9)}) + "\n")
    config = {"evaluation": EVALUATION, "runs": {"tier0-1": str(run)}, "tier1": {"model": "logreg-cumulative"}}
    variants = {name: sensitivity.variant_records(dev.records, name, 1) for name in ("mask_school", "flat_format")}
    levels, agreement = sensitivity.run_tier1(dev, variants, config, jobs=1)
    assert agreement == 1.0
    assert set(levels) == {"clean", "mask_school", "flat_format", "mask_school+retrained"}
    assert all(v.shape == (1, 40, 7) for v in levels.values())


def test_tier3_sends_only_changed_and_safe_cvs(tmp_path, monkeypatch):
    dev = _dev(4)
    recorded = np.stack([dev.labels, dev.labels])
    monkeypatch.setattr(compare, "load_run", lambda path: None)
    monkeypatch.setattr(compare, "arrays", lambda run, model, ids: (recorded, None))
    t3 = {"framework": "data/frameworks/cv-v1.yaml", "model": "m", "workers": 1}
    monkeypatch.setattr(sensitivity, "_tier3_client", lambda config, key: (None, t3))
    sent = []

    def label(client, framework, record, examples, repeat):
        sent.append(record["id"])
        return {"cost_usd": 0.001, "valid": True,
                "groups": {g: {"level": 0, "confidence": 0.9} for g in GROUPS}}

    monkeypatch.setattr(sensitivity.tier3, "label", label)
    variants = {"mask_school": sensitivity.variant_records(dev.records, "mask_school", 1)}
    variants["mask_school"][2]["text"] += "\nLiên hệ: someone@example.com"
    affected = {"mask_school": sensitivity.changed(dev, variants["mask_school"])}
    levels, calls = sensitivity.run_tier3(dev, variants, affected, {"runs": {"tier3": "x"}, "tier3": {"model": "m"}}, "key")
    assert sent == ["cv-000"]
    assert calls["mask_school"] == {"calls": 1, "not_sent": 1, "valid": 1, "cost_usd": 0.001}
    assert affected["mask_school"].tolist() == [True, False, False, False]
    assert levels["mask_school"][0, 0, 0] == 0 and levels["mask_school"][0, 2, 0] == 1


def test_summary_counts_changes_among_the_changed_cvs_only():
    dev = _dev(10)
    after = dev.labels.copy()
    after[0, 0] = 0
    affected = {"typos_5": np.array([True, True] + [False] * 8)}
    result = sensitivity.summarise(dev, {"clean": dev.labels[None], "typos_5": after[None]}, affected, {"evaluation": EVALUATION})
    entry = result["typos_5"]
    assert entry["documents_compared"] == 2
    assert entry["cells_changed"] == pytest.approx(1 / 14)
    assert entry["cells_higher"] == 0 and entry["evidence_lost"] == 1.0
    assert entry["difference"]["mae"] > 0
