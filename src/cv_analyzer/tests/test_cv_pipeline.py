import hashlib
import json
from pathlib import Path

from conftest import needs_ocr, spec_for
from fastapi.testclient import TestClient

from cv_analyzer.app import main
from cv_analyzer.preprocessing import PREPROCESSING_VERSION, preprocess_bytes, preprocess_text
from cv_analyzer.preprocessing.institutions import mask_institutions
from cv_analyzer.research import synthetic
from cv_analyzer.research.evaluate import evaluate

SAMPLE = (Path(__file__).parent / "sample_cv.txt").read_text(encoding="utf-8")
GOLDEN = Path(__file__).parent / "golden.json"


def _digest(result) -> str:
    payload = json.dumps({"document": result.document(), "vault": result.vault()}, ensure_ascii=False,
                         sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def _current_digests() -> dict:
    return {"text_sample": _digest(preprocess_text(SAMPLE)),
            "docx_sample": _digest(preprocess_bytes(synthetic.render_docx(spec_for("docx", "plain"))))}


def test_output_is_pinned_to_the_preprocessing_version():
    """Changing preprocessing output requires a new PREPROCESSING_VERSION (thesis §1.4.2).

    After an intended change: bump the version and record the new digests in golden.json.
    """
    golden = json.loads(GOLDEN.read_text())
    assert PREPROCESSING_VERSION in golden, f"Record digests for {PREPROCESSING_VERSION}: {_current_digests()}"
    assert _current_digests() == golden[PREPROCESSING_VERSION]


def test_preprocessing_is_deterministic():
    assert _digest(preprocess_text(SAMPLE)) == _digest(preprocess_text(SAMPLE))


def test_document_holds_no_replaced_values():
    spec = spec_for("docx", "plain")
    result = preprocess_bytes(synthetic.render_docx(spec))
    document = json.dumps(result.document(), ensure_ascii=False)
    vault = json.dumps(result.vault(), ensure_ascii=False)
    for entity in spec.pii:
        assert entity["value"] not in document
    assert spec.pii[1]["value"] in vault  # the e-mail is kept for the vault
    for replacement in result.replacements:
        assert result.text[replacement.start:replacement.end] == replacement.token


def test_institution_masking_for_proxy_analysis():
    result = preprocess_text(SAMPLE)
    masked = mask_institutions(result.text, result.institutions)
    assert "Đại học Bách khoa" in result.text and "Đại học Bách khoa" not in masked
    assert "[SCHOOL]" in masked


def test_api_preprocess_and_errors(monkeypatch):
    client = TestClient(main.app)
    health = client.get("/health").json()
    assert health["preprocessing_version"] == PREPROCESSING_VERSION
    spec = spec_for("docx", "plain")
    response = client.post("/preprocess", files={"file": ("cv.docx", synthetic.render_docx(spec))})
    assert response.status_code == 200
    body = response.json()
    assert body["document"]["preprocessing_version"] == PREPROCESSING_VERSION
    assert {e["type"] for e in body["vault"]["entities"]} >= {"NAME", "EMAIL", "PHONE"}
    assert spec.pii[1]["value"] not in json.dumps(body["document"], ensure_ascii=False)
    assert client.post("/preprocess", files={"file": ("a.txt", b"hello")}).json() == {"error": "unsupported_format"}
    assert client.post("/preprocess", files={"file": ("a.pdf", b"%PDF-1.4 x")}).status_code == 422
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 10)
    assert client.post("/preprocess", files={"file": ("a.pdf", b"%PDF-1.4 0123456789")}).status_code == 413


@needs_ocr
def test_synthetic_corpus_meets_the_recall_target(tmp_path):
    """Development check only; thesis figures come from real hand-labelled CVs."""
    count = len(synthetic.FORMATS) * 2
    if synthetic.find_font() is None:
        import pytest
        pytest.skip("PDF fixtures need a font")
    synthetic.generate(tmp_path, count, seed=11)
    report = evaluate(tmp_path)
    for kind in ("EMAIL", "PHONE", "NAME"):
        if kind in report["pii"]["by_type"] and report["documents"] == count:
            assert report["pii"]["by_type"][kind]["recall"] >= 0.98, report["leaks"]
    assert report["keep_rate"] == 1.0
    assert report["sections"]["exact_sequence"] >= 0.9
