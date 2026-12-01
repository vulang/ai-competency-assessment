"""Locate an LLM's evidence quote in the stored CV text.

LLMs copy text imperfectly: they change line breaks to spaces, drop or add closing punctuation, wrap
the quote in quotation marks, or elide the middle with "...". Offsets always come from the stored
text, so a quote that cannot be found is dropped rather than approximated.
"""
import re
import unicodedata

MIN_QUOTE_CHARS = 4
MAX_ELISION_GAP = 400
_TRIM = " \t\r\n\"'“”‘’«»`"
_ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…|\[\.\.\.\])\s*")


def _pattern(fragment: str) -> re.Pattern | None:
    words = fragment.split()
    if not words:
        return None
    # Whitespace in the quote matches any whitespace run; trailing punctuation is optional.
    body = r"\s+".join(re.escape(w) for w in words)
    body = re.sub(r"(\\?[.,;:!?)\]])$", r"\1?", body)
    return re.compile(body, re.IGNORECASE)


def locate(text: str, quote: str) -> tuple[int, int] | None:
    """Half-open (start, end) of the quote in text, or None. The first occurrence wins."""
    quote = unicodedata.normalize("NFC", quote or "").strip(_TRIM)
    if len(quote.replace(" ", "")) < MIN_QUOTE_CHARS:
        return None
    position = text.find(quote)
    if position >= 0:
        return position, position + len(quote)
    fragments = [f.strip(_TRIM) for f in _ELLIPSIS.split(quote)]
    fragments = [f for f in fragments if f]
    if not fragments:
        return None
    for match in _iter_first(text, fragments[0]):
        start, end = match.start(), match.end()
        for fragment in fragments[1:]:
            pattern = _pattern(fragment)
            following = pattern.search(text, end) if pattern else None
            if following is None or following.start() - end > MAX_ELISION_GAP:
                break
            end = following.end()
        else:
            while end > start and text[end - 1].isspace():
                end -= 1
            return start, end
    return None


def _iter_first(text: str, fragment: str):
    pattern = _pattern(fragment)
    return pattern.finditer(text) if pattern else iter(())


def section_label(sections: list[dict], position: int) -> str:
    for section in sections:
        if section["start"] <= position < section["end"]:
            return section["label"]
    return sections[-1]["label"] if sections else "HEADER"
