"""The preprocessing pipeline: extract → normalize → de-identify → segment → label (thesis §2.5).

The result separates analysis data (`document()`, safe to store with pseudonymous records) from
the replaced PII values (`vault()`, which belong only in the PII vault).
"""
import re
from collections import Counter
from dataclasses import dataclass

from . import PREPROCESSING_VERSION, language
from .docx_text import extract_docx, is_docx
from .extraction import Extraction, UnreadableDocument, UnsupportedFormat
from .institutions import find_institutions
from .normalize import normalize_text
from .pdf_text import extract_pdf
from .pii import Replacement, deidentify
from .quality import assess
from .sections import segment

__all__ = ["PreprocessResult", "UnreadableDocument", "UnsupportedFormat", "preprocess_bytes", "preprocess_text",
           "sniff_format"]


@dataclass
class PreprocessResult:
    text: str
    sections: list[dict]
    languages: dict
    institutions: list[dict]
    quality: dict
    extraction: dict
    replacements: list[Replacement]
    preprocessing_version: str = PREPROCESSING_VERSION

    def document(self) -> dict:
        """Analysis-safe output: de-identified text and metadata, no PII values."""
        return {
            "preprocessing_version": self.preprocessing_version,
            "text": self.text,
            "sections": self.sections,
            "languages": self.languages,
            "institutions": self.institutions,
            "quality": self.quality,
            "extraction": self.extraction,
            "pii_counts": dict(sorted(Counter(r.type for r in self.replacements).items())),
        }

    def vault(self) -> dict:
        """Replaced values with their token positions; for the PII vault only."""
        return {"entities": [r.as_dict() for r in self.replacements]}


def sniff_format(data: bytes) -> str | None:
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if is_docx(data):
        return "docx"
    return None


def preprocess_bytes(data: bytes) -> PreprocessResult:
    kind = sniff_format(data)
    if kind == "pdf":
        return _finish(extract_pdf(data))
    if kind == "docx":
        return _finish(extract_docx(data))
    raise UnsupportedFormat("unsupported_format")


def preprocess_text(text: str) -> PreprocessResult:
    """Run the text stages on already extracted text (tests and research)."""
    return _finish(Extraction(text=text, format="text"))


def _finish(extraction: Extraction) -> PreprocessResult:
    normalized = normalize_text(extraction.text)
    text, replacements = deidentify(normalized)
    sections = segment(text)
    section_dicts = []
    for section in sections:
        entry = section.as_dict()
        entry["language"] = language.label(text[section.body_start:section.end])
        section_dicts.append(entry)
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    return PreprocessResult(
        text=text,
        sections=section_dicts,
        languages=language.summarize(paragraphs),
        institutions=find_institutions(text),
        quality=assess(normalized, extraction, [s.label for s in sections]),
        extraction=extraction.metadata(),
        replacements=replacements,
    )
