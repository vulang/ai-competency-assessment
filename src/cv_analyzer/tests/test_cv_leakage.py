import json

import numpy as np
import pytest
import yaml

from cv_analyzer.research import leakage
from cv_analyzer.research.dataset import GROUPS, file_sha256, text_sha256
from cv_analyzer.research.eval.data import DevSet
from cv_analyzer.research.eval.folds import folds


def write_snapshot(tmp_path, texts):
    """texts: split -> {id: text}; every record carries labels that read_texts must drop."""
    documents, files = [], {}
    for split, records in texts.items():
        path = tmp_path / f"{split}.jsonl"
        with path.open("w", encoding="utf-8") as handle:
            for i, text in records.items():
                record = {"id": i, "text": text, "provenance": {"record_id": i}, "gold": {"FOUNDATION": {"level": 2}},
                          "annotations": [{"level": 1}]}
                handle.write(json.dumps(record) + "\n")
                documents.append({"id": i, "split": split, "text_sha256": text_sha256(record)})
        files[f"{split}.jsonl"] = file_sha256(path)
    return {"documents": documents, "files": files}


def test_read_texts_keeps_text_and_drops_labels(tmp_path):
    manifest = write_snapshot(tmp_path, {"train": {"a": "one"}, "val": {"b": "two"}, "test": {"c": "three"}})
    records = leakage.read_texts(tmp_path, manifest)
    assert {i: r["split"] for i, r in records.items()} == {"a": "train", "b": "val", "c": "test"}
    assert all(set(r) == {"split", "id", "text", "provenance"} for r in records.values())


def test_read_texts_refuses_text_that_does_not_match_the_manifest(tmp_path):
    manifest = write_snapshot(tmp_path, {"train": {"a": "one"}, "val": {"b": "two"}, "test": {"c": "three"}})
    manifest["documents"][2]["text_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="does not match the manifest"):
        leakage.read_texts(tmp_path, manifest)


def test_similarity_measures():
    texts = ["Built a churn model in Python for the retail bank team.",
             "Built a churn model in Python for the retail bank team!",
             "Designed the office network and maintained printers on site.",
             "Senior analyst. Built a churn model in Python for the retail bank team. Led reporting."]
    jaccard, cosine = leakage.jaccard_matrix(texts), leakage.cosine_matrix(texts)
    assert jaccard[0, 1] > 0.9 and cosine[0, 1] > 0.99
    assert jaccard[0, 2] < 0.2 and cosine[0, 2] < 0.2
    shared = leakage.shared_sentences_matrix(texts, min_words=8)
    assert shared[0, 3] == shared[3, 0] == 1 and shared[0, 2] == 0


def test_pairs_separate_test_from_development():
    ids = ["a", "b", "c"]
    split_of = {"a": "train", "b": "val", "c": "test"}
    matrix = np.array([[1, 0.2, 0.9], [0.2, 1, 0.1], [0.9, 0.1, 1]])
    result = leakage.pairs(ids, split_of, {"cosine": matrix}, {"cosine": 0.7}, limit=5)
    assert result["test × development"]["pairs"] == 2
    assert result["test × development"]["cosine"]["over_review"] == 1
    assert result["within development"]["cosine"]["max"] == pytest.approx(0.2)


def test_trace_finds_the_cv_a_prompt_example_was_paraphrased_from():
    texts = {"a": "Data Analyst\nImproved AB tests workflow by applying bootstrap for statistical significance.",
             "b": "Frontend developer. The frontend was made using Bootstrap and jQuery."}
    traced = leakage.trace(["Improved the A/B-testing process by applying bootstrap for significance"], texts,
                           {"a": "test", "b": "train"}, candidates=2)
    assert traced[0]["matches"][0]["id"] == "a" and traced[0]["matches"][0]["split"] == "test"


def test_prompt_quotes_are_the_examples_of_the_boundary_rules():
    quotes = leakage.prompt_quotes(min_words=4)
    assert "Established a channel attribution model using a Markov chain" in quotes
    assert all(len(q.split()) >= 4 for q in quotes)


def test_few_shot_flags_an_example_from_the_test_part_of_its_fold(tmp_path):
    rng = np.random.default_rng(0)
    labels = rng.choice(4, size=(40, len(GROUPS)), p=[0.6, 0.25, 0.1, 0.05])
    ids = [f"cv-{i:02d}" for i in range(40)]
    dev = DevSet("toy", "hash", [{"id": i} for i in ids], labels, np.array(ids), np.array(["train"] * 40))
    held_out = [ids[k] for k in folds(labels, dev.groups, 5, 11)[0][1]]
    train = [i for i in ids if i not in held_out]
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"evaluation": {"folds": 5, "seeds": [11]}}))
    (tmp_path / "results.json").write_text(json.dumps({"few_shot_examples": {"0": [train[0], held_out[0]]}}))
    result = leakage.few_shot(tmp_path, dev)
    assert result["problems"] == [f"fold 0: {held_out[0]} is in the test part of its own fold"]
