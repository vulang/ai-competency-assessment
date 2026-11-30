"""PII detection and replacement (thesis §2.4.3).

Detected values are replaced by type tokens ([NAME], [EMAIL], ...). The replaced values are
returned separately so the caller can store them in the PII vault; they must never be written
next to the de-identified text.

Detection favours recall: overlapping detections are merged into one span, and a span is
replaced if any detector fires. Contact details of referees are third-party PII and are removed
the same way as the candidate's own.
"""
import re
import threading
from dataclasses import dataclass

from . import names
from .normalize import fold
from .sections import heading_label, headings, section_at, segment

TYPES = ("EMAIL", "URL", "PHONE", "ID_NUMBER", "DOB", "ADDRESS", "NAME", "DEMOGRAPHIC")
_PRIORITY = {t: i for i, t in enumerate(TYPES)}
_CONTACT_SECTIONS = {"HEADER", "PERSONAL", "REFERENCES"}


@dataclass(frozen=True)
class Candidate:
    start: int
    end: int
    type: str
    detector: str


@dataclass(frozen=True)
class Replacement:
    type: str
    token: str
    start: int  # offsets of the token in the de-identified text
    end: int
    value: str
    detector: str

    def as_dict(self) -> dict:
        return {"type": self.type, "token": self.token, "start": self.start, "end": self.end,
                "value": self.value, "detector": self.detector}


def token_for(entity_type: str) -> str:
    return f"[{entity_type}]"


# ── value boundaries for "Label: value" fields ────────────────────────────────────────────
_FIELD_KEYS = (r"email|e-mail|mail|sđt|sdt|đt|điện thoại|di động|phone|mobile|tel|zalo|địa chỉ|address|ngày sinh|"
               r"dob|date of birth|linkedin|github|website|web|giới tính|gender|quốc tịch|nationality|cccd|cmnd")
_NEXT_FIELD = re.compile(r"[\s,]+(?=(?:" + _FIELD_KEYS + r")\s*[:：])", re.I)
_VALUE_STOP = re.compile(r"\s*(?:[|•·;\t]|\s[-–]\s(?=[^\s:]{1,20}\s?[:：]))")


def _value_end(text: str, start: int) -> int:
    line_end = text.find("\n", start)
    line_end = len(text) if line_end < 0 else line_end
    segment_text = text[start:line_end]
    cut = len(segment_text)
    for pattern in (_VALUE_STOP, _NEXT_FIELD):
        match = pattern.search(segment_text)
        if match:
            cut = min(cut, match.start())
    end = start + cut
    while end > start and text[end - 1] in " ,.;:-–":
        end -= 1
    return end


# ── contact details ───────────────────────────────────────────────────────────────────────
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+\s?(?:[(\[{]?@|\(at\)|\[at\])\s?[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}(?![\w-])", re.I)
_URL_TAIL = r"[^\s<>()\[\]{}\"',;|]*"
_URL = re.compile(r"(?:https?://|www\.)" + _URL_TAIL, re.I)
_PROFILE = re.compile(
    r"(?<![\w@.])(?:[\w-]+\.)*(?:linkedin\.com|github\.com|github\.io|gitlab\.com|facebook\.com|fb\.com|fb\.me|"
    r"twitter\.com|x\.com|instagram\.com|behance\.net|dribbble\.com|kaggle\.com|medium\.com|youtube\.com|"
    r"huggingface\.co|scholar\.google\.com|orcid\.org|researchgate\.net|t\.me|zalo\.me|leetcode\.com|"
    r"stackoverflow\.com|tiktok\.com|vercel\.app|netlify\.app|herokuapp\.com|wordpress\.com|blogspot\.com|"
    r"notion\.site|substack\.com)(?:/" + _URL_TAIL + ")?", re.I)
# Bare domains; .io, .net, .ai and .js are left out because tool names use them (Socket.io, ASP.NET).
_BARE_DOMAIN = re.compile(r"(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:com|vn|org|edu|me|dev|app|info|site|online|tech|xyz|page)"
                          r"(?:\.vn)?(?:/" + _URL_TAIL + r")?(?![\w-])", re.I)
_HANDLE = re.compile(r"\b(?:github|gitlab|linkedin|facebook|fb|twitter|instagram|kaggle|skype|telegram|tiktok|behance)"
                     r"\s*[:：]\s*(@?[\w.\-/]{2,80})", re.I)
_LINKEDIN_PATH = re.compile(r"(?<![\w/])/in/[\w%-]+/?", re.I)

_PHONE_KEY = (r"\b(?:sđt|sdt|đt|dt|điện thoại|dien thoai|di động|di dong|số điện thoại|phone|mobile|tel|telephone|"
              r"cell|hotline|zalo|whatsapp|viber)\b")
_PHONE = re.compile(r"(?<![\w+(])(?:\+|\(\+?)?\d[\d \t().\-]{6,22}\d(?!\w)")
_PHONE_KEYED = re.compile(_PHONE_KEY + r"\s*(?:\([^)\n]{0,20}\))?\s*[:.]?\s*((?:\+|\(\+)?\d[\d .\-()]{5,22}\d)", re.I)
_YEARS = re.compile(r"(?:(?:19|20)\d{2}\s*[-–./]?\s*)+")


def _is_phone(raw: str, keyed: bool) -> bool:
    digits = re.sub(r"\D", "", raw)
    if _YEARS.fullmatch(raw.strip()):
        return False
    if raw.lstrip("(").startswith("+"):
        return 8 <= len(digits) <= 15
    if digits.startswith("84") and len(digits) == 11:
        return True
    if digits.startswith("0") and len(digits) in (10, 11):
        return True
    return keyed and 8 <= len(digits) <= 12


def _best_phone(text: str, start: int, end: int, keyed: bool) -> tuple[int, int] | None:
    """Longest run of digit groups inside text[start:end] that is a valid phone number."""
    groups = [(m.start() + start, m.end() + start) for m in re.finditer(r"\d+", text[start:end])]
    best = None
    for i in range(len(groups)):
        s = groups[i][0]
        for prefix in ("(+", "+", "("):
            if s - len(prefix) >= start and text[s - len(prefix):s] == prefix:
                s -= len(prefix)
                break
        for j in range(len(groups) - 1, i - 1, -1):
            e = groups[j][1]
            if _is_phone(text[s:e], keyed):
                if best is None or e - s > best[1] - best[0]:
                    best = (s, e)
                break
    return best


_ID_KEY = (r"\b(?:cccd|cmnd|cmt|căn cước(?: công dân)?|chứng minh(?: nhân dân| thư)?|số định danh(?: cá nhân)?|"
           r"mã định danh|id card|national id|identity card|citizen id|passport(?: no\.?| number)?|hộ chiếu|mssv|msv|"
           r"mã số sinh viên|mã sinh viên|student id|student number|mã số thuế|mst|tax code|số tài khoản|stk|"
           r"bank account|account number|số bhxh|bhxh)\b")
_ID_KEYED = re.compile(_ID_KEY + r"\s*(?:số|no\.?|number|#)?\s*[:：]?\s*([A-Z]{0,2}\d[\d .\-]{4,20}\d)", re.I)
_CCCD = re.compile(r"(?<![\d.,])0\d{2}(?:[ .]?\d{3}){3}(?![\d.,])")

_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE = (r"(?:\d{1,2}\s*[/.\-]\s*\d{1,2}\s*[/.\-]\s*(?:19|20)\d{2}"
         r"|(?:19|20)\d{2}\s*[/.\-]\s*\d{1,2}\s*[/.\-]\s*\d{1,2}"
         r"|(?:ngày\s+)?\d{1,2}\s+tháng\s+\d{1,2},?\s+năm\s+(?:19|20)\d{2}"
         r"|\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTHS + r",?\s+(?:19|20)\d{2}"
         r"|" + _MONTHS + r"\s+\d{1,2}(?:st|nd|rd|th)?,?\s+(?:19|20)\d{2})")
_DATE_RE = re.compile(r"(?<!\d)" + _DATE + r"(?!\d)", re.I)
_DOB_KEYED = re.compile(r"\b(?:ngày sinh|ngày tháng năm sinh|ngày, tháng, năm sinh|sinh ngày|năm sinh|sinh năm|"
                        r"date of birth|birth date|birthdate|birthday|dob|d\.o\.b\.?|born(?: on| in)?)"
                        r"\s*[:：]?\s*(" + _DATE + r"|(?:19|20)\d{2})", re.I)
_AGE = re.compile(r"\b(?:tuổi|age)\s*[:：]\s*(\d{1,2})\b", re.I)

_ADDRESS_KEYED = re.compile(
    r"(?:^|(?<=[\s|•·;,]))(?:địa chỉ(?: liên hệ| thường trú| tạm trú| hiện tại| nhà)?|nơi ở(?: hiện tại| hiện nay)?|"
    r"chỗ ở(?: hiện tại)?|quê quán|nguyên quán|hộ khẩu(?: thường trú)?|thường trú|tạm trú|nơi sinh|address|"
    r"home address|current address|permanent address|location|hometown|place of birth|residence)\s*[:：]\s*",
    re.I | re.M)
_ADMIN = re.compile(r"\b(?:số nhà|ngõ|ngách|hẻm|kiệt|đường|phố|phường|xã|thị trấn|thị xã|quận|huyện|tỉnh|"
                    r"thành phố|tp|tx|ward|district|street|road|province|city|dist|str)\b\.?"
                    r"|(?<![\w.])[PQH]\.\s?\d{1,2}\b|\bTP\.?\s?HCM\b|\bHCMC\b", re.I)
_INSTITUTION_WORDS = re.compile(r"\b(?:trường|đại học|học viện|cao đẳng|university|college|institute|academy|"
                                r"công ty|company|corp|jsc)\b", re.I)
_SEGMENT_SPLIT = re.compile(r"\s*(?:\||•|·|;|\t)\s*")
_COUNTRIES = {"viet nam", "vietnam", "vn"}

_DEMOGRAPHIC_KEYED = re.compile(r"\b(?:giới tính|gender|sex|tình trạng hôn nhân|hôn nhân|marital status|tôn giáo|religion|"
                                r"dân tộc|ethnicity|quốc tịch|nationality)\s*[:：]\s*", re.I)


def _for_folded(pattern: re.Pattern) -> re.Pattern:
    """The pattern for fold()ed text, which keeps offsets: an OCR'd label that lost a diacritic
    ("Địa chi" for "Địa chỉ") still introduces its value. The patterns are case-insensitive and
    use no upper-case escapes, so folding changes only their letters."""
    return re.compile(fold(pattern.pattern), pattern.flags)


_PHONE_KEYED, _ID_KEYED, _DOB_KEYED, _ADDRESS_KEYED, _DEMOGRAPHIC_KEYED = map(
    _for_folded, (_PHONE_KEYED, _ID_KEYED, _DOB_KEYED, _ADDRESS_KEYED, _DEMOGRAPHIC_KEYED))


def _contact_candidates(text: str, sections) -> list[Candidate]:
    found: list[Candidate] = []
    folded = fold(text)

    def add(start: int, end: int, kind: str, detector: str):
        while end > start and text[end - 1] in ".,;:)]}":
            if text[end - 1] == ")" and "(" in text[start:end]:
                break
            end -= 1
        if end > start:
            found.append(Candidate(start, end, kind, detector))

    for m in _EMAIL.finditer(text):
        add(m.start(), m.end(), "EMAIL", "regex:email")
    for pattern in (_URL, _PROFILE, _BARE_DOMAIN, _LINKEDIN_PATH):
        for m in pattern.finditer(text):
            add(m.start(), m.end(), "URL", "regex:url")
    for m in _HANDLE.finditer(text):
        if section_at(sections, m.start()) in _CONTACT_SECTIONS:
            add(m.start(1), m.end(1), "URL", "regex:handle")
    for m in _PHONE_KEYED.finditer(folded):
        span = _best_phone(text, m.start(1), m.end(1), keyed=True)
        if span:
            add(*span, "PHONE", "regex:phone")
    for m in _PHONE.finditer(text):
        span = _best_phone(text, m.start(), m.end(), keyed=False)
        if span:
            add(*span, "PHONE", "regex:phone")
    for m in _ID_KEYED.finditer(folded):
        add(m.start(1), m.end(1), "ID_NUMBER", "regex:id")
    for m in _CCCD.finditer(text):
        add(m.start(), m.end(), "ID_NUMBER", "regex:id")
    for m in _DOB_KEYED.finditer(folded):
        add(m.start(1), m.end(1), "DOB", "regex:dob")
    for m in _AGE.finditer(text):
        add(m.start(1), m.end(1), "DOB", "regex:age")
    for m in _DATE_RE.finditer(text):
        if section_at(sections, m.start()) in {"HEADER", "PERSONAL"}:
            add(m.start(), m.end(), "DOB", "context:header-date")
    for m in _ADDRESS_KEYED.finditer(folded):
        add(m.end(), _value_end(text, m.end()), "ADDRESS", "regex:address")
    for m in _DEMOGRAPHIC_KEYED.finditer(folded):
        add(m.end(), _value_end(text, m.end()), "DEMOGRAPHIC", "regex:demographic")
    found.extend(_header_addresses(text, sections))
    return found


def _header_addresses(text: str, sections) -> list[Candidate]:
    found = []
    offset = 0
    for line in text.split("\n"):
        if section_at(sections, offset) in {"HEADER", "PERSONAL"} and not heading_label(line):
            for part in _segments(line, offset):
                start, end, value = part
                folded = fold(value)
                is_place_list = all(p.strip(" .") in names.NOT_PERSON or p.strip(" .") in _COUNTRIES
                                    for p in folded.split(",")) and folded.strip()
                if "@" in value or _INSTITUTION_WORDS.search(value) or len(value.split()) > 12:
                    continue
                if ":" in value:  # "Label: value" fields are handled by the keyed detectors
                    continue
                if _ADMIN.search(value) or is_place_list:
                    found.append(Candidate(start, end, "ADDRESS", "context:header-address"))
        offset += len(line) + 1
    return found


def _segments(line: str, offset: int):
    position = 0
    for piece in _SEGMENT_SPLIT.split(line):
        index = line.find(piece, position)
        if piece.strip() and index >= 0:
            lead = len(piece) - len(piece.lstrip())
            yield offset + index + lead, offset + index + len(piece.rstrip()), piece.strip()
            position = index + len(piece)


# ── names ─────────────────────────────────────────────────────────────────────────────────
_WORD = re.compile(r"[^\W\d_]+")
_NAME_KEYED = re.compile(
    r"(?:^|(?<=[|•·;]))[ ]*(?:họ và tên|họ tên|họ & tên|tên|full name|name|tên ứng viên|ứng viên|candidate|"
    r"người tham chiếu|người giới thiệu|người liên hệ|người hướng dẫn|giảng viên hướng dẫn|reference|referee|"
    r"contact person|supervisor|mentor|advisor|quản lý trực tiếp|line manager|manager)\s*[:：]\s*", re.I | re.M)
_TITLE = re.compile(r"(?<![\w.])(?:(?:PGS|GS)\.?\s?TS\.|TS\.|ThS\.|KS\.|BS\.|NCS\.|(?:Assoc\.?\s)?Prof\.?|Dr\.?|"
                    r"Mr\.?|Mrs\.?|Ms\.?|Miss)\s+")
_HONORIFIC = re.compile(r"(?<![\w])(?:Anh|Chị|Ông|Bà|Thầy|Cô)\s+")
_NOT_NAME_WORDS = frozenset(fold(w) for w in """
curriculum vitae cv resume sơ yếu lý lịch hồ sơ ứng tuyển engineer developer intern internship analyst scientist
student sinh viên kỹ sư kĩ sư lập trình viên chuyên viên nhân viên thực tập data ai ml machine learning software
manager designer researcher specialist consultant tester qa devops fullstack full-stack backend frontend web
mobile research assistant trợ giảng giảng viên lecturer teacher giáo viên position vị trí ứng tuyển applicant
deep artificial intelligence python java computer science technology information
corporation corp company co ltd jsc inc llc group technologies software solutions systems bank ngân hàng
university college institute academy school trường đại học học viện công ty tập đoàn
""".split())
_STREET_CONTEXT = re.compile(r"(?:đường|phố|trường|thpt|thcs|th|đại học|đh|học viện|quận|phường|street|st\.|"
                             r"university|school|tp\.?|thành phố)\s*$", re.I)


def _words(text: str, start: int, end: int) -> list[tuple[int, int]]:
    return [(m.start() + start, m.end() + start) for m in _WORD.finditer(text[start:end])]


def _capitalized_run(text: str, start: int, limit: int, max_words: int) -> tuple[int, int] | None:
    """Span of up to max_words consecutive capitalized words starting at start (single spaces apart)."""
    position, words = start, []
    while len(words) < max_words:
        m = _WORD.match(text, position)
        if not m or m.end() > limit or not names.is_capitalized(m.group()):
            break
        words.append((m.start(), m.end()))
        if m.end() < len(text) and text[m.end()] == " " and m.end() + 1 < limit:
            position = m.end() + 1
        else:
            break
    return (words[0][0], words[-1][1]) if words else None


_NAME_KEYED = _for_folded(_NAME_KEYED)


def _name_candidates(text: str, sections) -> list[Candidate]:
    found: list[Candidate] = []
    folded = fold(text)
    for m in _NAME_KEYED.finditer(folded):
        run = _capitalized_run(text, _skip_title(text, m.end()), _value_end(text, m.end()), 6)
        if run:
            found.append(Candidate(*run, "NAME", "regex:name-field"))
    for m in _TITLE.finditer(text):
        run = _capitalized_run(text, m.end(), len(text), 5)
        if run:
            found.append(Candidate(*run, "NAME", "regex:title"))
    for m in _HONORIFIC.finditer(text):
        if section_at(sections, m.start()) in {"PERSONAL", "REFERENCES"}:
            run = _capitalized_run(text, m.end(), len(text), 5)
            if run:
                found.append(Candidate(*run, "NAME", "regex:honorific"))
    header = _header_name(text, sections)
    if header:
        found.append(header)
    found.extend(_gazetteer_names(text))
    found.extend(_ner_names(text, sections))
    return found


def _skip_title(text: str, position: int) -> int:
    m = _TITLE.match(text, position)
    return m.end() if m else position


def _header_name(text: str, sections) -> Candidate | None:
    """The CV owner's name is usually the first short title-case line."""
    offset, seen = 0, 0
    for line in text.split("\n"):
        stripped = line.strip()
        if section_at(sections, offset) != "HEADER" or seen >= 4:
            return None
        if stripped:
            seen += 1
            words = stripped.split()
            folded = {fold(w.strip(".,")) for w in words}
            if (2 <= len(words) <= 5 and not re.search(r"[\d@:/|]", stripped)
                    and all(names.is_capitalized(w) for w in words) and not folded & _NOT_NAME_WORDS
                    and all(_WORD.fullmatch(w) for w in words) and fold(stripped) not in names.NOT_PERSON):
                start = offset + line.index(stripped)
                return Candidate(start, start + len(stripped), "NAME", "context:header-name")
        offset += len(line) + 1
    return None


def _gazetteer_names(text: str) -> list[Candidate]:
    found = []
    offset = 0
    for line in text.split("\n"):
        tokens = list(_WORD.finditer(line))
        runs, run = [], []
        for token in tokens:
            if names.is_capitalized(token.group()) and (not run or line[run[-1].end():token.start()] == " "):
                run.append(token)
            else:
                if len(run) >= 2:
                    runs.append(run)
                run = [token] if names.is_capitalized(token.group()) else []
        if len(run) >= 2:
            runs.append(run)
        for run in runs:
            found.extend(_names_in_run(line, offset, run))
        offset += len(line) + 1
    return found


def _names_in_run(line: str, offset: int, run) -> list[Candidate]:
    blocked = [False] * len(run)
    for size in range(min(5, len(run)), 1, -1):
        for i in range(len(run) - size + 1):
            if fold(" ".join(t.group() for t in run[i:i + size])) in names.NOT_PERSON:
                blocked[i:i + size] = [True] * size
    found, i = [], 0
    while i < len(run):
        for size in range(min(5, len(run) - i), 1, -1):
            window = run[i:i + size]
            if any(blocked[i:i + size]) or not names.looks_vietnamese_name([t.group() for t in window]):
                continue
            if _STREET_CONTEXT.search(line[:window[0].start()]) or line[window[-1].end():].lstrip().startswith(":"):
                continue
            # Extend over further given names missing from the gazetteer (Lò Thị Mếnh).
            while (size < 5 and i + size < len(run) and not blocked[i + size]
                   and names.may_continue_name(run[i + size].group())):
                size += 1
            window = run[i:i + size]
            found.append(Candidate(offset + window[0].start(), offset + window[-1].end(), "NAME", "gazetteer"))
            i += size - 1
            break
        i += 1
    return found


_ner = None
# The service handles requests on a thread pool; the tagger is not documented as thread-safe.
_NER_LOCK = threading.Lock()


def _ner_tagger():
    global _ner
    with _NER_LOCK:
        if _ner is None:
            from underthesea import ner
            _ner = ner
    return _ner


def _ner_names(text: str, sections) -> list[Candidate]:
    """Person entities from underthesea's Vietnamese CRF tagger, filtered for precision."""
    tagger = _ner_tagger()
    found = []
    offset = 0
    for line in text.split("\n"):
        # The tagger mistakes upper-case headings for names; the gazetteer covers upper-case names.
        if line.upper() != line and re.search(r"[^\W\d_]+ [^\W\d_]+", line) and any(
                names.is_capitalized(w) for w in _WORD.findall(line)[1:]):
            section = section_at(sections, offset)
            for start, end in _ner_person_spans(tagger, line):
                words = line[start:end].split(" ")
                if not 1 <= len(words) <= 5 or not all(_WORD.fullmatch(w) and names.is_capitalized(w) for w in words):
                    continue
                if fold(" ".join(words)) in names.NOT_PERSON or {fold(w) for w in words} & _NOT_NAME_WORDS:
                    continue
                if _STREET_CONTEXT.search(line[:start]) or line[end:].lstrip().startswith((":", "：")):
                    continue  # street/school names, and field labels such as "Passport No:"
                vietnamese = any(names.is_surname(w) or names.is_given(w) for w in words)
                if (vietnamese and len(words) >= 2) or (section in _CONTACT_SECTIONS and len(words) >= 2):
                    found.append(Candidate(offset + start, offset + end, "NAME", "ner"))
        offset += len(line) + 1
    return found


def _ner_person_spans(tagger, line: str) -> list[tuple[int, int]]:
    spans, cursor, current = [], 0, None
    try:
        with _NER_LOCK:
            tagged = tagger(line)
    except Exception:  # The tagger is a best-effort extra detector; rules still apply.
        return []
    for item in tagged:
        word, tag = item[0], item[-1]
        index = line.find(word, cursor)
        if index < 0:
            current = None
            continue
        cursor = index + len(word)
        if tag == "B-PER" or (tag == "I-PER" and current is None):
            if current:
                spans.append(current)
            current = [index, cursor]
        elif tag == "I-PER" and current is not None:
            current[1] = cursor
        else:
            if current:
                spans.append(current)
            current = None
    if current:
        spans.append(current)
    result = []
    for start, end in spans:
        title = _TITLE.match(line, start)
        if title and title.end() < end:
            start = title.end()
        result.append((start, end))
    return result


def _propagate_names(text: str, found: list[Candidate]) -> list[Candidate]:
    """Find every other occurrence of a detected name, with or without diacritics or reordered."""
    folded = fold(text)
    variants = set()
    for candidate in found:
        if candidate.type != "NAME":
            continue
        words = _WORD.findall(text[candidate.start:candidate.end])
        # Spread only reliable detections: one wrong tagger guess must not erase a common phrase.
        if len(words) < 2 or (candidate.detector == "ner" and not names.looks_vietnamese_name(words)):
            continue
        forms = [words, words[1:] + words[:1], [words[-1], words[0]], [words[0], words[-1]]]
        for form in forms:
            if len(form) >= 2:
                variants.add(fold(" ".join(form)))
    extra = []
    for variant in sorted(variants, key=len, reverse=True):
        pattern = re.compile(r"(?<![^\W_])" + r"\s+".join(map(re.escape, variant.split())) + r"(?![^\W_])")
        for m in pattern.finditer(folded):
            extra.append(Candidate(m.start(), m.end(), "NAME", "propagation"))
    return extra


# ── merge and replace ─────────────────────────────────────────────────────────────────────
def detect(text: str) -> list[Candidate]:
    """All PII spans in text, merged so that none overlap."""
    sections = segment(text)
    spans = [(start, end) for _, _, start, end in headings(text)]

    def outside_headings(found: list[Candidate]) -> list[Candidate]:
        return [c for c in found if not any(c.start < end and c.end > start for start, end in spans)]

    candidates = outside_headings(_contact_candidates(text, sections) + _name_candidates(text, sections))
    candidates += outside_headings(_propagate_names(text, candidates))
    merged = _merge(candidates)
    return _merge(merged + outside_headings(_repeat_identifiers(text, merged)))


def _merge(candidates: list[Candidate]) -> list[Candidate]:
    merged: list[Candidate] = []
    for candidate in sorted(candidates, key=lambda c: (c.start, -c.end, _PRIORITY[c.type])):
        if merged and candidate.start < merged[-1].end:
            last = merged[-1]
            winner = last if _PRIORITY[last.type] <= _PRIORITY[candidate.type] else candidate
            merged[-1] = Candidate(last.start, max(last.end, candidate.end), winner.type, winner.detector)
        else:
            merged.append(candidate)
    return merged


_IDENTIFYING = {"EMAIL", "PHONE", "URL", "ID_NUMBER", "NAME"}


def _repeat_identifiers(text: str, spans: list[Candidate]) -> list[Candidate]:
    """Every other exact occurrence of a replaced identifier, so no replaced value survives elsewhere.

    Addresses are excluded: their place names legitimately recur (a city in a school's name).
    """
    lowered, extra = text.lower(), []
    values = {text[s.start:s.end].strip().lower(): s.type for s in spans if s.type in _IDENTIFYING}
    for value, kind in values.items():
        if len(value) < 6 or (kind == "NAME" and " " not in value):
            continue
        start = lowered.find(value)
        while start >= 0:
            end = start + len(value)
            if not (start and lowered[start - 1].isalnum()) and not (end < len(lowered) and lowered[end].isalnum()):
                extra.append(Candidate(start, end, kind, "propagation"))
            start = lowered.find(value, start + 1)
    return extra


def deidentify(text: str) -> tuple[str, list[Replacement]]:
    """Replace PII with type tokens; return the new text and what was replaced, in order."""
    parts, replacements, cursor, length = [], [], 0, 0
    for span in detect(text):
        parts.append(text[cursor:span.start])
        length += span.start - cursor
        token = token_for(span.type)
        replacements.append(Replacement(span.type, token, length, length + len(token),
                                        text[span.start:span.end], span.detector))
        parts.append(token)
        length += len(token)
        cursor = span.end
    parts.append(text[cursor:])
    return "".join(parts), replacements
