"""Quality flags and the decision to refuse automatic inference (thesis §2.5).

Blocking flags mean the text is unlikely to be faithful to the CV (empty, garbled, legacy font
encoding, poor OCR); such documents are kept for manual review but not scored automatically.
Warnings record conditions worth knowing about that the pipeline handles.
"""
import re
import unicodedata

from .extraction import Extraction

MIN_CHARS = 300
MAX_NOISE = 0.02
MAX_LEGACY = 0.02
MIN_OCR_CONFIDENCE = 65.0

BLOCKING = ("empty_text", "too_short", "high_noise", "legacy_encoding", "low_ocr_confidence", "ocr_unavailable")
WARNINGS = ("ocr_used", "multi_column", "text_boxes", "layout_tables", "no_sections", "truncated")

# Latin-1 letters that occur in Vietnamese; the rest of U+00A0-U+00FF inside words signals
# text in a legacy Vietnamese font encoding (TCVN3/VNI) read as Latin-1.
_VIETNAMESE_LATIN1 = set("àáâãèéêìíòóôõùúýÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚÝ")
_ALLOWED_SYMBOLS = set(" ©®°±·×«»§¶¼½¾¿¡¢£¥€")
_MOJIBAKE = re.compile("[ÃÂÄÅáâ][\u0080-¿]")


def _noise(text: str, cid_glyphs: int) -> int:
    count = 5 * cid_glyphs + len(_MOJIBAKE.findall(text))
    for ch in text:
        if ch == "�" or unicodedata.category(ch) in ("Co", "Cn", "Cc") and ch not in "\n\t":
            count += 1
    return count


def _legacy(text: str) -> tuple[int, int]:
    letters = legacy = 0
    for word in re.findall(r"\S+", text):
        for ch in word:
            if ch.isalpha():
                letters += 1
            if " " <= ch <= "ÿ" and ch not in _VIETNAMESE_LATIN1 and ch not in _ALLOWED_SYMBOLS:
                legacy += 1
    return legacy, letters


def assess(text: str, extraction: Extraction, section_labels: list[str]) -> dict:
    chars = sum(not ch.isspace() for ch in text)
    noise = _noise(text, extraction.cid_glyphs) / chars if chars else 0.0
    legacy, letters = _legacy(text)
    legacy_ratio = legacy / letters if letters else 0.0
    flags = []
    if chars == 0:
        flags.append("empty_text")
    elif chars < MIN_CHARS:
        flags.append("too_short")
    if noise > MAX_NOISE:
        flags.append("high_noise")
    if legacy_ratio > MAX_LEGACY:
        flags.append("legacy_encoding")
    if "ocr_unavailable" in extraction.warnings:
        flags.append("ocr_unavailable")
    if extraction.ocr_pages:
        flags.append("ocr_used")
        if (extraction.ocr_confidence or 0) < MIN_OCR_CONFIDENCE:
            flags.append("low_ocr_confidence")
    if extraction.columns > 1:
        flags.append("multi_column")
    if extraction.text_boxes:
        flags.append("text_boxes")
    if extraction.layout_tables:
        flags.append("layout_tables")
    if chars and set(section_labels) <= {"HEADER"}:
        flags.append("no_sections")
    if extraction.pages and extraction.pages_processed and extraction.pages > extraction.pages_processed:
        flags.append("truncated")
    blocking = [f for f in flags if f in BLOCKING]
    return {
        "flags": flags,
        "blocking": blocking,
        "auto_inference_allowed": not blocking,
        "metrics": {
            "chars": chars,
            "noise_ratio": round(noise, 4),
            "legacy_ratio": round(legacy_ratio, 4),
        },
    }
