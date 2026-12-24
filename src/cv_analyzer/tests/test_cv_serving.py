import json
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from cv_analyzer.annotation.llm import LlmUnavailable
from cv_analyzer.app.main import app
from cv_analyzer.bundle import sha256_file
from cv_analyzer.preprocessing import PREPROCESSING_VERSION
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval.data import DevSet
from cv_analyzer.research.package_bundle import package_bundle
from cv_analyzer.serving import BundleUnavailable, InferenceRefused, analyse, bundles, inference, publish

REPO = Path(__file__).resolve().parents[3]
ACTION = "Xây dựng mô hình phân loại văn bản bằng PhoBERT và đánh giá F1 trên tập kiểm tra"
TEXT = f"[NAME]\n\nKINH NGHIỆM\n• {ACTION}.\n• Quản lý lịch họp của nhóm.\n"
SECTIONS = [{"label": "HEADER", "start": 0, "end": 8}, {"label": "EXPERIENCE", "start": 8, "end": len(TEXT)}]
DOCUMENT = {"text": TEXT, "sections": SECTIONS, "preprocessing_version": PREPROCESSING_VERSION}


@pytest.fixture(scope="module")
def bundle_dir(tmp_path_factory):
    records = [{"id": f"cv-{i}", "text": ACTION if i % 2 else "Quản lý lịch họp"} for i in range(12)]
    labels = np.zeros((12, len(GROUPS)), dtype=int)
    labels[1::2, GROUPS.index("FOUNDATION")] = 2
    dev = DevSet("test-ds", "0" * 64, records, labels, np.array([r["id"] for r in records]), np.array(["train"] * 12))
    scores = {"final_temperature": 1.0, "before": {"ece": 0.1}, "after": {"ece": 0.1}}
    tau = {"tier3-evidence-gated": 0.75, "logreg-cumulative": 0.5, "tier0": 0.52}
    return package_bundle(
        bundle_version="cv-bundle-test", dev=dev, out_dir=tmp_path_factory.mktemp("bundle") / "cv-bundle-test",
        lexicon_path=REPO / "data/dictionary/cv-lexicon-v1.yaml", framework_path=REPO / "data/frameworks/cv-v1.yaml",
        tier1_params={"min_df": 1, "max_df": 1.0, "C": 10.0, "min_support": 2},
        ensemble_result={"calibration": {"tier0": scores, "logreg-cumulative": scores, "tier3-evidence-gated": scores},
                         "abstention": {k: {"final_tau": v, "require_span": True} for k, v in tau.items()}},
        tier3_config={"model": "third-model", "base_url": "http://llm.test/v1"})


@pytest.fixture()
def loaded(bundle_dir):
    return bundles._load(bundle_dir, "cv-bundle-test", sha256_file(bundle_dir / "bundle.json"))


@pytest.fixture(autouse=True)
def tier3_key(monkeypatch):
    monkeypatch.setenv("CV_TIER3_API_KEY", "test-key")


def reply(**levels) -> str:
    """One reply; a value is (level, confidence, quote)."""
    groups = []
    for code in GROUPS:
        level, confidence, quote = levels.get(code, (0, 0.95, None))
        groups.append({"group": code, "level": level, "confidence": confidence, "rationale": "",
                       "rationale_span": [{"quote": quote, "indicator": f"{code}.{level}.1"}] if quote else [],
                       "missing_indicators": [f"{code}.{min(level + 1, 3)}.2"]})
    return json.dumps({"groups": groups}, ensure_ascii=False)


def by_group(result: dict) -> dict:
    return {g["group"]: g for g in result["groups"]}


def test_tier3_profile_has_located_evidence_and_abstains_on_two_conditions(loaded):
    text = reply(FOUNDATION=(2, 0.95, ACTION), DATA=(1, 0.6, "Quản lý lịch họp"), TOOLS=(1, 0.95, "Dùng ChatGPT viết báo cáo"))
    result = analyse(DOCUMENT, loaded, complete_fn=lambda p, c: (text, {"prompt_tokens": 9, "cost": 0.001}))
    assert (result["tier_used"], result["fallback"]) == ("tier3", False)
    assert result["llm"]["sent"] and result["llm"]["cost_usd"] == 0.001 and result["llm"]["endpoint_host"] == "llm.test"
    groups = by_group(result)
    foundation = groups["FOUNDATION"]
    assert (foundation["level"], foundation["status"]) == (2, "SCORED")
    span = foundation["evidence"][0]
    assert TEXT[span["start"]:span["end"]] == ACTION
    assert (span["indicator"], span["section"], span["source"]) == ("FOUNDATION.2.1", "EXPERIENCE", "llm")
    assert foundation["missing_indicators"] == ["FOUNDATION.3.2"]
    assert groups["DATA"]["abstain_reasons"] == ["low_confidence"]
    assert groups["TOOLS"]["status"] == "NEEDS_REVIEW" and groups["TOOLS"]["abstain_reasons"] == ["no_evidence_span"]
    assert all(code.startswith("TOOLS.1.") for code in groups["TOOLS"]["missing_indicators"])
    assert groups["ETHICS"]["status"] == "NO_EVIDENCE" and groups["ETHICS"]["evidence"] == []
    assert ACTION not in json.dumps(result, ensure_ascii=False)


def test_falls_back_to_tier1_then_tier0(loaded, monkeypatch):
    def down(profile, conversation):
        raise LlmUnavailable("status 503")

    result = analyse(DOCUMENT, loaded, complete_fn=down)
    assert (result["tier_used"], result["fallback"]) == ("tier1", True)
    assert [(a["tier"], a["error"]) for a in result["attempts"]] == [("tier3", "llm_unavailable"), ("tier1", None)]
    foundation = by_group(result)["FOUNDATION"]
    assert foundation["level"] == 2 and foundation["evidence"][0]["source"] == "rule"
    assert foundation["threshold_probabilities"] == sorted(foundation["threshold_probabilities"], reverse=True)

    without_model = bundles.LoadedBundle(loaded.bundle, loaded.sha256, loaded.framework, loaded.lexicon, None)
    result = analyse(DOCUMENT, without_model, complete_fn=down)
    assert result["tier_used"] == "tier0" and [a["error"] for a in result["attempts"]] == [
        "llm_unavailable", "tier1_not_loadable", None]
    assert by_group(result)["FOUNDATION"]["status"] == "SCORED"


def test_nothing_is_sent_without_permission_a_key_or_deidentified_text(loaded, monkeypatch):
    def refuse(profile, conversation):
        raise AssertionError("text was sent to the LLM")

    def first_error(document, **kwargs):
        result = analyse(document, loaded, complete_fn=refuse, **kwargs)
        assert result["tier_used"] == "tier1" and result["llm"] == {"sent": False}
        return result["attempts"][0]["error"]

    assert first_error(DOCUMENT, allow_llm=False) == "llm_not_allowed"
    assert first_error({**DOCUMENT, "text": TEXT + "lien.he@example.org"}) == "pii_residue"
    monkeypatch.delenv("CV_TIER3_API_KEY")
    assert first_error(DOCUMENT) == "llm_not_configured"


def test_slow_and_invalid_replies_fall_back(loaded, monkeypatch):
    result = analyse(DOCUMENT, loaded, complete_fn=lambda p, c: ("not json", {"cost": 0.002}))
    assert result["attempts"][0]["error"] == "llm_invalid_output" and result["llm"]["cost_usd"] == 0.004
    monkeypatch.setenv("CV_TIER3_BUDGET_SECONDS", "0.2")

    def slow(profile, conversation):
        time.sleep(1)
        return reply(), {}

    started = time.monotonic()
    result = analyse(DOCUMENT, loaded, complete_fn=slow)
    assert result["attempts"][0]["error"] == "llm_timeout" and result["tier_used"] == "tier1"
    assert time.monotonic() - started < 0.9


def test_a_cv_from_another_preprocessing_version_is_refused(loaded):
    with pytest.raises(InferenceRefused, match="preprocessing_version_mismatch"):
        analyse({**DOCUMENT, "preprocessing_version": "pp-other"}, loaded)


class FakeStore:
    """The part of the MinIO client that publishing and loading use, on a local folder."""

    def __init__(self, root: Path):
        self.root = root

    def bucket_exists(self, bucket):
        return (self.root / bucket).is_dir()

    def make_bucket(self, bucket):
        (self.root / bucket).mkdir(parents=True)

    def get_object(self, bucket, key):
        from minio.error import S3Error
        path = self.root / bucket / key
        if not path.is_file():
            raise S3Error(None, "NoSuchKey", "missing", key, "", "")

        class Response:
            read = staticmethod(path.read_bytes)
            close = release_conn = staticmethod(lambda: None)
        return Response()

    def fput_object(self, bucket, key, source, content_type=None):
        path = self.root / bucket / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(Path(source).read_bytes())

    def fget_object(self, bucket, key, target):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes((self.root / bucket / key).read_bytes())


@pytest.fixture()
def store(tmp_path, monkeypatch):
    fake = FakeStore(tmp_path / "store")
    monkeypatch.setattr(bundles, "client", lambda: fake)
    monkeypatch.setenv("CV_BUNDLE_CACHE", str(tmp_path / "cache"))
    bundles._loaded.clear()
    yield fake
    bundles._loaded.clear()


def test_published_bundles_are_immutable_and_pinned_by_hash(bundle_dir, store, tmp_path):
    digest = publish.publish(bundle_dir, store, "cv-models")
    assert publish.publish(bundle_dir, store, "cv-models") == digest
    manifest = store.root / "cv-models/cv-bundle-test/bundle.json"
    assert bundles.get_bundle("cv-bundle-test", digest).tier1 is not None
    assert bundles.loaded_versions() == ["cv-bundle-test"]

    bundles._loaded.clear()
    with pytest.raises(BundleUnavailable, match="bundle_hash_mismatch"):
        bundles.get_bundle("cv-bundle-test", "0" * 64)
    with pytest.raises(BundleUnavailable, match="bundle_invalid"):
        bundles.get_bundle("../cv-bundle-test", digest)
    manifest.write_text(manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="already published"):
        publish.publish(bundle_dir, store, "cv-models")


def test_a_tampered_artifact_is_not_unpickled(bundle_dir, store):
    digest = publish.publish(bundle_dir, store, "cv-models")
    (store.root / "cv-models/cv-bundle-test/artifacts/tier1-logreg-cumulative.joblib").write_bytes(b"cos\nsystem\n(S'exit 1'\ntR.")
    with pytest.raises(BundleUnavailable, match="bundle_invalid"):
        bundles.get_bundle("cv-bundle-test", digest)


def test_analyze_endpoint(bundle_dir, store, monkeypatch, caplog):
    digest = publish.publish(bundle_dir, store, "cv-models")
    monkeypatch.delenv("CV_TIER3_API_KEY")
    client = TestClient(app)
    body = {"bundle": {"version": "cv-bundle-test", "sha256": digest}, "document": DOCUMENT}
    response = client.post("/analyze", json=body)
    assert response.status_code == 200
    result = response.json()
    assert result["bundle_sha256"] == digest and result["dictionary_version"] == "cv-lexicon-v1"
    assert [g["group"] for g in result["groups"]] == [g["code"] for g in bundles.get_bundle("cv-bundle-test", digest).framework["groups"]]
    refused = client.post("/analyze", json={**body, "document": {**DOCUMENT, "preprocessing_version": "pp-other"}})
    assert (refused.status_code, refused.json()) == (422, {"error": "preprocessing_version_mismatch"})
    missing = client.post("/analyze", json={**body, "bundle": {"version": "cv-bundle-none", "sha256": digest}})
    assert (missing.status_code, missing.json()) == (503, {"error": "bundle_download_failed"})
    assert ACTION not in caplog.text
    assert inference.tier3_configured() is False
