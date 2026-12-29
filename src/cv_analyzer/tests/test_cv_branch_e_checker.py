import json

import numpy as np
import pytest
import yaml

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")

from cv_analyzer.annotation.framework import from_seed  # noqa: E402
from cv_analyzer.research import branch_e_checker as bc  # noqa: E402
from cv_analyzer.research import tier0, tier2  # noqa: E402
from cv_analyzer.research.baselines import REPO  # noqa: E402
from cv_analyzer.research.dataset import GROUPS  # noqa: E402
from cv_analyzer.research.eval.data import DevSet  # noqa: E402
from cv_analyzer.research.eval.folds import repeated_folds  # noqa: E402
from cv_analyzer.research.indicators import CandidateSpan  # noqa: E402

DATA, FOUNDATION = GROUPS.index("DATA"), GROUPS.index("FOUNDATION")
CPU = torch.device("cpu")
CONFIG = REPO / "src/cv_analyzer/research/configs/branch-e-checker-cvds-v2.yaml"


class Tokenizer:
    """One id per word; stands in for the tokenizers of both model types."""
    cls_token_id = bos_token_id = 0
    pad_token_id = 1
    sep_token_id = eos_token_id = 2

    def __init__(self):
        self.vocab = {}

    def encode(self, text, add_special_tokens=False):
        return [self.vocab.setdefault(w, 3 + len(self.vocab)) for w in text.split()]

    def __call__(self, text, add_special_tokens=False, verbose=False):
        return {"input_ids": self.encode(text)}

    def apply_chat_template(self, messages, **_):
        return self.encode(messages[0]["content"])


def granite(vocabulary=400, causal=False):
    config = transformers.GraniteConfig(vocab_size=vocabulary, hidden_size=16, num_hidden_layers=1, num_attention_heads=2,
                                        num_key_value_heads=2, intermediate_size=32, pad_token_id=1, bos_token_id=0, eos_token_id=2)
    return (transformers.GraniteForCausalLM if causal else transformers.GraniteModel)(config).eval()


def encoder(kind):
    if kind == "llm":
        return bc.Decoder("llm", {"max_length": 40}, Tokenizer(), granite)
    config = transformers.RobertaConfig(vocab_size=400, hidden_size=16, num_hidden_layers=1, num_attention_heads=2,
                                        intermediate_size=32, max_position_embeddings=42, pad_token_id=1,
                                        hidden_dropout_prob=0.0, attention_probs_dropout_prob=0.0)
    return tier2.Encoder("xlmr", {"max_length": 40}, Tokenizer(), lambda: transformers.RobertaModel(config, add_pooling_layer=False))


def span(text, words):
    start = text.index(words)
    return CandidateSpan(start, start + len(words), words, "EXPERIENCE", "bio")


def toy(n=36):
    """Each CV has two passages. DATA is 1 where a passage says 'cleaned', although both CV types mention 'data'."""
    records, labels, found = [], np.zeros((n, len(GROUPS)), dtype=int), []
    for i in range(n):
        good = i % 2 == 0
        passage = "cleaned data" if good else "likes data"
        text = f"WORK\nteam {passage} office report meeting"
        gold = {}
        if good:
            labels[i, DATA] = 1
            s = span(text, passage)
            gold = {"DATA": {"spans": [{"start": s.start, "end": s.end, "indicator": "DATA.1.1"}]}}
        records.append({"id": f"cv-{i:03d}", "text": text, "gold": gold,
                        "sections": [{"start": 0, "body_start": 5, "end": len(text), "heading": "WORK", "label": "EXPERIENCE"}]})
        found.append([span(text, passage), span(text, "report meeting")])
    return DevSet("toy", "sha", records, labels, np.arange(n), np.array(["train"] * n)), found


def silver(n=28):
    result = []
    for i in range(n):
        good = i % 2 == 0
        text = "cleaned data for a small team" if good else "likes long meetings and reports"
        evidence = {"DATA": [{"start": 0, "end": 12, "indicator": "DATA.1.1"}]} if good else {}
        result.append({"id": f"s{i}", "text": text, "sections": [], "language": "en", "evidence": evidence,
                       "levels": {g: int(good and g == "DATA") for g in GROUPS}})
    return result


def config():
    training = {"lr": 5e-3, "epochs": 25, "patience": 25, "max_tokens": 4096}
    model = {"max_length": 40, "training": training, "pretraining": {"epochs": 1, "patience": 1}}
    return {"context_chars": 300, "chosen_llm": "toy", "llm_candidates": {"toy": {}}, "models": {"xlmr": model, "llm": model},
            "evaluation": {"folds": 3}, "timing_passages": 16,
            "versions": {"check-xlmr": {"model": "xlmr", "trained": True, "silver": True},
                         "check-xlmr-gold": {"model": "xlmr", "trained": True, "silver": False},
                         "check-llm": {"model": "llm", "trained": True, "silver": True}},
            "training": {"head_lr": 1e-2, "weight_decay": 0.0, "warmup": 0.0, "batch_size": 8, "stop_folds": 4, "dropout": 0.0,
                         "grad_clip": 1.0, "min_support": 3}}


@pytest.fixture(scope="module")
def lexicon():
    return tier0.Lexicon.load(REPO / "data/dictionary/cv-lexicon-v1.yaml")


def test_labels_need_half_of_the_shorter_text_and_take_the_highest_level():
    spans = [CandidateSpan(0, 20, "", "", "bio"), CandidateSpan(18, 40, "", "", "bio"), CandidateSpan(50, 60, "", "", "bio")]
    evidence = {"DATA": [{"start": 0, "end": 20, "indicator": "DATA.1.2"}, {"start": 5, "end": 15, "indicator": "DATA.2.1"}]}
    levels = {g: 2 * (g == "DATA") for g in GROUPS}
    assert bc.passage_labels(spans, evidence, levels, complete=True)[:, DATA].tolist() == [2, 0, 0]
    open_labels = bc.passage_labels(spans, evidence, levels, complete=False)
    assert open_labels[:, DATA].tolist() == [2, bc.IGNORED, bc.IGNORED]
    assert open_labels[:, FOUNDATION].tolist() == [0, 0, 0]


def test_the_text_stays_inside_the_section_and_the_context():
    text = "SKILLS\nPython\nWORK\nbuilt a churn model for sales"
    start = text.index("WORK")
    record = {"text": text, "sections": [{"start": 0, "body_start": 7, "end": start, "heading": "SKILLS"},
                                         {"start": start, "body_start": start + 5, "end": len(text), "heading": "WORK"}]}
    assert bc.render(record, span(text, "churn model"), 300) == "WORK\nbuilt a <<churn model>> for sales"
    assert bc.render(record, span(text, "churn model"), 2) == "WORK\na <<churn model>> f"


def test_ignored_cells_do_not_change_the_loss():
    labels = np.array([[1] * 7] * 4 + [[0] * 7] * 4)
    head = bc.PassageHead(labels, 3, CPU)
    logits = torch.randn(8, 7, 3)
    partly = torch.tensor(labels)
    partly[0] = bc.IGNORED
    changed = logits.clone()
    changed[0] += 5
    assert torch.equal(head.loss(logits, partly), head.loss(changed, partly))
    assert head.predicted[:, 0].all() and not head.predicted[:, 1:].any()
    assert (head.at_least(logits.numpy())[:, :, 1:] == 0).all()


def test_a_cv_gets_the_highest_level_that_one_passage_reaches():
    at_least = np.zeros((3, 7, 3))
    at_least[0, DATA], at_least[1, DATA], at_least[2, DATA] = [0.9, 0.4, 0.1], [0.8, 0.6, 0.2], [0.45, 0.1, 0.0]
    levels, confidence = bc.cv_levels(at_least, np.array([0, 0, 2]), 4)
    assert levels[:, DATA].tolist() == [2, 0, 0, 0] and levels.sum() == 2
    assert confidence[0, DATA] == pytest.approx(0.4) and confidence[2, DATA] == pytest.approx(0.55)
    spans = [CandidateSpan(0, 5, "", "", "bio"), CandidateSpan(6, 9, "", "", "bio")]
    assert bc.evidence_of(spans, at_least[:2], levels[0]) == {"DATA": [{"start": 6, "end": 9}]}


def test_the_decoder_reads_its_last_token_and_not_the_padding():
    model = bc.build_model(encoder("llm"), 0.0, CPU).eval()
    short, long = [[0, 5, 6, 2]], [[0, 5, 6, 7, 8, 9, 2]]
    alone = tier2.predict_logits(model, [short], np.array([0]), 999, 1, CPU)
    padded = tier2.predict_logits(model, [short, long], np.array([0, 1]), 999, 1, CPU)
    assert torch.allclose(alone[0], padded[0], atol=1e-5)


@pytest.mark.parametrize("name", ["check-xlmr", "check-xlmr-gold", "check-llm"])
def test_a_checker_learns_the_toy_signal_and_resumes(tmp_path, lexicon, name):
    dev, found = toy()
    splits = repeated_folds(dev.labels, dev.groups, 3, [11])
    (tmp_path / "folds").mkdir()
    arguments = (config(), dev, tmp_path, name, CPU, [found], splits, [11], silver(), lexicon)
    outcomes, _ = bc.run_checker(*arguments, loader=lambda n, s: encoder(n), log=lambda *a, **k: None)
    levels, _, evidence = bc.assemble(dev, [found], splits, outcomes)
    assert (levels[0] == dev.labels).mean() > 0.97
    assert evidence[0][0]["DATA"][0] == {"start": found[0][0].start, "end": found[0][0].end}

    def refuse(*_):
        raise AssertionError("a finished run must not build a model")

    finished = encoder(name.split("-")[1])
    finished.build = refuse
    again, _ = bc.run_checker(*arguments, loader=lambda n, s: finished, log=lambda *a, **k: None)
    assert again == outcomes


def test_training_never_sees_the_held_out_cvs(tmp_path, lexicon, monkeypatch):
    dev, found = toy()
    splits = repeated_folds(dev.labels, dev.groups, 3, [11])
    (tmp_path / "folds").mkdir()
    seen = []

    def spy(model, head, docs, targets, fit, stop, *_):
        seen.append(set(np.concatenate([fit, stop]) // 2))
        return {"epochs": 1, "best_epoch": 1, "stop_loss": []}

    monkeypatch.setattr(tier2, "fine_tune", spy)
    bc.run_checker(config(), dev, tmp_path, "check-xlmr-gold", CPU, [found], splits, [11], [], lexicon,
                   loader=lambda n, s: encoder(n), log=lambda *a, **k: None)
    assert [s & set(test) for s, (_, test) in zip(seen, splits[0])] == [set()] * 3
    assert [s | set(test) for s, (_, test) in zip(seen, splits[0])] == [set(range(36))] * 3


def test_passages_of_another_split_are_refused():
    dev, found = toy()
    splits = repeated_folds(dev.labels, dev.groups, 3, [11])
    test = splits[0][0][1]
    out = {"repeat": 0, "fold": 0, "ids": [dev.ids[i] for i in test], "owner": [dev.ids[test[0]]], "at_least": [np.zeros((7, 3)).tolist()]}
    with pytest.raises(ValueError):
        bc.assemble(dev, [found], splits, [out])


def test_the_untrained_model_answers_through_the_digits():
    framework = from_seed(REPO / "data/frameworks/cv-v1.yaml")
    question = bc.prompt(framework["groups"][0], "WORK\n<<Trained a model>>")
    assert "<<Trained a model>>" in question and framework["groups"][0]["indicators"][0]["text_en"] in question
    torch.manual_seed(0)
    model, tokenizer = granite(2000, causal=True), Tokenizer()
    texts = ["one short text", "a second text that is a good deal longer than the first"]
    together = bc.untrained_probabilities(model, tokenizer, framework, texts, 14, log=lambda *a, **k: None)
    alone = bc.untrained_probabilities(model, tokenizer, framework, texts[:1], 1, log=lambda *a, **k: None)
    assert together.shape == (2, 7, 3) and (np.diff(together, axis=2) <= 0).all() and (together < 1).all()
    assert np.allclose(together[0], alone[0], atol=1e-4)


def test_timing_projects_from_a_small_sample(lexicon):
    result = bc.timing(config(), silver(), lexicon, 70, CPU, loader=lambda n, s: encoder(n))
    assert result["gold_passages"] == 70 and result["hours_per_seed_at_most"] >= 0


def test_the_llm_must_be_chosen_first():
    settings = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    with pytest.raises(ValueError):
        bc.model_spec({**settings, "chosen_llm": None}, "llm")
    assert bc.model_spec({**settings, "chosen_llm": "granite"}, "llm")["checkpoint"] == "ibm-granite/granite-4.1-8b"


def decision(missed_by, false_by=None):
    """Runs that miss the first k evidence cells of 100 and claim evidence in the first f empty ones."""
    labels = np.zeros((200, len(GROUPS)), dtype=int)
    labels[:100, DATA] = 1
    records = [{"id": str(i), "provenance": {"primary_keyword": "QA" if i % 2 else "Data Science"}} for i in range(200)]
    dev = DevSet("toy", "sha", records, labels, np.arange(200), np.array(["train"] * 200))
    runs = {}
    for name, k in missed_by.items():
        levels = labels.copy()
        levels[:k, DATA] = 0
        levels[100:100 + (false_by or {}).get(name, 0), DATA] = 1
        runs[name] = levels[None]
    settings = {"evaluation": {"learnable_groups": ["DATA"], "bootstrap": 200, "bootstrap_seed": 1},
                "families": {"software": ["QA"]}, "criteria": {"max_missed": {"software": 0.29}, "tier3_margin": -0.05}}
    return bc.decide(dev, runs, settings)


BASE = {"tier0": 40, "tier3": 5, "e-current": 40}


def test_xlmr_wins_unless_the_llm_is_clearly_better():
    assert decision({**BASE, "check-xlmr": 10, "check-llm": 9})["chosen"] == "check-xlmr"
    assert decision({**BASE, "check-xlmr": 20, "check-llm": 2})["chosen"] == "check-llm"


def test_a_candidate_must_meet_every_criterion():
    result = decision({**BASE, "check-xlmr": 38, "check-llm": 10}, {"check-llm": 3})
    assert result["chosen"] == "e-current"
    assert not result["versions"]["check-xlmr"]["criteria"]["1 above e-current"]
    assert [c for c, ok in result["versions"]["check-llm"]["criteria"].items() if not ok] == ["4 false evidence"]


def test_the_comparison_with_tier3_does_not_decide():
    result = decision({**BASE, "tier3": 0, "check-xlmr": 20, "check-llm": 38})
    assert result["chosen"] == "check-xlmr" and result["versions"]["check-xlmr"]["against_tier3"] == "gap reported"
    assert decision({**BASE, "tier3": 25, "check-xlmr": 2, "check-llm": 38})["versions"]["check-xlmr"]["against_tier3"] == "better"
    assert "Branch E becomes: **check-xlmr**" in bc.render_decision(result)


def test_tier1_trains_on_the_silver_cvs_and_predicts_only_the_development_cvs(monkeypatch):
    dev, _ = toy()
    dev.groups = dev.groups.astype(str)
    splits = repeated_folds(dev.labels, dev.groups, 3, [11])

    def fake(texts, labels, groups, extended, settings, learnable, seeds, jobs):
        for (train, test), (more, same) in zip(splits[0], extended[0]):
            assert np.array_equal(test, same) and set(more) - set(train) == set(range(36, 64))
        assert len(texts) == len(labels) == len(set(groups)) == 64
        return {"logreg-cumulative": {"levels": labels[None], "confidence": np.ones((1, *labels.shape))}}

    monkeypatch.setattr(bc.baselines, "run_tier1", fake)
    settings = {"tier1": {"models": ["logreg"], "encodings": ["cumulative"]}, "evaluation": {"learnable_groups": ["DATA"]}}
    levels, _ = bc.run_tier1(settings, dev, splits, [11], silver(), 1)
    assert np.array_equal(levels[0], dev.labels)


def test_a_run_is_written_in_the_format_the_comparison_reads(tmp_path):
    dev, found = toy()
    levels = dev.labels[None]
    evidence = [[{"DATA": [{"start": 0, "end": 4}]} if row[DATA] else {} for row in dev.labels]]
    bc.write_run(tmp_path, dev, "check-xlmr", [11], levels, np.ones(levels.shape), evidence, {"version": "check-xlmr"})
    (tmp_path / "config.yaml").write_text("{}", encoding="utf-8")
    (tmp_path / "environment.json").write_text("{}", encoding="utf-8")
    stored = bc.compare.load_run(tmp_path)
    assert np.array_equal(bc.compare.arrays(stored, "check-xlmr", dev.ids)[0], levels)
    assert json.loads((tmp_path / "predictions.jsonl").read_text(encoding="utf-8").splitlines()[0])["spans"]
