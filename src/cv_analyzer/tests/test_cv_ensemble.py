import numpy as np
import pytest

from cv_analyzer.research import calibration, ensemble, error_analysis, tier0
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval.data import DevSet
from cv_analyzer.research.eval.folds import repeated_folds


def test_temperature_scaling_reduces_ece_and_renders_svg():
    rng = np.random.default_rng(42)
    # Overconfident model: reports 0.92–0.98 confidence while true accuracy is ~0.72.
    n = 1000
    conf = rng.uniform(0.90, 0.98, size=n)
    correct = rng.random(n) < 0.72
    before = calibration.calibration_summary(conf, correct)
    t = calibration.fit_temperature(conf, correct)
    cal_conf = calibration.apply_temperature(conf, t)
    after = calibration.calibration_summary(cal_conf, correct)

    assert t > 1.5
    assert after["ece"] < before["ece"] - 0.10
    assert after["nll"] < before["nll"]

    svg = calibration.reliability_svg("Test Diagram", before, after, t)
    assert svg.startswith("<svg") and "ECE=" in svg and "</svg>" in svg


def test_multiclass_temperature_scaling():
    logits = np.array([[4.0, 0.1, 0.0, 0.0], [0.2, 3.5, 0.1, 0.0], [3.0, 2.0, 0.0, 0.0]] * 30)
    probs = np.exp(logits - logits.max(axis=1, keepdims=True))
    probs /= probs.sum(axis=1, keepdims=True)
    y = np.array([0, 1, 1] * 30)
    t = calibration.fit_multiclass_temperature(probs, y)
    cal_p = calibration.apply_multiclass_temperature(probs, t)
    assert np.allclose(cal_p.sum(axis=1), 1.0)
    assert t > 0.5


def test_two_condition_abstention_never_forces_basic():
    levels = np.array([[[0, 1, 2, 1, 0, 3, 0]]])
    conf = np.array([[[0.95, 0.90, 0.60, 0.85, 0.55, 0.92, 0.98]]])
    has_span = np.array([[[False, True, True, False, False, True, False]]])

    ab = ensemble.apply_abstention(levels, conf, has_span, tau=0.75, require_span=True)
    # Cell 0: level 0, conf 0.95 -> kept
    # Cell 1: level 1, conf 0.90, span True -> kept
    # Cell 2: level 2, conf 0.60 < 0.75 -> abstained (low conf)
    # Cell 3: level 1, conf 0.85, span False -> abstained (no span)
    # Cell 4: level 0, conf 0.55 < 0.75 -> abstained (low conf)
    # Cell 5: level 3, conf 0.92, span True -> kept
    # Cell 6: level 0, conf 0.98 -> kept
    assert ab["abstained"][0, 0].tolist() == [False, False, True, True, True, False, False]
    assert ab["cond_no_span"][0, 0].tolist() == [False, False, False, True, False, False, False]
    # Conservative fallback downgrades abstained positive cells (2 and 3) to 0, never forces cell 4 to Basic!
    assert ab["conservative_levels"][0, 0].tolist() == [0, 1, 0, 0, 0, 3, 0]


def test_oof_stack_and_tau_selection_are_monotone_and_leak_free():
    rng = np.random.default_rng(7)
    n_docs = 40
    labels = np.zeros((n_docs, len(GROUPS)), dtype=int)
    labels[:14, 0] = 1
    labels[14:22, 0] = 2
    labels[:12, 1] = 1
    groups = np.array([f"g{i}" for i in range(n_docs)])
    splits = repeated_folds(labels, groups, 4, [11, 23])

    # Member A is noisy; Member B is strong and has spans on true positives.
    lvl_a = np.clip(labels + rng.integers(-1, 2, size=labels.shape), 0, 3)[None, :, :]
    lvl_b = labels.copy()[None, :, :]
    lvl_b[0, 0, 0] = 0  # one error
    member_data = {
        "m_a": {"levels": lvl_a, "confidence": np.full_like(lvl_a, 0.7, dtype=float),
                "has_span": (lvl_a > 0)},
        "m_b": {"levels": lvl_b, "confidence": np.where(lvl_b == labels[None], 0.92, 0.55),
                "has_span": (lvl_b > 0)},
    }
    stacked = ensemble.oof_stack(["m_a", "m_b"], member_data, labels, splits, C=1.0, min_support=3)
    assert stacked["levels"].shape == (2, n_docs, len(GROUPS))
    assert np.allclose(stacked["proba"].sum(axis=-1), 1.0)
    assert (stacked["levels"][0] == labels).mean() > 0.92

    cal = calibration.oof_calibrate(stacked["confidence"], labels, stacked["levels"], splits)
    sel = ensemble.select_tau_oof(
        labels, stacked["levels"], cal["calibrated"], stacked["has_span"], splits,
        taus=[0.5, 0.65, 0.8, 0.9], target_accuracy=0.95, min_coverage=0.6, require_span=True,
    )
    assert sel["oof_selective"]["coverage"] >= 0.6
    assert len(sel["curve"]) == 4


def test_error_analysis_detects_severe_and_shortcut_errors():
    lex = tier0.Lexicon.load("data/dictionary/cv-lexicon-v1.yaml")
    text = "SKILLS\nPython, ChatGPT, Machine Learning\nEXPERIENCE\nManaged office calendar."
    rec = {
        "id": "doc-shortcut",
        "text": text,
        "languages": {"primary": "en"},
        "sections": [
            {"start": 0, "end": 41, "label": "SKILLS"},
            {"start": 42, "end": len(text), "label": "EXPERIENCE"},
        ],
        "gold": {g: {"level": 0, "spans": []} for g in GROUPS},
    }
    dev = DevSet("toy", "sha", [rec], np.zeros((1, len(GROUPS)), dtype=int), np.array(["g0"]), np.array(["train"]))
    # Predict TOOLS=2 on a CV that only lists ChatGPT in SKILLS -> both severe (>=2), false high (0->2), and shortcut!
    pred = np.zeros((1, 1, len(GROUPS)), dtype=int)
    pred[0, 0, GROUPS.index("TOOLS")] = 2
    conf = np.full((1, 1, len(GROUPS)), 0.88)
    t0_an = [tier0.analyse(rec, lex)]

    rep = error_analysis.analyze_model(dev, pred, conf, t0_an)
    c = rep["counts_per_repeat"]
    assert c["severe_gap_ge2"] == pytest.approx(1.0)
    assert c["false_high_0_to_23"] == pytest.approx(1.0)
    assert c["shortcut_keyword_list"] == pytest.approx(1.0)
    assert len(rep["cases"]["shortcut_keyword_list"]) == 1
