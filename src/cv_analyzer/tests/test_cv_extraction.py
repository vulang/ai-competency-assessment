import io

import pytest
from conftest import needs_font, needs_ocr, spec_for

from cv_analyzer.preprocessing import UnreadableDocument, UnsupportedFormat, preprocess_bytes, preprocess_text
from cv_analyzer.preprocessing.docx_text import extract_docx
from cv_analyzer.research import synthetic


def _labels(result):
    return [s["label"] for s in result.sections if s["label"] != "HEADER"]


def test_docx_text_box_is_read_once():
    spec = spec_for("docx", "textbox")
    extraction = extract_docx(synthetic.render_docx(spec))
    assert extraction.text_boxes == 1
    for line in spec.header_lines[1:]:
        assert extraction.text.count(line) == 1  # the mc:Fallback copy is skipped


def test_docx_page_header_and_layout_table():
    header = spec_for("docx", "header")
    result = preprocess_bytes(synthetic.render_docx(header))
    assert result.text.startswith("[NAME]")
    assert _labels(result) == header.gold("x")["sections"]
    table = spec_for("docx", "table")
    result = preprocess_bytes(synthetic.render_docx(table))
    assert "layout_tables" in result.quality["flags"]
    assert _labels(result) == table.gold("x")["sections"]


def test_docx_skips_deleted_revisions_and_field_codes():
    from docx import Document
    from docx.oxml import parse_xml
    document = Document()
    paragraph = document.add_paragraph("Kept ")
    paragraph._p.append(parse_xml(
        '<w:del xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" w:id="1" w:author="x">'
        '<w:r><w:delText>removed</w:delText></w:r></w:del>'))
    paragraph._p.append(parse_xml(
        '<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:instrText>HYPERLINK "mailto:x@y.com"</w:instrText></w:r>'))
    buffer = io.BytesIO()
    document.save(buffer)
    assert extract_docx(buffer.getvalue()).text.strip() == "Kept"


@needs_font
def test_pdf_sidebar_reads_column_by_column():
    spec = spec_for("pdf", "sidebar")
    result = preprocess_bytes(synthetic.render_pdf(spec))
    assert result.extraction["columns"] == 2
    assert "multi_column" in result.quality["flags"]
    assert _labels(result) == spec.gold("x")["sections"]


@needs_font
def test_pdf_single_column():
    spec = spec_for("pdf", "single")
    result = preprocess_bytes(synthetic.render_pdf(spec))
    assert result.extraction["columns"] == 1
    assert _labels(result) == spec.gold("x")["sections"]
    assert result.quality["auto_inference_allowed"]


@needs_font
@needs_ocr
def test_scanned_pdf_uses_ocr():
    spec = spec_for("scan", "single")
    result = preprocess_bytes(synthetic.render_scan(spec))
    assert result.extraction["ocr_pages"] == 1
    assert result.extraction["ocr_engine"].startswith("tesseract")
    assert "ocr_used" in result.quality["flags"]
    assert _labels(result) == spec.gold("x")["sections"]
    assert spec.pii[0]["probes"][0] not in result.text


def test_scanned_pdf_without_ocr_is_refused(monkeypatch):
    from PIL import Image
    from cv_analyzer.preprocessing import ocr
    monkeypatch.setattr(ocr, "engine", lambda: None)
    buffer = io.BytesIO()
    Image.new("L", (200, 280), 255).save(buffer, format="PDF")
    result = preprocess_bytes(buffer.getvalue())
    assert "ocr_unavailable" in result.quality["blocking"]
    assert not result.quality["auto_inference_allowed"]


@pytest.mark.parametrize("data, error", [
    (b"plain text, not a CV file", UnsupportedFormat),
    (b"PK\x03\x04 not really a zip", UnsupportedFormat),
    (b"%PDF-1.7\n garbage without objects", UnreadableDocument),
])
def test_rejected_inputs(data, error):
    with pytest.raises(error):
        preprocess_bytes(data)


def test_quality_flags_refuse_unreliable_text():
    short = preprocess_text("Nguyễn An\nKỸ NĂNG\nPython")
    assert "too_short" in short.quality["blocking"]
    tcvn3 = preprocess_text("Tr−êng §¹i häc B¸ch khoa Hµ Néi, chuyªn ngµnh Khoa häc m¸y tÝnh. " * 10)
    assert "legacy_encoding" in tcvn3.quality["blocking"]
    garbled = preprocess_text("KINH NGHIỆM\n" + "Phân tích d\ufffd li\ufffdu b\ue001ng Python. " * 20)
    assert "high_noise" in garbled.quality["blocking"]
    clean = preprocess_text("KINH NGHIỆM\n" + "Phân tích dữ liệu bằng Python cho bộ phận kinh doanh. " * 10)
    assert clean.quality["flags"] == [] and clean.quality["auto_inference_allowed"]


@pytest.mark.parametrize("word, confidence, bullet", [
    ("¢", 96.0, True), ("*", 50.0, True), ("s", 93.0, True), ("se", 54.0, True),
    ("Kỹ", 94.0, False), ("AI", 93.0, False), ("1.", 40.0, False), ("TS.", 60.0, False)])
def test_ocr_bullet_misreadings(word, confidence, bullet):
    from cv_analyzer.preprocessing.ocr import _is_bullet
    assert _is_bullet(word, confidence) is bullet
