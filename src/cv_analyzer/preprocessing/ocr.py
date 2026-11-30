"""Tesseract OCR fallback for pages without a text layer (thesis §1.4.1)."""
import functools
import statistics

LANGUAGES = "vie+eng"
DPI = 300
# Tesseract reads a round bullet as a symbol ("¢", "*", "«"), as "s", "e" or "o" (sometimes with
# high confidence), or as one or two letters with low confidence ("se"); real short words opening
# a line score about 90 or more.
_BULLET_LETTERS = frozenset("seo")
_BULLET_CONFIDENCE = 85.0


def _is_bullet(word: str, confidence: float) -> bool:
    if len(word) == 1 and (not word.isalnum() or word in _BULLET_LETTERS):
        return True
    return len(word) <= 2 and word.isalpha() and confidence < _BULLET_CONFIDENCE


@functools.lru_cache(maxsize=1)
def engine() -> str | None:
    """Tesseract version and language data in use, or None when OCR is unavailable."""
    try:
        import pytesseract
        installed = set(pytesseract.get_languages(config=""))
        if not set(LANGUAGES.split("+")) <= installed:
            return None
        return f"tesseract {pytesseract.get_tesseract_version()} {LANGUAGES}"
    except Exception:
        return None


def recognize(image) -> tuple[str, float]:
    """Text of a page image in reading order, and the mean word confidence (0-100)."""
    import pytesseract
    data = pytesseract.image_to_data(image, lang=LANGUAGES, config="--psm 3",
                                     output_type=pytesseract.Output.DICT)
    lines: dict[tuple[int, int, int], list[tuple[str, float]]] = {}
    confidences = []
    for i, word in enumerate(data["text"]):
        if not word.strip():
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        confidence = float(data["conf"][i])
        lines.setdefault(key, []).append((word, confidence))
        if confidence >= 0:
            confidences.append(confidence)
    out, previous = [], None
    for key in sorted(lines):
        if previous is not None and key[:2] != previous[:2]:
            out.append("")
        words = [word for word, _ in lines[key]]
        if len(words) > 1 and _is_bullet(*lines[key][0]):
            words[0] = "•"
        out.append(" ".join(words))
        previous = key
    return "\n".join(out), statistics.fmean(confidences) if confidences else 0.0
