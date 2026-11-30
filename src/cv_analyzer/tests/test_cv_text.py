import unicodedata

import pytest

from cv_analyzer.preprocessing import language
from cv_analyzer.preprocessing.normalize import fold, normalize_text
from cv_analyzer.preprocessing.sections import heading_label, segment


@pytest.mark.parametrize("raw, expected", [
    ("hoà bình", "hòa bình"),
    ("HOÀ", "HÒA"),
    ("thuỷ sản", "thủy sản"),
    ("khoẻ mạnh", "khỏe mạnh"),
    ("quý", "quý"),          # u belongs to qu
    ("hoàng", "hoàng"),      # final consonant: same in both conventions
    ("ngoài", "ngoài"),
])
def test_tone_marks_use_one_placement(raw, expected):
    assert normalize_text(raw) == expected


def test_normalization_is_nfc_and_cleans_invisible_characters():
    decomposed = unicodedata.normalize("NFD", "Nguyễn")
    raw = f"﻿{decomposed}​   Văn\r\n\r\n\r\n Python­\nÐà Nẵng ﬁle"
    assert normalize_text(raw) == "Nguyễn Văn\n\n• Python\nĐà Nẵng file"


def test_fold_keeps_offsets():
    text = "Đặng Thị Ngọc Ánh — TP.HCM"
    assert len(fold(text)) == len(text)
    assert fold(text) == "dang thi ngoc anh — tp.hcm"


@pytest.mark.parametrize("line, label", [
    ("KINH NGHIỆM LÀM VIỆC", "EXPERIENCE"),
    ("2. Kinh nghiệm làm việc", "EXPERIENCE"),
    ("Work Experience:", "EXPERIENCE"),
    ("• Học vấn", "EDUCATION"),
    ("Kỹ năng & Công cụ", "SKILLS"),
    ("Education & Certifications", "EDUCATION"),
    ("Extra-curricular activities", "ACTIVITIES"),
    ("NGƯỜI THAM CHIẾU", "REFERENCES"),
    ("Kĩ năng", "SKILLS"),
])
def test_headings(line, label):
    assert heading_label(line) == label


@pytest.mark.parametrize("line", [
    "Kỹ năng: Python, SQL",               # a field, not a heading
    "Công nghệ: PyTorch",
    "Xây dựng mô hình dự báo nhu cầu kinh nghiệm thực tế cho doanh nghiệp vừa",
    "Skills gained from the project included data cleaning",
    "training.",                          # a wrapped sentence's last word
])
def test_non_headings(line):
    assert heading_label(line) is None


def test_sections_tile_the_text():
    text = "Nguyễn An\nAI Engineer\n\nHỌC VẤN\nĐại học X\nKỸ NĂNG\nPython\nCông nghệ: PyTorch"
    sections = segment(text)
    assert [s.label for s in sections] == ["HEADER", "EDUCATION", "SKILLS"]
    assert sections[0].start == 0 and sections[-1].end == len(text)
    assert all(a.end == b.start for a, b in zip(sections, sections[1:]))
    assert text[sections[2].body_start:sections[2].end] == "Python\nCông nghệ: PyTorch"



def test_wrapped_upper_case_heading_is_joined():
    text = "[NAME]\nKỸ NĂNG CHUYÊN\nMÔN\nPython, SQL\nKINH NGHIỆM\nCÔNG TY ABC\nData Scientist"
    sections = segment(text)
    assert [(s.label, s.heading) for s in sections] == [
        ("HEADER", ""), ("SKILLS", "KỸ NĂNG CHUYÊN MÔN"), ("EXPERIENCE", "KINH NGHIỆM")]
    assert text[sections[1].body_start:sections[1].end] == "Python, SQL\n"
    assert text[sections[2].body_start:] == "CÔNG TY ABC\nData Scientist"  # not joined: not a heading

@pytest.mark.parametrize("text, expected", [
    ("Xây dựng mô hình phân loại văn bản bằng PhoBERT", "vi"),
    ("Built a data pipeline with Airflow and dbt for the analytics team", "en"),
    ("Xây dựng chatbot using LangChain and OpenAI API cho khách hàng", "mixed"),
    ("Python, PyTorch, Docker", "und"),
])
def test_language_labels(text, expected):
    assert language.label(text) == expected


def test_bilingual_summary():
    summary = language.summarize(["Xây dựng mô hình phân loại văn bản bằng PhoBERT cho dự án",
                                  "Built a data pipeline with Airflow and dbt for the analytics team"])
    assert summary["bilingual"] is True
