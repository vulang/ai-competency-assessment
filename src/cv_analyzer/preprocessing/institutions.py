"""Spans of school and company names for the proxy-sensitivity configuration (thesis §1.3.4, §3.10).

Institution names are not removed from the de-identified text; their offsets are stored so that
experiments can compare models with and without them (mask_institutions). Vietnamese names are
often sentence case ("Đại học Bách khoa Hà Nội"), so a Vietnamese name runs from its trigger word
to the end of the phrase (comma, bracket, dash, year or line end), at most 12 words.
"""
import re

_VI_SCHOOL = r"(?:Trường\s+)?(?:Đại\s+học|Đại\s+Học|ĐẠI\s+HỌC|ĐH|Học\s+viện|Học\s+Viện|HỌC\s+VIỆN|Cao\s+đẳng|Cao\s+Đẳng|CAO\s+ĐẲNG|THPT|THCS|Trung\s+học\s+phổ\s+thông)"
_VI_COMPANY = r"(?:Công\s+ty|Công\s+Ty|CÔNG\s+TY|Cty|Tập\s+đoàn|Tập\s+Đoàn|TẬP\s+ĐOÀN|Ngân\s+hàng|Ngân\s+Hàng)"
_PHRASE_END = re.compile(r"[,;(\[|•\n]|\s[-–—]\s|\s(?:19|20)\d{2}\b|\s(?:GPA|CPA|Chuyên ngành|Ngành|Major|Khóa|"
                         r"from|tháng)\b|:")
_VI_TRIGGER = re.compile(r"(?<![\w])(" + _VI_SCHOOL + r"|" + _VI_COMPANY + r")\s+")
_CAP = r"[A-ZĐÀ-ỸÂĂÊÔƠƯ][\w&.'-]*"
_EN_SCHOOL = re.compile(r"(?:(?:" + _CAP + r"\s+){0,5}(?:University|Institute|College|Academy|Polytechnic|"
                        r"High School|School)(?:\s+of(?:\s+(?:" + _CAP + r"|and|&))+)?)")
_EN_COMPANY = re.compile(r"(?:" + _CAP + r"\s+){1,5}(?:JSC|Corp\.?|Corporation|Co\.,?\s?Ltd\.?|Ltd\.?|Inc\.?|LLC|"
                         r"Group|Company|Technologies|Technology\s+JSC)(?![\w])")


def find_institutions(text: str) -> list[dict]:
    spans = []
    for m in _VI_TRIGGER.finditer(text):
        kind = "COMPANY" if re.match(_VI_COMPANY, m.group(1)) else "SCHOOL"
        rest = text[m.end():]
        stop = _PHRASE_END.search(rest)
        tail = rest[:stop.start()] if stop else rest
        words = tail.split()[:12]
        if words:
            end = m.end() + rest.index(words[-1]) + len(words[-1])
            spans.append((m.start(), end, kind))
    for pattern, kind in ((_EN_SCHOOL, "SCHOOL"), (_EN_COMPANY, "COMPANY")):
        for m in pattern.finditer(text):
            if len(m.group().split()) >= 2:
                spans.append((m.start(), m.end(), kind))
    merged: list[list] = []
    for start, end, kind in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end, kind])
    return [{"type": kind, "start": start, "end": end} for start, end, kind in merged]


def mask_institutions(text: str, spans: list[dict], types=("SCHOOL",)) -> str:
    """Replace institution spans of the given types with [SCHOOL] or [COMPANY]."""
    out, cursor = [], 0
    for span in sorted(spans, key=lambda s: s["start"]):
        if span["type"] in types and span["start"] >= cursor:
            out.append(text[cursor:span["start"]])
            out.append(f"[{span['type']}]")
            cursor = span["end"]
    out.append(text[cursor:])
    return "".join(out)
