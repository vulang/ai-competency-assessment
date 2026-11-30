"""Synthetic CVs with known PII and sections, for developing and checking preprocessing.

These are a reproducible development fixture, not evidence for the thesis: names, contacts and
content are generated, and the layouts are simpler than real CVs. PII recall reported for the
thesis must come from real, hand-labelled CVs in the same gold format (see evaluate.py).

The generator uses its own name lists, including names outside the detector's gazetteer, names
without diacritics, upper-case names and given-name-first order, so that the evaluation does not
only replay the detector's word lists.

Usage: python -m cv_analyzer.research.synthetic --out DIR [--count 50] [--seed 7]
"""
import argparse
import io
import json
import os
import random
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

SURNAMES = ["Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Huỳnh", "Phan", "Vũ", "Võ", "Đặng", "Bùi", "Đỗ", "Hồ", "Ngô",
            "Dương", "Lý", "Đào", "Trịnh", "Lâm", "Mai", "Tô", "Kiều", "Thân", "Lò", "Âu Dương", "Khổng"]
MIDDLE = ["Văn", "Thị", "Hữu", "Đức", "Minh", "Ngọc", "Thanh", "Quang", "Xuân", "Hoài", "Bảo", "Gia", "Khánh", "Thùy"]
GIVEN = ["An", "Bình", "Châu", "Dũng", "Giang", "Hà", "Hiếu", "Huy", "Khoa", "Linh", "Long", "Mai", "Nam", "Ngân",
         "Phúc", "Quân", "Sơn", "Thảo", "Trang", "Tú", "Vy", "Yến", "Khuê", "Ngữ", "Diệu", "Thiều", "Lam", "Đông"]
WESTERN = ["John Smith", "Sarah Miller", "David Chen", "Emily Brown", "Michael Lee"]
STREETS = ["Lê Lợi", "Nguyễn Văn Cừ", "Trần Duy Hưng", "Hùng Vương", "Võ Văn Tần", "Xuân Thủy", "Phạm Văn Đồng"]
WARDS = ["P. Bến Nghé", "Phường 4", "Phường Dịch Vọng Hậu", "P. Linh Trung", "Phường Hòa Khánh Bắc"]
DISTRICTS = ["Q.1", "Quận 5", "Cầu Giấy", "TP. Thủ Đức", "Quận Liên Chiểu", "Q. Bình Thạnh"]
CITIES = ["TP.HCM", "TP. Hồ Chí Minh", "Hà Nội", "Đà Nẵng", "Cần Thơ"]
SCHOOLS = ["Trường Đại học Bách khoa Hà Nội", "Trường Đại học Công nghệ Thông tin – ĐHQG TP.HCM",
           "Trường Đại học Tôn Đức Thắng", "Trường Đại học Khoa học Tự nhiên, ĐHQG TP.HCM",
           "Học viện Công nghệ Bưu chính Viễn thông", "Trường Đại học FPT", "Trường Đại học Cần Thơ",
           "Trường Đại học Bách khoa – Đại học Đà Nẵng", "Trường Đại học Nguyễn Tất Thành"]
HIGH_SCHOOLS = ["THPT chuyên Lê Quý Đôn", "THPT Chu Văn An", "THPT Trần Phú", "THPT Phan Châu Trinh"]
COMPANIES = ["Công ty Cổ phần VNG", "FPT Software", "Công ty TNHH Bosch Global Software Technologies", "Viettel AI",
             "Tiki Corporation", "Công ty Cổ phần MoMo", "KMS Technology", "Ngân hàng TMCP Kỹ thương Việt Nam"]
TOOLS = ["Python", "PyTorch", "TensorFlow", "scikit-learn", "Pandas", "SQL", "Power BI", "ChatGPT", "LangChain",
         "Hugging Face", "Docker", "ASP.NET Core", "Node.js", "Socket.io", "PhoBERT", "XGBoost", "Airflow", "Git"]

EXPERIENCE_VI = [
    "Xây dựng pipeline làm sạch dữ liệu bằng {t1} và {t2}, kiểm tra rò rỉ dữ liệu trước khi huấn luyện.",
    "Huấn luyện mô hình phân loại văn bản với {t1}, đạt F1 0.89 so với baseline TF-IDF 0.81.",
    "Triển khai chatbot hỗ trợ khách hàng dùng {t1}, giảm 30% thời gian phản hồi.",
    "Đánh giá thiên lệch của mô hình theo nhóm người dùng và đề xuất biện pháp giảm thiểu.",
    "Viết prompt và quy trình kiểm tra đầu ra của {t1} cho nhóm 5 người, có checklist đạo đức AI.",
    "Thiết kế dashboard {t1} theo dõi 10.000.000 bản ghi giao dịch mỗi tháng.",
]
EXPERIENCE_EN = [
    "Built a data cleaning pipeline with {t1} and {t2}; checked for leakage before training.",
    "Fine-tuned a {t1} classifier, reaching F1 0.89 against a 0.81 TF-IDF baseline.",
    "Deployed a customer-support assistant using {t1}, cutting response time by 30%.",
    "Audited model bias across user groups and documented mitigation options.",
    "Wrote prompts and output checks for {t1} used by a team of five, with an AI ethics checklist.",
    "Designed a {t1} dashboard tracking 10,000,000 transactions per month.",
]
PROJECTS_VI = [
    "Hệ thống gợi ý khóa học: dùng {t1}, so sánh với phương án cơ sở, công bố mã nguồn.",
    "Nhận dạng chữ viết tay tiếng Việt bằng {t1}; tăng cường dữ liệu và phân tích lỗi.",
    "Ứng dụng phát hiện tin giả dùng {t1} và {t2}, có giải thích bằng SHAP.",
]
PROJECTS_EN = [
    "Course recommender built with {t1}; compared against a popularity baseline and open-sourced.",
    "Vietnamese handwriting recognition with {t1}; data augmentation and error analysis.",
    "Fake-news detector using {t1} and {t2}, explained with SHAP.",
]
SUMMARY_VI = ["Sinh viên năm cuối ngành Khoa học máy tính, quan tâm đến học máy và ứng dụng AI có trách nhiệm.",
              "Kỹ sư dữ liệu với 2 năm kinh nghiệm xây dựng pipeline và mô hình dự báo."]
SUMMARY_EN = ["Final-year computer science student interested in machine learning and responsible AI.",
              "Data engineer with two years of experience building pipelines and forecasting models."]
HEADINGS = {
    "SUMMARY": (["Mục tiêu nghề nghiệp", "Giới thiệu bản thân", "Tóm tắt"], ["Summary", "Career Objective", "Profile"]),
    "EXPERIENCE": (["Kinh nghiệm làm việc", "Kinh nghiệm", "Quá trình công tác"], ["Work Experience", "Experience"]),
    "PROJECTS": (["Dự án", "Dự án tiêu biểu"], ["Projects", "Personal Projects"]),
    "EDUCATION": (["Học vấn", "Trình độ học vấn"], ["Education"]),
    "SKILLS": (["Kỹ năng", "Kỹ năng chuyên môn"], ["Skills", "Technical Skills"]),
    "CERTIFICATIONS": (["Chứng chỉ", "Khóa học"], ["Certifications", "Courses"]),
    "ACTIVITIES": (["Hoạt động ngoại khóa", "Hoạt động"], ["Activities", "Volunteering"]),
    "REFERENCES": (["Người tham chiếu"], ["References"]),
}
FORMATS = [("pdf", "single"), ("pdf", "sidebar"), ("scan", "single"), ("docx", "plain"), ("docx", "header"),
           ("docx", "table"), ("docx", "textbox")]


def fold(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


@dataclass
class CvSpec:
    id: str
    language: str
    output: str
    layout: str
    name: str
    header_lines: list[str]
    blocks: list[tuple[str, str, list[str]]]  # (label, heading, lines)
    sidebar_labels: set = field(default_factory=set)
    pii: list[dict] = field(default_factory=list)
    keep: list[str] = field(default_factory=list)

    def gold(self, file: str) -> dict:
        return {"id": self.id, "file": file, "format": self.output, "layout": self.layout,
                "language": self.language, "synthetic": True,
                "sections": [label for label, _, _ in self.ordered_blocks()], "pii": self.pii, "keep": self.keep}

    def ordered_blocks(self):
        """Blocks in reading order: sidebar sections first in sidebar layouts."""
        if self.layout not in ("sidebar", "table"):
            return self.blocks
        return ([b for b in self.blocks if b[0] in self.sidebar_labels]
                + [b for b in self.blocks if b[0] not in self.sidebar_labels])


def _phone(rng: random.Random) -> str:
    digits = "09" + "".join(rng.choice("0123456789") for _ in range(8))
    style = rng.randrange(5)
    if style == 0:
        return f"{digits[:4]} {digits[4:7]} {digits[7:]}"
    if style == 1:
        return f"{digits[:4]}.{digits[4:7]}.{digits[7:]}"
    if style == 2:
        return f"+84 {digits[1:4]} {digits[4:7]} {digits[7:]}"
    if style == 3:
        return f"(+84) {digits[1:]}"
    return digits


def _person(rng: random.Random) -> tuple[str, list[str]]:
    surname, given = rng.choice(SURNAMES), rng.choice(GIVEN)
    words = [surname] + rng.sample(MIDDLE, rng.choice([1, 1, 2])) + [given]
    return " ".join(words), words


def _probes_for_name(words: list[str]) -> list[str]:
    full = " ".join(words)
    return [full, " ".join(words[1:] + words[:1]), f"{words[-1]} {words[0]}"]


def make_spec(index: int, seed: int) -> CvSpec:
    rng = random.Random(seed * 1000 + index)
    output, layout = FORMATS[index % len(FORMATS)]
    language = ["vi", "en", "mixed"][rng.randrange(3)]
    heading_language = "en" if language == "en" else ("vi" if language == "vi" else rng.choice(["vi", "en"]))
    text_vi = language in ("vi", "mixed")
    name, words = _person(rng)
    style = rng.randrange(4)
    shown = {0: name, 1: name.upper(), 2: fold(name),
             3: " ".join(fold(w) for w in words[-1:] + words[1:-1] + words[:1])}[style]
    pii = [{"type": "NAME", "value": shown, "probes": list(dict.fromkeys([shown] + _probes_for_name(words)))}]
    login = fold(words[-1]).lower() + "." + fold(words[0]).lower().replace(" ", "")
    email = f"{login}{rng.randrange(90, 2005)}@{rng.choice(['gmail.com', 'outlook.com', 'st.uit.edu.vn'])}"
    phone = _phone(rng)
    handle = login.replace(".", "-")
    url = rng.choice([f"linkedin.com/in/{handle}-{rng.randrange(100, 999)}", f"https://github.com/{handle}",
                      f"{handle}.github.io"])
    street = f"{rng.randrange(1, 300)} {rng.choice(STREETS)}"
    address = f"Số {street}, {rng.choice(WARDS)}, {rng.choice(DISTRICTS)}, {rng.choice(CITIES)}"
    day, month, year = rng.randrange(1, 29), rng.randrange(1, 13), rng.randrange(1996, 2005)
    dob = rng.choice([f"{day:02d}/{month:02d}/{year}", f"{year}-{month:02d}-{day:02d}",
                      f"{day} tháng {month} năm {year}" if text_vi else f"{day} March {year}"])
    cccd = "0" + "".join(rng.choice("0123456789") for _ in range(11))
    pii += [
        {"type": "EMAIL", "value": email, "probes": [email, email.split("@")[0]]},
        {"type": "PHONE", "value": phone, "probes": [phone]},
        {"type": "URL", "value": url, "probes": [handle]},
        {"type": "ADDRESS", "value": address, "probes": [street]},
        {"type": "DOB", "value": dob, "probes": [dob]},
    ]
    vi_labels = text_vi and heading_language == "vi"
    phone_label, address_label = ("Điện thoại", "Địa chỉ") if vi_labels else ("Phone", "Address")
    dob_label = "Ngày sinh" if vi_labels else "Date of birth"
    header = [shown, rng.choice(["AI Engineer", "Data Analyst", "Sinh viên Khoa học Dữ liệu", "Machine Learning Intern"])]
    if rng.random() < 0.5:
        header.append(f"{phone_label}: {phone} | Email: {email} | {url}")
    else:
        header += [f"{phone_label}: {phone}", f"Email: {email}", url]
    header += [f"{address_label}: {address}", f"{dob_label}: {dob}"]
    if rng.random() < 0.6:
        header.append(f"CCCD: {cccd}")
        pii.append({"type": "ID_NUMBER", "value": cccd, "probes": [cccd]})

    def heading(label: str) -> str:
        options = HEADINGS[label][0 if heading_language == "vi" else 1]
        text = rng.choice(options)
        variant = rng.randrange(4)
        return {0: text.upper(), 1: text, 2: f"{rng.choice(['I.', '1.', '•'])} {text}", 3: f"{text}:"}[variant]

    def bullets(templates, count):
        out = []
        for template in rng.sample(templates, count):
            t1, t2 = rng.sample(TOOLS, 2)
            out.append("• " + template.format(t1=t1, t2=t2))
        return out

    experience_t = EXPERIENCE_VI if text_vi else EXPERIENCE_EN
    if language == "mixed":
        experience_t = EXPERIENCE_VI[:3] + EXPERIENCE_EN[3:]
    projects_t = PROJECTS_VI if text_vi else PROJECTS_EN
    school, high_school, company = rng.choice(SCHOOLS), rng.choice(HIGH_SCHOOLS), rng.choice(COMPANIES)
    blocks = [("SUMMARY", heading("SUMMARY"), [rng.choice(SUMMARY_VI if text_vi else SUMMARY_EN)])]
    role = rng.choice(["Data Scientist", "AI Engineer Intern", "Kỹ sư Học máy"])
    blocks.append(("EXPERIENCE", heading("EXPERIENCE"),
                   [f"{role} – {company} (01/2023 – 06/2024)"] + bullets(experience_t, 3)))
    blocks.append(("PROJECTS", heading("PROJECTS"), bullets(projects_t, 2)))
    blocks.append(("EDUCATION", heading("EDUCATION"),
                   [f"{school}, 2019 – 2023, GPA 3.4/4.0", f"{high_school}, 2016 – 2019"]))
    skills = rng.sample(TOOLS, 6)
    blocks.append(("SKILLS", heading("SKILLS"), [", ".join(skills)]))
    if rng.random() < 0.6:
        blocks.append(("CERTIFICATIONS", heading("CERTIFICATIONS"),
                       ["Machine Learning Specialization – Coursera (2023)", "AWS Certified Cloud Practitioner"]))
    if rng.random() < 0.4:
        blocks.append(("ACTIVITIES", heading("ACTIVITIES"),
                       ["Thành viên CLB Trí tuệ nhân tạo, tổ chức workshop về ChatGPT cho 120 sinh viên."
                        if text_vi else "Member of the AI club; ran a ChatGPT workshop for 120 students."]))
    if rng.random() < 0.7:
        referee_words = _person(rng)[1]
        western = rng.random() < 0.3
        referee = rng.choice(WESTERN) if western else " ".join(referee_words)
        title = rng.choice(["Mr.", "Dr."]) if western else rng.choice(["TS.", "ThS.", "PGS.TS."])
        referee_phone = _phone(rng)
        referee_email = f"{fold(referee.split()[-1]).lower()}.ref@{rng.choice(['fpt.com', 'hcmus.edu.vn'])}"
        blocks.append(("REFERENCES", heading("REFERENCES"),
                       [f"{title} {referee} – Trưởng nhóm AI, {company}",
                        f"{phone_label}: {referee_phone} · Email: {referee_email}"]))
        referee_probes = [referee] if western else _probes_for_name(referee_words)
        pii += [{"type": "NAME", "value": referee, "probes": referee_probes, "third_party": True},
                {"type": "PHONE", "value": referee_phone, "probes": [referee_phone], "third_party": True},
                {"type": "EMAIL", "value": referee_email, "probes": [referee_email], "third_party": True}]
    keep = skills + [school.split(",")[0].split(" – ")[0], high_school]
    spec = CvSpec(id=f"syn-{seed}-{index:03d}", language=language, output=output, layout=layout, name=shown,
                  header_lines=header, blocks=blocks, pii=pii, keep=keep)
    if layout in ("sidebar", "table"):
        spec.sidebar_labels = {"SKILLS", "CERTIFICATIONS"} & {b[0] for b in blocks}
    return spec


# ── rendering ─────────────────────────────────────────────────────────────────────────────
_FONT_CANDIDATES = [
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/TTF/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", None),
    ("/Library/Fonts/Arial Unicode.ttf", None),
]


def find_font() -> tuple[str, str] | None:
    """A TrueType font with Vietnamese glyphs, from CV_FONT or common system locations."""
    if os.environ.get("CV_FONT"):
        return os.environ["CV_FONT"], os.environ.get("CV_FONT_BOLD") or os.environ["CV_FONT"]
    for regular, bold in _FONT_CANDIDATES:
        if os.path.exists(regular):
            return regular, bold if bold and os.path.exists(bold) else regular
    return None


def render_pdf(spec: CvSpec) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
    font = find_font()
    if font is None:
        raise RuntimeError("No TrueType font with Vietnamese glyphs found; set CV_FONT.")
    if "CvSans" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("CvSans", font[0]))
        pdfmetrics.registerFont(TTFont("CvSans-Bold", font[1]))
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    width, height = A4
    margin = 50

    def draw(lines, x, column_width, y, size=10):
        for text, bold in lines:
            face = "CvSans-Bold" if bold else "CvSans"
            for piece in simpleSplit(text, face, size + (2 if bold else 0), column_width) or [""]:
                if y < margin:
                    page.showPage()
                    y = height - margin
                page.setFont(face, size + (2 if bold else 0))
                page.drawString(x, y, piece)
                y -= (size + 4) if not bold else (size + 8)
        return y

    y = height - margin
    y = draw([(spec.header_lines[0], True)] + [(line, False) for line in spec.header_lines[1:]], margin,
             width - 2 * margin, y)
    y -= 14

    def block_lines(blocks):
        lines = []
        for _, title, body in blocks:
            lines.append((title, True))
            lines += [(line, False) for line in body]
            lines.append(("", False))
        return lines

    if spec.layout == "sidebar":
        side = [b for b in spec.blocks if b[0] in spec.sidebar_labels]
        main = [b for b in spec.blocks if b[0] not in spec.sidebar_labels]
        side_width = (width - 2 * margin) * 0.3
        draw(block_lines(side), margin, side_width, y)
        draw(block_lines(main), margin + side_width + 30, width - 2 * margin - side_width - 30, y)
    else:
        draw(block_lines(spec.blocks), margin, width - 2 * margin, y)
    page.showPage()
    page.save()
    return buffer.getvalue()


def render_scan(spec: CvSpec, dpi: int = 200) -> bytes:
    """Image-only PDF: the text PDF rasterized, with no text layer."""
    import pypdfium2
    document = pypdfium2.PdfDocument(render_pdf(spec))
    images = [document[i].render(scale=dpi / 72).to_pil().convert("L") for i in range(len(document))]
    document.close()
    buffer = io.BytesIO()
    images[0].save(buffer, format="PDF", save_all=True, append_images=images[1:], resolution=dpi)
    return buffer.getvalue()


def render_docx(spec: CvSpec) -> bytes:
    from docx import Document
    document = Document()
    core = document.core_properties
    core.author, core.last_modified_by, core.title = "", "", ""
    header_lines = spec.header_lines
    if spec.layout == "header":
        page_header = document.sections[0].header
        page_header.is_linked_to_previous = False
        page_header.paragraphs[0].text = header_lines[0]
        for line in header_lines[1:]:
            page_header.add_paragraph(line)
    elif spec.layout == "textbox":
        document.add_paragraph(header_lines[0]).runs[0].bold = True
        anchor = document.add_paragraph()
        _add_text_box(anchor, header_lines[1:])
    else:
        document.add_paragraph(header_lines[0]).runs[0].bold = True
        for line in header_lines[1:]:
            document.add_paragraph(line)

    def add_blocks(container, blocks):
        for _, title, body in blocks:
            container.add_paragraph(title).runs[0].bold = True
            for line in body:
                container.add_paragraph(line)

    if spec.layout == "table":
        table = document.add_table(rows=1, cols=2)
        side, main = table.rows[0].cells
        side.paragraphs[0].text = ""
        main.paragraphs[0].text = ""
        add_blocks(side, [b for b in spec.blocks if b[0] in spec.sidebar_labels])
        add_blocks(main, [b for b in spec.blocks if b[0] not in spec.sidebar_labels])
    else:
        add_blocks(document, spec.blocks)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _add_text_box(paragraph, lines: list[str]) -> None:
    """A Word 2010 text box with its VML fallback, as Word writes it."""
    from docx.oxml import parse_xml
    from xml.sax.saxutils import escape
    body = "".join(f"<w:p><w:r><w:t xml:space=\"preserve\">{escape(line)}</w:t></w:r></w:p>" for line in lines)
    xml = (
        '<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
        'xmlns:v="urn:schemas-microsoft-com:vml">'
        '<mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wp:anchor><a:graphic>'
        '<a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"><wps:wsp><wps:txbx>'
        f'<w:txbxContent>{body}</w:txbxContent></wps:txbx></wps:wsp></a:graphicData></a:graphic></wp:anchor>'
        '</w:drawing></mc:Choice><mc:Fallback><w:pict><v:shape><v:textbox>'
        f'<w:txbxContent>{body}</w:txbxContent></v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>'
    )
    paragraph._p.append(parse_xml(xml))


def render(spec: CvSpec) -> tuple[bytes, str]:
    if spec.output == "docx":
        return render_docx(spec), "docx"
    if spec.output == "scan":
        return render_scan(spec), "pdf"
    return render_pdf(spec), "pdf"


def generate(out: Path, count: int, seed: int) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    gold = []
    for index in range(count):
        spec = make_spec(index, seed)
        data, extension = render(spec)
        name = f"{spec.id}-{spec.output}-{spec.layout}.{extension}"
        (out / name).write_bytes(data)
        gold.append(spec.gold(name))
    with open(out / "gold.jsonl", "w", encoding="utf-8") as handle:
        for entry in gold:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return gold


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    gold = generate(args.out, args.count, args.seed)
    print(f"Wrote {len(gold)} synthetic CVs and gold.jsonl to {args.out}")


if __name__ == "__main__":
    main()
