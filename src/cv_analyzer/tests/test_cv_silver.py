import numpy as np
import pytest

from cv_analyzer.research import public_resumes, silver, tier3
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval.data import DevSet

FAMILIES = {"data": ["Data Science"], "software": ["QA"]}
LIMITS = {"jaccard": 0.8, "cosine": 0.9, "sentence_words": 8}


def row(identifier, text, keyword="QA"):
    return {"id": identifier, "Position": "Engineer", "Highlights": "", "Moreinfo": text, "CV": text, "Primary Keyword": keyword}


def test_prepare_drops_copies_and_shared_sentences():
    shared = "I built a chatbot for the support team of a large bank."
    rows = [row("a", "Wrote automated tests in Java for a payment platform with four other engineers."),
            row("b", "Wrote automated tests in Java for a payment platform with four other engineers."),
            row("c", shared + " Later I moved to warehouse logistics and planned deliveries across nine countries."),
            row("d", "Drew interface sketches for travel applications and ran interviews with customers in Spain.")]
    others = [row("used", "Taught mathematics at a school for ten years before joining an insurance company. " + shared)]
    documents, dropped = silver.prepare(rows, others, 1, LIMITS)
    assert {d["id"] for d in documents} in ({"a", "d"}, {"b", "d"})
    assert dropped == {"near-duplicate of a kept profile": 1, "sentence shared with a used or reserved profile": 1}
    assert documents[0]["sections"] and documents[0]["preprocessing_version"]
    assert silver.prepare(rows[::-1], others, 1, LIMITS)[0] == documents


def test_the_order_does_not_follow_the_draw():
    candidates = [{"id": f"p{i}", "Primary Keyword": "QA", "_ai_mention": i < 100} for i in range(5000)]
    drawn, _ = public_resumes.sample(candidates, {"QA": 100}, 61, 0.7)
    drawn.sort(key=lambda r: silver.order_key(61, r["id"]))
    assert 0.5 <= np.mean([r["_ai_mention"] for r in drawn[:50]]) <= 0.9


def outcome(identifier, levels, valid=True):
    return {"id": identifier, "valid": valid, "cost_usd": 0.002,
            "groups": {g: {"level": int(level), "confidence": 0.9} for g, level in zip(GROUPS, levels)}}


def toy_dev():
    labels = np.zeros((12, len(GROUPS)), dtype=int)
    labels[::2, 1] = 1
    records = [{"id": f"cv{i}", "text": "x", "provenance": {"primary_keyword": "Data Science" if i < 6 else "QA"}}
               for i in range(12)]
    return DevSet("toy", "sha", records, labels, np.arange(12), np.array(["train"] * 12))


def test_check_compares_with_gold_and_tier0():
    dev = toy_dev()
    config = {"evaluation": {"learnable_groups": ["DATA"]}, "check": {"reference_family": "data", "min_qwk": 0.7}}
    sample = silver.check_sample(dev, FAMILIES, 4, seed=1)
    assert {k: len(v) for k, v in sample.items()} == {"data": 4, "software": 4}
    assert all(i < 6 for i in sample["data"]) and all(i >= 6 for i in sample["software"])
    sample = {"data": np.arange(6), "software": np.arange(6, 12)}
    right = {r["id"]: outcome(r["id"], row) for r, row in zip(dev.records, dev.labels)}
    report = silver.check_report(dev, sample, right, np.zeros_like(dev.labels), config)
    assert report["passed"] and report["models"]["silver"]["missed_outside_reference"] == 0
    assert report["models"]["tier0"]["missed_outside_reference"] == 1
    assert report["cost_usd"] == pytest.approx(0.024)
    missing = {**right, "cv6": outcome("cv6", [0] * 7), "cv8": outcome("cv8", [0] * 7)}
    assert not silver.check_report(dev, sample, missing, dev.labels, config)["passed"]


def test_invalid_replies_are_dropped_and_unsafe_texts_refused():
    documents = [{"id": "a", "text": "x"}, {"id": "b", "text": "y"}]
    records = silver.silver_records(documents, [outcome("a", [1] * 7), outcome("b", [0] * 7, valid=False)])
    assert [r["id"] for r in records] == ["a"] and records[0]["levels"]["DATA"] == 1
    with pytest.raises(tier3.Tier3Error):
        silver.label_all(None, {}, documents, 1)


def test_an_invalid_document_is_replaced_by_the_next(monkeypatch):
    documents = [{"id": i} for i in "abcd"]
    monkeypatch.setattr(silver, "label_all", lambda client, framework, batch, workers:
                        [outcome(d["id"], [0] * 7, valid=d["id"] != "b") for d in batch])
    records, outcomes = silver.label_until(None, {}, documents, 2, 1)
    assert [r["id"] for r in records] == ["a", "c"] and len(outcomes) == 3
    assert len(silver.label_until(None, {}, documents, 9, 1)[0]) == 3
