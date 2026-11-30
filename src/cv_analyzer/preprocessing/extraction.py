"""Text extraction result shared by the PDF and DOCX extractors."""
from dataclasses import dataclass, field


class UnsupportedFormat(ValueError):
    """The bytes are not a PDF or a DOCX document."""


class UnreadableDocument(ValueError):
    """The document is corrupt, encrypted or otherwise cannot be opened."""


@dataclass
class Extraction:
    text: str
    format: str
    pages: int | None = None
    pages_processed: int | None = None
    ocr_pages: int = 0
    ocr_confidence: float | None = None
    ocr_engine: str | None = None
    columns: int = 1
    text_boxes: int = 0
    layout_tables: int = 0
    cid_glyphs: int = 0
    warnings: list[str] = field(default_factory=list)

    def metadata(self) -> dict:
        return {
            "format": self.format,
            "pages": self.pages,
            "pages_processed": self.pages_processed,
            "ocr_pages": self.ocr_pages,
            "ocr_confidence": None if self.ocr_confidence is None else round(self.ocr_confidence, 2),
            "ocr_engine": self.ocr_engine,
            "columns": self.columns,
            "text_boxes": self.text_boxes,
            "layout_tables": self.layout_tables,
        }
