import json

import numpy as np
import pytest
import yaml

from cv_analyzer.research import compare
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval.data import DevSet
from cv_analyzer.research.eval.folds import fold_sha256, repeated_folds

EVALUATION = {"folds": 5, "seeds": [11, 23], "bootstrap": 50, "bootstrap_seed": 1,
              "learnable_groups": ["FOUNDATION", "DATA"], "reference": "tier0"}


def dev_set(n=60):
    rng = np.random.default_rng(0)
    records = [{"id": f"cv-{i:03d}", "languages": {"primary": "vi" if i % 3 else "en"}} for i in range(n)]
    labels = rng.choice(4, size=(n, len(GROUPS)), p=[0.6, 0.25, 0.1, 0.05])
    return DevSet("toy", "manifest-hash", records, labels, np.array([f"g{i}" for i in range(n)]),
                  np.array(["train"] * (n - 15) + ["val"] * 15))


def write_run(path, dev, models, seeds, folds_sha256=None, manifest="manifest-hash"):
    """models: name -> levels of shape (repeats, documents, groups)."""
    path.mkdir()
    (path / "config.yaml").write_text(yaml.safe_dump({"evaluation": {**EVALUATION, "seeds": seeds}}))
    result = {"manifest_sha256": manifest, "started_at": "2026-12-19T00:00:00+00:00"}
    if folds_sha256:
        result["folds_sha256"] = folds_sha256
    (path / "results.json").write_text(json.dumps(result))
    (path / "environment.json").write_text(json.dumps({"git_commit": "abc", "git_dirty": False,
                                                       "libraries": {"scikit-learn": "1.10.0"}}))
    with (path / "predictions.jsonl").open("w") as handle:
        for name, levels in models.items():
            for r, repeat in enumerate(levels):
                for record, row in zip(dev.records, repeat):
                    handle.write(json.dumps({"model": name, "repeat": r, "id": record["id"],
                                             "levels": dict(zip(GROUPS, row.tolist())),
                                             "confidence": dict(zip(GROUPS, [0.5] * len(GROUPS)))}) + "\n")
    return compare.load_run(path)


def noisy(labels, rate, seed, repeats):
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(repeats):
        flip = rng.random(labels.shape) < rate
        out.append(np.where(flip, rng.integers(0, 4, labels.shape), labels))
    return np.array(out)


@pytest.fixture
def setup(tmp_path):
    dev = dev_set()
    tier0 = noisy(dev.labels, 0.4, 1, 1)
    hash_ = fold_sha256(repeated_folds(dev.labels, dev.groups, 5, [11, 23]), dev.ids)
    runs = {
        "base": write_run(tmp_path / "base", dev, {"tier0": np.repeat(tier0, 2, 0), "weak": noisy(dev.labels, 0.6, 2, 2)},
                          [11, 23]),
        "t2": write_run(tmp_path / "t2", dev, {"tier0": np.repeat(tier0, 2, 0), "strong": noisy(dev.labels, 0.1, 3, 2)},
                        [11, 23], folds_sha256=hash_),
        "t3": write_run(tmp_path / "t3", dev, {"tier0": tier0, "llm": noisy(dev.labels, 0.05, 4, 3)}, [11]),
    }
    config = {"evaluation": EVALUATION, "models": [
        {"name": "tier0", "run": "base", "model": "tier0", "tier": 0, "label": "rules"},
        {"name": "weak", "run": "base", "model": "weak", "tier": 1, "label": "weak"},
        {"name": "strong", "run": "t2", "model": "strong", "tier": 2, "label": "strong"},
        {"name": "llm", "run": "t3", "model": "llm", "tier": 3, "label": "llm"}]}
    return dev, runs, config, tmp_path


def test_compare_gives_paired_differences_between_every_pair(setup):
    dev, runs, config, _ = setup
    result = compare.compare(dev, runs, config)
    assert [result["chosen"][n]["repeats"] for n in result["chosen"]] == [2, 2, 2, 3]
    low, high = result["differences"]["weak"]["llm"]["qwk"]
    assert 0 < low < high
    low, high = result["differences"]["llm"]["weak"]["mae"]
    assert 0 < low < high
    table = compare.comparison(result, config)
    assert "## Paired differences in qwk" in table
    assert "| llm | **+" in table.split("## Paired differences in qwk")[1]


@pytest.mark.parametrize("change, message", [
    ("manifest", "another manifest"),
    ("missing", "misses 1 development CVs"),
    ("seeds", "seeds"),
    ("hash", "fold hash"),
    ("tier0", "Tier 0 gives other levels"),
])
def test_compare_refuses_runs_that_do_not_match(setup, change, message):
    dev, runs, config, tmp_path = setup
    tier0 = runs["base"]["predictions"]["tier0"]
    levels = np.array([[tier0[r][i][0] for i in dev.ids] for r in sorted(tier0)])
    strong = noisy(dev.labels, 0.1, 3, 2)
    models, kwargs, seeds, kept = {"tier0": levels, "strong": strong}, {}, [11, 23], dev
    if change == "manifest":
        kwargs["manifest"] = "other"
    elif change == "missing":
        kept = dev.subset(np.arange(1, len(dev.ids)))
        models = {"tier0": levels[:, 1:], "strong": strong[:, 1:]}
    elif change == "seeds":
        seeds = [11, 99]
    elif change == "hash":
        kwargs["folds_sha256"] = "0" * 64
    else:
        changed = levels.copy()
        changed[0, 0, 0] = (changed[0, 0, 0] + 1) % 4
        models["tier0"] = changed
    runs["t2"] = write_run(tmp_path / "changed", kept, models, seeds, **kwargs)
    with pytest.raises(ValueError, match=message):
        compare.compare(dev, runs, config)
