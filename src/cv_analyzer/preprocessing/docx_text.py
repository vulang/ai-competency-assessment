"""DOCX extraction in document order, including tables, text boxes and the page header.

Images are not extracted. Deleted revisions, field codes and the duplicate fallback copy of
text boxes (mc:Fallback) are skipped. Table rows whose cells hold short values are joined with
" | "; cells of layout tables (a sidebar built as a table) are read one after another.
"""
import io
import zipfile

from .extraction import Extraction, UnreadableDocument, UnsupportedFormat

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_MAX_UNCOMPRESSED = 50 * 1024 * 1024
_SKIP = {_W + "delText", _W + "instrText", _W + "del", _MC_FALLBACK, _W + "rPr", _W + "pPr"}


def is_docx(data: bytes) -> bool:
    if not data.startswith(b"PK\x03\x04"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
    except zipfile.BadZipFile:
        return False
    return "word/document.xml" in names and "[Content_Types].xml" in names


def extract_docx(data: bytes) -> Extraction:
    from docx import Document
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > 2000 or sum(i.file_size for i in infos) > _MAX_UNCOMPRESSED:
                raise UnreadableDocument("docx_too_large")
        document = Document(io.BytesIO(data))
    except UnreadableDocument:
        raise
    except ValueError as exc:  # e.g. macro-enabled .docm or a template
        raise UnsupportedFormat("unsupported_word_variant") from exc
    except Exception as exc:
        raise UnreadableDocument("docx_unreadable") from exc
    result = Extraction(text="", format="docx")
    lines: list[str] = []
    if document.sections:
        first = document.sections[0]
        headers = [first.header]
        if first.different_first_page_header_footer:
            headers.insert(0, first.first_page_header)
        for header in headers:
            if not header.is_linked_to_previous:
                _walk(header._element, lines, result)
        if lines:
            lines.append("")
    _walk(document.element.body, lines, result)
    result.text = "\n".join(lines)
    return result


def _walk(element, out: list[str], result: Extraction) -> None:
    for child in element.iterchildren():
        tag = child.tag
        if tag == _W + "p":
            _paragraph(child, out, result)
        elif tag == _W + "tbl":
            _table(child, out, result)
        elif tag == _W + "sdt":
            content = child.find(_W + "sdtContent")
            if content is not None:
                _walk(content, out, result)
        elif tag in (_W + "customXml", _W + "smartTag"):
            _walk(child, out, result)


def _paragraph(paragraph, out: list[str], result: Extraction) -> None:
    parts: list[str] = []
    boxes: list = []
    _collect(paragraph, parts, boxes)
    out.append("".join(parts))
    for box in boxes:
        result.text_boxes += 1
        _walk(box, out, result)


def _collect(element, parts: list[str], boxes: list) -> None:
    for child in element.iterchildren():
        tag = child.tag
        if tag in _SKIP:
            continue
        if tag == _W + "t":
            parts.append(child.text or "")
        elif tag in (_W + "tab", _W + "ptab"):
            parts.append("\t")
        elif tag in (_W + "br", _W + "cr"):
            parts.append("\n")
        elif tag == _W + "txbxContent":
            boxes.append(child)
        else:
            _collect(child, parts, boxes)


def _table(table, out: list[str], result: Extraction) -> None:
    for row in table.iterchildren(_W + "tr"):
        cells = []
        for cell in row.iterchildren(_W + "tc"):
            lines: list[str] = []
            _walk(cell, lines, result)
            cells.append([line for line in lines if line.strip()])
        cells = [c for c in cells if c]
        if not cells:
            continue
        if any(len(c) > 1 or sum(len(line) for line in c) > 80 for c in cells):
            result.layout_tables += 1
            for c in cells:
                out.extend(c)
                out.append("")
        else:
            out.append(" | ".join(" ".join(c) for c in cells))
