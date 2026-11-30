"""Rule-based section segmentation for Vietnamese and English CV headings (thesis §1.4.1).

A heading is a short standalone line whose folded text (lower case, no diacritics, no numbering
or trailing colon) is a known heading, optionally joined to a second known heading ("Kỹ năng &
Công cụ"). Inline "Label: value" lines are content, not headings, so a "Công nghệ: PyTorch" line
inside a project stays in that project (the same keyword is weaker evidence under Skills).
Text before the first heading is HEADER.
"""
import re
from dataclasses import dataclass

from .normalize import fold

LABELS = ("HEADER", "PERSONAL", "SUMMARY", "EDUCATION", "EXPERIENCE", "PROJECTS", "SKILLS", "CERTIFICATIONS",
          "ACTIVITIES", "AWARDS", "RESEARCH", "LANGUAGES", "INTERESTS", "REFERENCES")

_LEXICON = {
    "PERSONAL": """thong tin ca nhan|thong tin lien he|lien he|personal information|personal info|personal details|
        contact|contact information|contact details|thong tin""",
    "SUMMARY": """tom tat|gioi thieu|gioi thieu ban than|ve ban than|muc tieu|muc tieu nghe nghiep|dinh huong nghe nghiep|
        tong quan|ho so|summary|professional summary|profile|professional profile|about me|about|objective|
        career objective|career objectives|career goal|career goals""",
    "EDUCATION": """hoc van|trinh do hoc van|qua trinh hoc tap|trinh do chuyen mon|dao tao|education|academic background|
        educational background|academic qualifications|qualifications""",
    "EXPERIENCE": """kinh nghiem|kinh nghiem lam viec|kinh nghiem chuyen mon|kinh nghiem thuc tap|qua trinh cong tac|
        qua trinh lam viec|lich su cong tac|experience|work experience|working experience|professional experience|
        employment history|employment|work history|internship|internships|career history""",
    "PROJECTS": """du an|cac du an|du an tieu bieu|du an ca nhan|du an da tham gia|do an|projects|project|personal projects|
        academic projects|selected projects|key projects|project experience""",
    "SKILLS": """ky nang|ki nang|cac ky nang|ky nang chuyen mon|ky nang mem|ky nang ky thuat|ky nang cung|nang luc|
        skills|skill|technical skills|soft skills|hard skills|core competencies|competencies|skills summary|
        key skills|skill set|skillset""",
    "CERTIFICATIONS": """chung chi|chung nhan|bang cap|khoa hoc|cac khoa hoc|khoa hoc da hoan thanh|certifications|
        certification|certificates|certificate|licenses certifications|courses|training|trainings|
        online courses|professional development""",
    "ACTIVITIES": """hoat dong|hoat dong ngoai khoa|hoat dong tinh nguyen|hoat dong xa hoi|hoat dong doan hoi|
        activities|extracurricular activities|extra curricular activities|volunteer|volunteering|
        volunteer experience|leadership|leadership experience|community""",
    "AWARDS": """giai thuong|thanh tich|danh hieu|khen thuong|hoc bong|awards|honors|honours|achievements|
        awards honors|honors awards|scholarships""",
    "RESEARCH": """cong bo khoa hoc|cong trinh khoa hoc|bai bao|nghien cuu khoa hoc|publications|research|
        research experience|papers""",
    "LANGUAGES": "ngoai ngu|ngon ngu|trinh do ngoai ngu|languages|language|language skills",
    "INTERESTS": "so thich|interests|hobbies|hobbies interests",
    "REFERENCES": """nguoi tham chieu|nguoi gioi thieu|tham chieu|tham khao|references|reference|referees|referee""",
}
_HEADINGS = {
    phrase.strip(): label
    for label, phrases in _LEXICON.items()
    for phrase in re.split(r"[|\n]", phrases) if phrase.strip()
}
_NUMBERING = re.compile(r"^(?:[ivxlc]+|\d{1,2}|[a-z])\s*[.)\-:]\s+|^•\s*")
_JOINERS = re.compile(r"\s*(?:&|/|\+|,|\band\b|\bva\b|-|–)\s*")
_QUALIFIERS = re.compile(r"\s*(?:&|/|\+|,|\band\b|\bva\b)\s*")
_MAX_WORDS = 7


@dataclass(frozen=True)
class Section:
    label: str
    heading: str
    start: int
    body_start: int
    end: int

    def as_dict(self) -> dict:
        return {"label": self.label, "heading": self.heading, "start": self.start,
                "body_start": self.body_start, "end": self.end}


def heading_label(line: str) -> str | None:
    """Section label if the line is a heading, otherwise None."""
    stripped = line.strip()
    if not stripped or len(stripped) > 60 or len(stripped.split()) > _MAX_WORDS:
        return None
    if stripped.endswith("."):
        return None  # the end of a wrapped sentence ("training."), not a heading
    key = fold(stripped)
    key = _NUMBERING.sub("", key).strip()
    if key.endswith(":"):
        key = key[:-1]
    elif ":" in key:
        return None
    key = re.sub(r"[^\w&/+,\-– ]", " ", key)
    key = re.sub(r"\s+", " ", key).strip()
    for candidate in (key, key.replace("-", " ")):
        if candidate in _HEADINGS:
            return _HEADINGS[candidate]
    parts = [p for p in _JOINERS.split(key) if p]
    if 1 < len(parts) <= 3 and all(p in _HEADINGS for p in parts):
        return _HEADINGS[parts[0]]
    # "Kỹ năng & Công cụ": a known heading joined to a short qualifier (not a dash, which
    # also introduces job titles such as "Dự án – Hệ thống ABC").
    parts = [p for p in _QUALIFIERS.split(key) if p]
    if 1 < len(parts) <= 3 and parts[0] in _HEADINGS and all(len(p.split()) <= 2 for p in parts[1:]):
        return _HEADINGS[parts[0]]
    return None


def _upper(line: str) -> bool:
    letters = [c for c in line if c.isalpha()]
    return bool(letters) and all(c.isupper() for c in letters)


def headings(text: str) -> list[tuple[str, str, int, int]]:
    """(label, heading, start, end) of each heading in text; end is the end of its last line.

    A narrow sidebar can wrap an upper-case heading ("KỸ NĂNG CHUYÊN" / "MÔN"), so an upper-case
    line that is not a heading on its own is joined with a short upper-case line after it.
    """
    lines = text.split("\n")
    found, offset, index = [], 0, 0
    while index < len(lines):
        line = lines[index]
        label = heading_label(line)
        if label is not None:
            found.append((label, line.strip(), offset, offset + len(line)))
        elif index + 1 < len(lines) and _upper(line) and _upper(lines[index + 1]) \
                and len(lines[index + 1].split()) <= 2:
            joined = f"{line.strip()} {lines[index + 1].strip()}"
            label = heading_label(joined)
            if label is not None:
                end = offset + len(line) + 1 + len(lines[index + 1])
                found.append((label, joined, offset, end))
                offset, index = end + 1, index + 2
                continue
        offset += len(line) + 1
        index += 1
    return found


def segment(text: str) -> list[Section]:
    """Split text into sections that tile it from offset 0 to len(text)."""
    sections: list[Section] = []
    label, heading, start, body_start = "HEADER", "", 0, 0
    for found, line, offset, end in headings(text):
        if offset > start or heading:
            sections.append(Section(label, heading, start, body_start, offset))
        label, heading, start = found, line, offset
        body_start = min(end + 1, len(text))
    sections.append(Section(label, heading, start, body_start, len(text)))
    return [s for s in sections if s.end > s.start]


def section_at(sections: list[Section], position: int) -> str:
    for section in sections:
        if section.start <= position < section.end:
            return section.label
    return sections[-1].label if sections else "HEADER"
