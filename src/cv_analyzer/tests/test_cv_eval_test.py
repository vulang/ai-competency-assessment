import hashlib
import json

import pytest

from cv_analyzer.research import eval_test, splits
from cv_analyzer.research.dataset import GROUPS


def _write_locked_fixture(tmp_path, tamper_test=False):
    rec = {
        "id": "d407037b-0000-0000-0000-000000000001",
        "text": "Built machine learning models to predict customer default.",
        "state": "complete",
        "gold": {g: {"level": 1 if g == "FOUNDATION" else 0, "spans": []} for g in GROUPS},
    }
    text_hash = hashlib.sha256(rec["text"].encode("utf-8")).hexdigest()
    splits_dir = tmp_path / "splits"
    splits_dir.mkdir(parents=True)
    test_file = splits_dir / "test.jsonl"
    test_file.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    test_sha = splits.lock_digest([(rec["id"], text_hash)])

    manifest = {
        "dataset_version": "toy-v1",
        "documents": [{"id": rec["id"], "split": "test", "group": "g1", "text_sha256": text_hash}],
    }
    lock = {"dataset_version": "toy-v1", "test_ids": [rec["id"]], "test_sha256": test_sha}
    manifest_p = tmp_path / "manifest.json"
    lock_p = tmp_path / "test.lock.json"
    manifest_p.write_text(json.dumps(manifest), encoding="utf-8")
    lock_p.write_text(json.dumps(lock), encoding="utf-8")
    if tamper_test:
        test_file.write_text(json.dumps({**rec, "text": "tampered"}) + "\n", encoding="utf-8")
    return manifest_p, lock_p, splits_dir


def test_load_locked_test_verifies_hash_and_rejects_tampering(tmp_path):
    mp, lp, sp = _write_locked_fixture(tmp_path, tamper_test=False)
    ds = eval_test.load_locked_test(mp, lp, sp)
    assert len(ds.records) == 1
    assert ds.labels[0, GROUPS.index("FOUNDATION")] == 1

    mp2, lp2, sp2 = _write_locked_fixture(tmp_path / "t", tamper_test=True)
    with pytest.raises(ValueError, match="hash"):
        eval_test.load_locked_test(mp2, lp2, sp2)
