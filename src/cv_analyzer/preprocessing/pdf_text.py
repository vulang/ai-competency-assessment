"""PDF extraction that keeps a sensible reading order (thesis §1.4.1, §2.5).

Words are grouped into rows. If a vertical gutter separates two columns, rows are read column
by column within each band between full-width rows (a sidebar CV reads sidebar then main
column; a full-width name above both stays first). Pages without a text layer are OCR'd.
"""
import io
import statistics
import threading

from . import ocr
from .extraction import Extraction, UnreadableDocument

MAX_PAGES = 10
_GAP = 10.0  # inter-word gap (pt) above which two words are not part of the same phrase
_MIN_GUTTER = 10
_MIN_PAGE_CHARS = 20
# pypdfium2 is not thread-safe; the API serves requests from a thread pool.
_PDFIUM = threading.Lock()


def extract_pdf(data: bytes) -> Extraction:
    import pdfplumber
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
        total_pages = len(pdf.pages)
    except Exception as exc:
        raise UnreadableDocument("pdf_unreadable") from exc
    result = Extraction(text="", format="pdf", pages=total_pages)
    texts, confidences = [], []
    try:
        pages = pdf.pages[:MAX_PAGES]
        result.pages_processed = len(pages)
        for index, page in enumerate(pages):
            try:
                words = page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False)
                has_images = bool(page.images)
            except Exception as exc:
                raise UnreadableDocument("pdf_unreadable") from exc
            visible = sum(len(w["text"]) for w in words)
            if visible < _MIN_PAGE_CHARS and has_images:
                text, confidence = _ocr_page(data, index)
                if text is None:
                    result.warnings.append("ocr_unavailable")
                    texts.append("")
                    continue
                result.ocr_pages += 1
                confidences.append(confidence)
                texts.append(text)
                continue
            result.cid_glyphs += sum(w["text"].count("(cid:") for w in words)
            text, columns = _layout(words, float(page.width))
            result.columns = max(result.columns, columns)
            texts.append(text)
    finally:
        pdf.close()
    if result.ocr_pages:
        result.ocr_confidence = statistics.fmean(confidences)
        result.ocr_engine = ocr.engine()
    result.text = "\n\n".join(t for t in texts if t.strip())
    return result


def _ocr_page(data: bytes, index: int) -> tuple[str | None, float]:
    if ocr.engine() is None:
        return None, 0.0
    import pypdfium2
    with _PDFIUM:
        document = pypdfium2.PdfDocument(data)
        try:
            image = document[index].render(scale=ocr.DPI / 72).to_pil().convert("L")
        finally:
            document.close()
    return ocr.recognize(image)


def _rows(words: list[dict]) -> list[list[dict]]:
    rows: list[list[dict]] = []
    tops: list[float] = []
    for word in sorted(words, key=lambda w: (w["top"], w["x0"])):
        height = word["bottom"] - word["top"]
        if rows and abs(word["top"] - tops[-1]) <= max(2.0, 0.5 * height):
            rows[-1].append(word)
        else:
            rows.append([word])
            tops.append(word["top"])
    return [sorted(row, key=lambda w: w["x0"]) for row in rows]


def _covered(row: list[dict]) -> list[tuple[float, float]]:
    """Horizontal extents of phrases in a row (words joined across normal spacing)."""
    spans = []
    for word in row:
        if spans and word["x0"] - spans[-1][1] < _GAP:
            spans[-1] = (spans[-1][0], max(spans[-1][1], word["x1"]))
        else:
            spans.append((word["x0"], word["x1"]))
    return spans


def _gutter(rows: list[list[dict]], width: float) -> tuple[float, float] | None:
    """A vertical gap that separates two text columns in the rows below and between full-width rows.

    Full-width rows (a name or contact line above a sidebar layout) cross any gutter, so the gap
    is the least-crossed run of x, not an uncrossed one. It is a column gutter only if several rows
    on each side are wide relative to their column; right-aligned dates in a one-column CV are not.
    """
    if len(rows) < 6:
        return None
    size = int(width) + 2
    crossing = [0] * size
    phrases = [_covered(row) for row in rows]
    for spans in phrases:
        seen = [False] * size
        for x0, x1 in spans:
            for x in range(max(0, int(x0)), min(size, int(x1) + 1)):
                seen[x] = True
        for x, hit in enumerate(seen):
            crossing[x] += hit
    low, high = int(width * 0.15), int(width * 0.85)
    floor = min(crossing[low:high + 1])
    if floor > 0.5 * len(rows):
        return None
    limit = floor + max(1, int(0.03 * len(rows)))
    best, run_start = None, None
    for x in range(low, high + 1):
        free = crossing[x] <= limit
        if free and run_start is None:
            run_start = x
        if (not free or x == high) and run_start is not None:
            run_end = x if free else x - 1
            if best is None or run_end - run_start > best[1] - best[0]:
                best = (run_start, run_end)
            run_start = None
    if best is None or best[1] - best[0] < _MIN_GUTTER:
        return None
    g0, g1 = float(best[0]), float(best[1])
    band = [spans for spans in phrases if not any(x0 < g1 and x1 > g0 for x0, x1 in spans)]
    if len(band) < 0.3 * len(rows):
        return None
    text_left = min(w["x0"] for row in rows for w in row)
    text_right = max(w["x1"] for row in rows for w in row)
    left_wide = right_wide = 0
    for spans in band:
        left = [s for s in spans if s[1] <= g0]
        right = [s for s in spans if s[0] >= g1]
        if left and left[-1][1] - left[0][0] >= 0.35 * (g0 - text_left):
            left_wide += 1
        if right and right[-1][1] - right[0][0] >= 0.35 * (text_right - g1):
            right_wide += 1
    if left_wide < 3 or right_wide < 3:
        return None
    return g0, g1


def _line(words: list[dict]) -> str:
    return " ".join(w["text"] for w in words)


def _layout(words: list[dict], width: float) -> tuple[str, int]:
    rows = _rows(words)
    gutter = _gutter(rows, width)
    if gutter is None:
        return _join([(row[0]["top"], row[-1]["bottom"], _line(row)) for row in rows]), 1
    g0, g1 = gutter
    middle = (g0 + g1) / 2
    out: list[tuple[float, float, str]] = []
    left: list[tuple[float, float, str]] = []
    right: list[tuple[float, float, str]] = []
    columns = 1

    def flush():
        nonlocal columns, left, right
        if len(left) >= 2 and len(right) >= 2:
            columns = 2
        out.extend(left)
        if left and right:
            out.append((right[0][0], right[0][0], ""))
        out.extend(right)
        left, right = [], []

    for row in rows:
        top, bottom = row[0]["top"], max(w["bottom"] for w in row)
        # The gutter tolerates a few rows that reach into it, so only a phrase across its middle
        # makes a full-width row; a long sidebar line that ends inside it stays in its column.
        if any(x0 < middle < x1 for x0, x1 in _covered(row)):
            flush()
            out.append((top, bottom, _line(row)))
            continue
        left_words = [w for w in row if w["x1"] <= middle]
        right_words = [w for w in row if w["x0"] > middle]
        if left_words:
            left.append((top, bottom, _line(left_words)))
        if right_words:
            right.append((top, bottom, _line(right_words)))
    flush()
    return _join(out), columns


def _join(lines: list[tuple[float, float, str]]) -> str:
    """Join lines, leaving a blank line where the vertical gap suggests a new paragraph."""
    heights = [b - t for t, b, text in lines if text and b > t]
    typical = statistics.median(heights) if heights else 10.0
    out, previous_bottom = [], None
    for top, bottom, text in lines:
        if not text:
            out.append("")
            previous_bottom = None
            continue
        if previous_bottom is not None and top - previous_bottom > 0.9 * typical:
            out.append("")
        out.append(text)
        previous_bottom = bottom
    return "\n".join(out)
