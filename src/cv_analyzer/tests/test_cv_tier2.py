import json

import numpy as np
import pytest

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")

from cv_analyzer.research import tier2  # noqa: E402
from cv_analyzer.research.dataset import GROUPS  # noqa: E402
from cv_analyzer.research.eval.data import DevSet  # noqa: E402
from cv_analyzer.research.tier1 import clip_rare  # noqa: E402

DATA, APPLICATION = GROUPS.index("DATA"), GROUPS.index("APPLICATION")


class Tokenizer:
    """Word-level stand-in for a Hugging Face tokenizer: one id per word, SentencePiece-style tokens."""
    cls_token_id, pad_token_id, sep_token_id = 0, 1, 2

    def __init__(self):
        self.vocab = {}

    def __call__(self, text, add_special_tokens=False, verbose=False):
        return {"input_ids": [self.vocab.setdefault(w, 3 + len(self.vocab) % 60) for w in text.split()]}

    def convert_ids_to_tokens(self, ids):
        words = {i: w for w, i in self.vocab.items()}
        return [f"▁{words.get(i, '?')}" for i in ids]


def tiny_encoder(max_length=12, name="tiny"):
    config = transformers.RobertaConfig(vocab_size=64, hidden_size=16, num_hidden_layers=1, num_attention_heads=2,
                                        intermediate_size=32, max_position_embeddings=max_length + 2, pad_token_id=1,
                                        hidden_dropout_prob=0.0, attention_probs_dropout_prob=0.0)
    builds = []

    def build():
        builds.append(1)
        torch.manual_seed(0)
        return transformers.RobertaModel(config, add_pooling_layer=False)

    encoder = tier2.Encoder(name, {"max_length": max_length}, Tokenizer(), build)
    encoder.builds = builds
    return encoder


def toy_dev(n=36):
    """CVs whose DATA level is 1 when they mention 'pandas' and APPLICATION 1 when they mention 'chatbot'."""
    rng = np.random.default_rng(0)
    records, labels = [], np.zeros((n, len(GROUPS)), dtype=int)
    filler = ["team", "project", "office", "client", "report", "meeting"]
    for i in range(n):
        words = list(rng.choice(filler, 5))
        if i % 3 == 0:
            words.insert(2, "pandas")
            labels[i, DATA] = 1
        if i % 4 == 0:
            words.append("chatbot")
            labels[i, APPLICATION] = 1
        header, body = "HEADER name", " ".join(words)
        text = f"{header}\n{body}"
        records.append({"id": f"cv-{i:03d}", "text": text,
                        "sections": [{"start": 0, "end": len(header), "label": "HEADER"},
                                     {"start": len(header) + 1, "end": len(text), "label": "SUMMARY"}]})
    return DevSet("toy", "sha", records, labels, np.array([f"g{i}" for i in range(n)]), np.array(["train"] * n))


def config(variants, epochs=60):
    return {
        "evaluation": {"folds": 3, "seeds": [11], "bootstrap": 20, "bootstrap_seed": 1,
                       "learnable_groups": ["DATA", "APPLICATION"], "reference": "tier0"},
        "tier0": {"lexicon": "data/dictionary/cv-lexicon-v1.yaml"},
        "tier2": {"encoders": {"tiny": {"max_length": 12}},
                  "training": {"lr": 1e-3, "head_lr": 1e-2, "weight_decay": 0.0, "warmup": 0.0, "epochs": epochs,
                               "patience": epochs, "stop_folds": 4, "batch_size": 4, "max_tokens": 1000, "max_windows": 4,
                               "dropout": 0.0, "grad_clip": 1.0, "min_support": 2},
                  "variants": variants, "table_3_5": [n for n, v in variants.items() if "label" in v]},
        "explain": {"variant": "tiny-coral", "steps": 16, "max_steps": 256, "top_words": 3},
    }


def test_windows_follow_sections_and_truncate():
    encoder = tiny_encoder(max_length=6)
    record = {"text": "a b c d e f g\nh i", "sections": [{"start": 0, "end": 13}, {"start": 14, "end": 17}]}
    docs, stats = tier2.document_windows([record], encoder, "sections", max_windows=8)
    bodies = [len(w) - 2 for w in docs[0]]
    assert bodies == [4, 3, 2] and all(w[0] == 0 and w[-1] == 2 for w in docs[0])
    head, _ = tier2.document_windows([record], encoder, "head", max_windows=8)
    assert len(head[0]) == 1 and len(head[0][0]) == 6
    whole, _ = tier2.document_windows([record], encoder, "windows", max_windows=8)
    assert [len(w) - 2 for w in whole[0]] == [4, 4, 1]
    capped, stats = tier2.document_windows([record], encoder, "sections", max_windows=2)
    assert len(capped[0]) == 2 and stats["truncated_documents"] == 1


def test_coral_head_is_monotone_and_fixes_rare_thresholds():
    Y = np.zeros((20, len(GROUPS)), dtype=int)
    Y[:8, DATA], Y[8:10, DATA], Y[10, DATA] = 1, 2, 3
    head = tier2.Head("coral", Y, min_support=2, weighted=True)
    assert head.learned[DATA].tolist() == [True, True, False]
    assert not head.learned[GROUPS.index("ETHICS")].any()
    assert head.share[DATA, 2] == pytest.approx(1 / 20)
    # Balanced weights: 11 positives and 9 negatives at the first DATA threshold.
    assert head.weights[1, DATA, 0] == pytest.approx(20 / 22) and head.weights[0, DATA, 0] == pytest.approx(20 / 18)
    logits = np.zeros((1, len(GROUPS), 3))
    logits[0, DATA] = [-1.0, 2.0, 5.0]
    proba = head.proba(logits)
    assert np.allclose(proba.sum(axis=2), 1) and (proba >= 0).all()
    level, confidence = head.predict(logits)
    assert level[0, DATA] == 0 and confidence[0, DATA] == pytest.approx(1 - 1 / (1 + np.exp(1)))
    logits[0, DATA] = [3.0, 3.0, 5.0]
    assert head.predict(logits)[0][0, DATA] == 2


def test_softmax_head_merges_rare_levels_like_tier1():
    Y = np.zeros((20, len(GROUPS)), dtype=int)
    Y[:6, DATA], Y[6, DATA], Y[7, DATA] = 1, 2, 3
    head = tier2.Head("softmax", Y, min_support=3, weighted=True)
    assert head.targets(Y)[:, DATA].tolist() == clip_rare(Y[:, DATA], 3).tolist()
    assert head.learned[DATA].tolist() == [True, True, False, False]
    assert head.weights[DATA, :2] == pytest.approx([20 / (2 * 12), 20 / (2 * 8)])
    proba = head.proba(np.random.default_rng(0).normal(size=(3, len(GROUPS), 4)))
    assert np.allclose(proba.sum(axis=2), 1) and (proba[:, DATA, 2:] == 0).all()
    assert (head.predict(np.zeros((1, len(GROUPS), 4)))[0][0, GROUPS.index("ETHICS")] == 0)


@pytest.mark.parametrize("kind", ["coral", "softmax"])
def test_outputs_start_at_the_training_prior(kind):
    Y = np.zeros((40, len(GROUPS)), dtype=int)
    Y[:12, DATA], Y[12:16, DATA] = 1, 2
    head = tier2.Head(kind, Y, min_support=3, weighted=True)
    model = tier2.Model(tiny_encoder().build(), kind, 0.0).start_at(head.prior)
    with torch.no_grad():
        (model.shared if kind == "coral" else model.linear).weight.zero_()
        ids, mask, owner = tier2.collate([[[0, 5, 2]]], 1, "cpu")
        logits = model(ids, mask, owner, 1).numpy()
    expected = [24 / 40, 12 / 40, 4 / 40, 0.0]
    assert head.proba(logits)[0, DATA] == pytest.approx(expected, abs=1e-6)
    assert head.predict(logits)[0][0, DATA] == 0


def test_loss_ignores_fixed_thresholds():
    Y = np.zeros((10, len(GROUPS)), dtype=int)
    Y[:5, DATA] = 1
    head = tier2.Head("coral", Y, min_support=2, weighted=False).tensors("cpu")
    logits = torch.zeros(10, len(GROUPS), 3)
    expected = float(torch.nn.functional.binary_cross_entropy_with_logits(torch.tensor(0.0), torch.tensor(1.0)))
    assert float(head.loss(logits, torch.tensor(Y))) == pytest.approx(expected)
    logits[:, GROUPS.index("ETHICS")] = 50.0
    assert float(head.loss(logits, torch.tensor(Y))) == pytest.approx(expected)


def test_fine_tuning_learns_and_repeats_exactly():
    dev = toy_dev()
    encoder = tiny_encoder()
    docs, _ = tier2.document_windows(dev.records, encoder, "sections", 4)
    cfg = tier2.variant_config(config({"tiny-coral": {"encoder": "tiny"}}), "tiny-coral")
    everything = np.arange(len(dev.records))
    first = tier2.run_task(encoder, docs, dev, everything, everything, cfg, 7, torch.device("cpu"))
    second = tier2.run_task(encoder, docs, dev, everything, everything, cfg, 7, torch.device("cpu"))
    assert first["levels"] == second["levels"] and first["confidence"] == second["confidence"]
    predicted = np.array(first["levels"])
    majority = (dev.labels[:, DATA] == 0).mean()
    assert (predicted[:, DATA] == dev.labels[:, DATA]).mean() >= majority + 0.1
    assert min(first["stop_loss"]) < first["stop_loss"][0] - 0.1
    assert first["fit"] + first["stop"] == len(dev.records) and len(first["stop_loss"]) == first["epochs"]


def test_micro_batches_respect_the_token_budget_and_keep_the_gradient():
    docs = [[[0] * 10] * 2, [[0] * 4], [[0] * 10] * 3, [[0] * 30]]
    parts = tier2.micro_batches(np.arange(4), docs, max_tokens=40)
    assert [p.tolist() for p in parts] == [[0, 1], [2], [3]]
    dev = toy_dev()
    encoder = tiny_encoder()
    windows, _ = tier2.document_windows(dev.records, encoder, "sections", 4)
    everything = np.arange(len(dev.records))
    outputs = []
    for budget in (1000, 30):
        cfg = tier2.variant_config(config({"tiny-coral": {"encoder": "tiny"}}, epochs=3), "tiny-coral")
        cfg["max_tokens"] = budget
        outputs.append(tier2.run_task(encoder, windows, dev, everything, everything, cfg, 7, torch.device("cpu")))
    assert np.allclose(outputs[0]["confidence"], outputs[1]["confidence"], atol=1e-4)


def test_run_evaluates_every_variant_once_per_fold_and_resumes(tmp_path):
    dev = toy_dev()
    encoder = tiny_encoder()
    cfg = config({"tiny-coral": {"encoder": "tiny", "label": "Tiny + CORAL"},
                  "tiny-softmax": {"encoder": "tiny", "head": "softmax", "text": "head", "label": "Tiny + softmax"},
                  "tiny-half": {"encoder": "tiny", "train_fraction": 0.5}}, epochs=3)
    cfg["tier2"]["learning_curve"] = ["tiny-half", "tiny-coral"]
    loaded = []

    def loader(name, spec):
        loaded.append(name)
        return encoder

    result, raw = tier2.run(cfg, dev, tmp_path, torch.device("cpu"), loader=loader, log=lambda *a, **k: None)
    assert loaded == ["tiny"] and len(encoder.builds) == 9
    assert list(result["models"]) == ["tier0", "tiny-coral", "tiny-softmax", "tiny-half"]
    for name in ("tiny-coral", "tiny-softmax", "tiny-half"):
        seen = []
        for path in sorted((tmp_path / "folds" / name).glob("*.json")):
            seen += json.loads(path.read_text())["ids"]
        assert sorted(seen) == dev.ids
    assert result["training"]["tiny-half"]["tasks"][0]["fit"] + result["training"]["tiny-half"]["tasks"][0]["stop"] < 20
    assert raw["explanations"] and {e["group"] for e in raw["explanations"]} <= {"DATA", "APPLICATION"}
    for e in raw["explanations"]:
        assert e["complete"] == (abs(e["completeness_gap"]) <= 0.05 * abs(e["difference"]) + 1e-3)
        assert e["complete"] or e["steps"] == 256
    assert set(result["learning_curve"]) == {"tiny-half", "tiny-coral"}
    assert "Tiny + CORAL" in tier2.table_3_5(result, cfg)
    assert "## Learning curve" in tier2.details(result, cfg)

    again, _ = tier2.run(cfg, dev, tmp_path, torch.device("cpu"), loader=loader, log=lambda *a, **k: None)
    assert len(encoder.builds) == 9
    assert again["models"]["tiny-coral"]["metrics"] == result["models"]["tiny-coral"]["metrics"]
    assert again["folds_sha256"] == result["folds_sha256"]


def test_head_keeps_what_the_silver_labels_taught():
    silver, gold = np.zeros((40, len(GROUPS)), dtype=int), np.zeros((20, len(GROUPS)), dtype=int)
    silver[:10, DATA], silver[10:15, DATA], gold[:8, DATA] = 1, 2, 1
    before = tier2.Head("coral", silver, min_support=3, weighted=True)
    head = tier2.Head("coral", gold, min_support=3, weighted=True, pretrained=before)
    assert head.learned[DATA].tolist() == [True, False, False]
    assert head.predicted[DATA].tolist() == [True, True, False]
    logits = np.full((1, len(GROUPS), 3), 4.0)
    assert head.predict(logits)[0][0, DATA] == 2
    assert tier2.Head("coral", gold, min_support=3, weighted=True).predict(logits)[0][0, DATA] == 1


def test_silver_pretraining_runs_once_per_seed_and_resumes(tmp_path):
    dev, silver = toy_dev(), toy_dev(48)
    path = tmp_path / "silver.jsonl"
    path.write_text("".join(json.dumps({**r, "levels": dict(zip(GROUPS, row.tolist()))}) + "\n"
                            for r, row in zip(silver.records, silver.labels)), encoding="utf-8")
    encoder = tiny_encoder()
    cfg = config({"both": {"encoder": "tiny", "silver": 48, "label": "Silver + gold"},
                  "silver-only": {"encoder": "tiny", "silver": 48, "gold": False}}, epochs=3)
    cfg["tier2"]["silver"] = {"path": str(path), "sha256": tier2.file_sha256(path)}
    cfg["tier2"]["pretraining"] = {"epochs": 40, "patience": 40}
    cfg["tier2"]["encoders"]["tiny"].update(checkpoint="toy", revision="0")
    cfg["explain"] = None

    def run():
        return tier2.run(cfg, dev, tmp_path / "run", torch.device("cpu"), loader=lambda *a: encoder,
                         log=lambda *a, **k: None)

    result, raw = run()
    assert len(encoder.builds) == 2 * (1 + 3)
    assert [len(result["training"][n]["pretraining"]) for n in ("both", "silver-only")] == [1, 1]
    assert result["training"]["silver-only"]["tasks"][0]["fit"] == 0
    levels = raw["models"]["silver-only"]["levels"][0]
    assert (levels[:, DATA] == dev.labels[:, DATA]).mean() > (dev.labels[:, DATA] == 0).mean()
    assert "## Pre-training on silver labels" in tier2.details(result, cfg)
    assert "silver labels" in tier2.model_card(result, cfg, {"device": "cpu", "libraries": {}})
    again, _ = run()
    assert len(encoder.builds) == 8 and again["models"] == result["models"]

    cfg["tier2"]["silver"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="does not match the hash"):
        run()


def test_integrated_gradients_are_complete():
    dev = toy_dev()
    encoder = tiny_encoder()
    docs, _ = tier2.document_windows(dev.records, encoder, "sections", 4)
    torch.manual_seed(0)
    model = tier2.Model(encoder.build(), "coral", 0.0)
    head = tier2.Head("coral", dev.labels, 2, True).tensors("cpu")
    attributions, difference, gap = tier2.integrated_gradients(model, head, docs[0], DATA, encoder.special, 128, "cpu")
    assert attributions.shape == (len(docs[0]), max(len(w) for w in docs[0]))
    assert attributions[:, 0].tolist() == [0.0] * len(docs[0])
    assert abs(gap) <= 0.02 * abs(difference) + 1e-4


def test_words_join_bpe_pieces():
    assert tier2.merge_words(["học_máy", "Py@@", "th@@", "on", "tốt"], [1, 2, 3, 4, 5]) == [
        ("học máy", 1), ("Python", 9), ("tốt", 5)]
    assert tier2.merge_words(["▁Py", "thon", "▁data"], [1, 2, 3]) == [("Python", 3), ("data", 3)]
