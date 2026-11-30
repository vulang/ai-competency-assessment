"""Tesseract OCR fallback for pages without a text layer (thesis §1.4.1)."""
import functools
import statistics

LANGUAGES = "vie+eng"
DPI = 300
# What Tesseract makes of a round bullet: a one-character word opening the line.
_BULLET_READINGS = frozenset("•·*«»©®°eso")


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
    lines: dict[tuple[int, int, int], list[str]] = {}
    confidences = []
    for i, word in enumerate(data["text"]):
        if not word.strip():
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(word)
        confidence = float(data["conf"][i])
        if confidence >= 0:
            confidences.append(confidence)
    out, previous = [], None
    for key in sorted(lines):
        if previous is not None and key[:2] != previous[:2]:
            out.append("")
        words = lines[key]
        if len(words) > 1 and words[0] in _BULLET_READINGS:
            words = ["•", *words[1:]]
        out.append(" ".join(words))
        previous = key
    return "\n".join(out), statistics.fmean(confidences) if confidences else 0.0
