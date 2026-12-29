"""Export, packaging and serving of Branch E with tiny random models."""
from pathlib import Path

import numpy as np
import pytest
import yaml

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")

from tokenizers import Tokenizer, models, pre_tokenizers  # noqa: E402

from cv_analyzer.bundle import BundleError, sha256_file, verify_bundle  # noqa: E402
from cv_analyzer.preprocessing import PREPROCESSING_VERSION  # noqa: E402
from cv_analyzer.research import export_branch_e, indicators, tier2  # noqa: E402
from cv_analyzer.research.dataset import GROUPS  # noqa: E402
from cv_analyzer.research.eval.data import DevSet  # noqa: E402
from cv_analyzer.research.package_bundle import add_branch_e, branch_e_decides, package_bundle  # noqa: E402
from cv_analyzer.serving import analyse, bundles  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
DATA = GROUPS.index("DATA")
EVIDENCE = "Built data pipeline cleaning missing values with pandas and SQL"
OTHER = "Worked on office reports and meetings with clients every week"


def record(i: int) -> dict:
    positive = i % 2 == 0
    text = f"EXPERIENCE\n{OTHER}\n{EVIDENCE if positive else 'Answered the phone and planned travel for the team'}\n"
    start = text.find(EVIDENCE)
    spans = [{"start": start, "end": start + len(EVIDENCE), "section": "EXPERIENCE",
              "indicator": "DATA.1.1" if i % 4 else "DATA.1.2"}] if positive else []
    return {"id": f"cv-{i}", "text": text, "sections": [{"start": 0, "end": len(text), "label": "EXPERIENCE"}],
            "gold": {g: {"level": int(positive and g == "DATA"), "spans": spans if g == "DATA" else []} for g in GROUPS}}


@pytest.fixture(scope="module")
def dev():
    records = [record(i) for i in range(16)]
    labels = np.zeros((16, len(GROUPS)), dtype=int)
    labels[::2, DATA] = 1
    return DevSet("toy", "0" * 64, records, labels, np.array([r["id"] for r in records]), np.array(["train"] * 16))


@pytest.fixture(scope="module")
def export_dir(dev, tmp_path_factory):
    words = sorted({w for r in dev.records for w in r["text"].split()})
    vocabulary = {w: i for i, w in enumerate(["<s>", "<pad>", "</s>", "<unk>", *words])}
    raw = Tokenizer(models.WordLevel(vocabulary, unk_token="<unk>"))
    raw.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    tokenizer = transformers.PreTrainedTokenizerFast(
        tokenizer_object=raw, cls_token="<s>", sep_token="</s>", pad_token="<pad>", unk_token="<unk>")
    shape = transformers.XLMRobertaConfig(
        vocab_size=len(vocabulary), hidden_size=16, num_hidden_layers=1, num_attention_heads=2, intermediate_size=32,
        max_position_embeddings=72, pad_token_id=1, hidden_dropout_prob=0.0, attention_probs_dropout_prob=0.0)
    config = yaml.safe_load((REPO / "src/cv_analyzer/research/configs/branch-e-cvds-v2.yaml").read_text(encoding="utf-8"))
    config["branch_e"]["bio"]["training"].update(stop_folds=2, epochs=12, patience=12, lr=0.01, head_lr=0.05)
    out = tmp_path_factory.mktemp("branch-e") / "export"
    encoder = tier2.Encoder("tiny", {"max_length": 64}, tokenizer,
                            lambda: transformers.XLMRobertaModel(shape, add_pooling_layer=False))
    bi_encoder = indicators.BiEncoder("tiny", tokenizer, transformers.XLMRobertaModel(shape), pooling="cls", max_length=64)
    with pytest.MonkeyPatch.context() as patch:
        # The toy scores are all close to 1, where a tuned threshold rounds up to 1 and accepts nothing.
        patch.setattr(export_branch_e.branch_e, "_tune_thresholds", lambda *args: args[4])
        result = export_branch_e.export(dev, config, out, torch.device("cpu"), encoder=encoder, bi_encoder=bi_encoder)
    assert result["reload_check"] == {"groups": 16 * len(GROUPS), "changed": 0}
    return out


@pytest.fixture(scope="module")
def loaded(dev, export_dir, tmp_path_factory):
    scores = {"final_temperature": 1.0, "before": {"ece": 0.1}, "after": {"ece": 0.1}}
    folder = tmp_path_factory.mktemp("bundle")
    base = package_bundle(
        bundle_version="cv-bundle-base", dev=dev, out_dir=folder / "cv-bundle-base",
        lexicon_path=REPO / "data/dictionary/cv-lexicon-v1.yaml", framework_path=REPO / "data/frameworks/cv-v1.yaml",
        tier1_params={"min_df": 1, "max_df": 1.0, "C": 10.0, "min_support": 2},
        ensemble_result={"calibration": {n: scores for n in ("logreg-cumulative", "tier0", "branch-e")},
                         "abstention": {"logreg-cumulative": {"final_tau": 0.5}}},
        tier3_config={"model": "third-model", "base_url": "http://llm.test/v1"})
    root = add_branch_e(base, export_dir, "cv-bundle-e", folder / "cv-bundle-e")
    before, after = verify_bundle(base).manifest, verify_bundle(root).manifest
    assert after["base_bundle"] == "cv-bundle-base" and before["artifacts"].items() <= after["artifacts"].items()
    assert (after["abstention"], after["calibration"]) == (before["abstention"], before["calibration"])
    return bundles._load(root, "cv-bundle-e", sha256_file(root / "bundle.json"))


THRESHOLDS = {"abstention": {"branch-e": {"final_tau": 0.85, "curve": [{"tau": 0.3, "coverage": 0.9}, {"tau": 0.85, "coverage": 0.8}]},
                             "tier0": {"final_tau": 0.45}}}


@pytest.fixture(scope="module")
def deciding(loaded, tmp_path_factory):
    root = branch_e_decides(loaded.bundle.root, THRESHOLDS, 0.3, "cv-bundle-d", tmp_path_factory.mktemp("bundle") / "cv-bundle-d")
    return bundles._load(root, "cv-bundle-d", sha256_file(root / "bundle.json"))


def serve(loaded, i: int, **kwargs) -> tuple[dict, dict]:
    document = {k: record(i)[k] for k in ("text", "sections")} | {"preprocessing_version": PREPROCESSING_VERSION}
    result = analyse(document, loaded, **{"allow_llm": False, **kwargs})
    return result, next(g for g in result["groups"] if g["group"] == "DATA")


def test_a_tier1_level_is_explained_by_an_indicator_linked_span(loaded):
    result, data = serve(loaded, 0)
    assert result["tier_used"] == "tier1" and data["status"] == "SCORED"
    assert data["evidence"] and all(e["source"] == "branch_e" for e in data["evidence"])
    assert all(e["indicator"].startswith("DATA.") and e["section"] == "EXPERIENCE" for e in data["evidence"])
    assert any(EVIDENCE.startswith(record(0)["text"][e["start"]:e["end"]][:20]) for e in data["evidence"])
    assert result["attempts"][-1]["tier"] == "branch_e" and result["attempts"][-1]["error"] is None


def test_branch_e_is_skipped_when_no_group_needs_evidence(loaded):
    result, data = serve(loaded, 1)
    assert data["evidence"] == [] and [a["tier"] for a in result["attempts"]] == ["tier3", "tier1"]


@pytest.mark.parametrize("error", ["branch_e_not_loadable", "branch_e_failed"])
def test_rule_sentences_replace_a_missing_or_failing_branch_e(loaded, error):
    class Failing:
        def predict(self, _):
            raise RuntimeError("out of memory")

    broken = bundles.LoadedBundle(loaded.bundle, loaded.sha256, loaded.framework, loaded.lexicon, loaded.tier1,
                                  Failing() if error == "branch_e_failed" else None)
    result, data = serve(broken, 0)
    assert result["attempts"][-1]["error"] == error
    assert data["evidence"] and {(e["source"], e["indicator"]) for e in data["evidence"]} == {("rule", None)}
    assert data["status"] == "SCORED"


def test_a_bundle_in_which_branch_e_decides_holds_no_llm_and_no_tier1(loaded, deciding):
    manifest = deciding.bundle.manifest
    assert (manifest["base_bundle"], manifest["primary_tier"]) == ("cv-bundle-e", "branch_e")
    assert deciding.bundle.fallback_chain == ["branch_e", "tier0"] and set(manifest["calibration"]) == {"branch_e", "tier0"}
    assert (deciding.bundle.tau_for("branch_e"), deciding.bundle.tau_for("tier0")) == (0.3, 0.45)
    assert manifest["abstention"]["ensemble_run_tau"] == 0.85 and manifest["abstention"]["oof_selective"] == {"coverage": 0.9}
    assert not {"tier1", "tier3"} & set(manifest) and "llm.test" not in str(manifest) and deciding.tier1 is None
    assert set(loaded.bundle.manifest["artifacts"]) - set(manifest["artifacts"]) == {"tier1_model"}


def test_branch_e_decides_the_level_and_its_spans_are_the_evidence(deciding):
    def refuse(profile, conversation):
        raise AssertionError("text was sent to an LLM")

    expected = deciding.branch_e.predict(record(0))["DATA"]
    result, data = serve(deciding, 0, allow_llm=True, complete_fn=refuse)
    assert (result["tier_used"], result["fallback"], result["llm"]) == ("branch_e", False, {"sent": False})
    assert [(a["tier"], a["error"]) for a in result["attempts"]] == [("branch_e", None)]
    assert data["level"] == expected["level"] >= 1 and data["confidence"] == pytest.approx(expected["confidence"])
    assert data["evidence"] and all(e["source"] == "branch_e" and e["indicator"].startswith("DATA.") for e in data["evidence"])
    assert {e["indicator"] for e in data["evidence"]}.isdisjoint(data["missing_indicators"])


@pytest.mark.parametrize("error", ["branch_e_not_loadable", "branch_e_failed"])
def test_tier0_answers_once_when_the_deciding_branch_e_fails(deciding, error):
    class Failing:
        def predict(self, _):
            raise RuntimeError("out of memory")

    broken = bundles.LoadedBundle(deciding.bundle, deciding.sha256, deciding.framework, deciding.lexicon, None,
                                  Failing() if error == "branch_e_failed" else None)
    result, data = serve(broken, 0)
    assert (result["tier_used"], result["fallback"]) == ("tier0", True)
    assert [(a["tier"], a["error"]) for a in result["attempts"]] == [("branch_e", error), ("tier0", None)]
    assert data["level"] >= 1 and {e["source"] for e in data["evidence"]} == {"rule"}


def test_branch_e_decides_only_with_its_models_and_a_measured_threshold(loaded, tmp_path):
    base = loaded.bundle.root.parent / "cv-bundle-base"
    with pytest.raises(BundleError, match="no Branch E models"):
        branch_e_decides(base, THRESHOLDS, 0.3, "cv-bundle-d", tmp_path / "x")
    with pytest.raises(BundleError, match="did not measure"):
        branch_e_decides(loaded.bundle.root, THRESHOLDS, 0.4, "cv-bundle-d", tmp_path / "y")


def test_other_indicators_than_the_framework_are_refused(loaded, export_dir):
    from cv_analyzer.serving.evidence import EvidenceModel
    framework = {"groups": loaded.framework["groups"][1:]}
    with pytest.raises(ValueError, match="other indicators"):
        EvidenceModel.load(export_dir, framework, loaded.lexicon)


def test_export_refuses_a_machine_without_cuda(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr("sys.argv", ["export_branch_e", "--out", str(tmp_path / "x")])
    with pytest.raises(SystemExit):
        export_branch_e.main()
    assert "no CUDA GPU" in capsys.readouterr().err
