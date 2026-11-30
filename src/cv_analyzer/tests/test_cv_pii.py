import pytest

from cv_analyzer.preprocessing.pii import deidentify

HEADER = """NGUYỄN VĂN AN
AI Engineer | Hà Nội
SĐT: 0912 345 678 | Email: an.nguyen@gmail.com | github.com/annguyen
Địa chỉ: Số 12 Lê Lợi, P. Bến Nghé, Q.1, TP.HCM
Ngày sinh: 12/03/2001
CCCD: 079201001234
Giới tính: Nam
"""


def redact(text):
    out, replacements = deidentify(text)
    for r in replacements:
        assert out[r.start:r.end] == r.token
    return out, {(r.type, r.value) for r in replacements}


def test_header_contact_block():
    out, found = redact(HEADER)
    assert out.splitlines() == [
        "[NAME]", "AI Engineer | [ADDRESS]", "SĐT: [PHONE] | Email: [EMAIL] | [URL]", "Địa chỉ: [ADDRESS]",
        "Ngày sinh: [DOB]", "CCCD: [ID_NUMBER]", "Giới tính: [DEMOGRAPHIC]"]
    assert ("NAME", "NGUYỄN VĂN AN") in found
    assert ("ADDRESS", "Số 12 Lê Lợi, P. Bến Nghé, Q.1, TP.HCM") in found


@pytest.mark.parametrize("phone", ["0912 345 678", "0912.345.678", "+84 912 345 678", "(+84) 912345678",
                                   "091-234-5678", "(028) 3822 1234", "+1 (415) 555-0132"])
def test_phone_formats(phone):
    out, _ = redact(f"Liên hệ {phone} để trao đổi.")
    assert out == "Liên hệ [PHONE] để trao đổi."


@pytest.mark.parametrize("dob", ["12/03/2001", "2001-03-12", "12 tháng 3 năm 2001", "March 12, 2001", "12 Mar 2001"])
def test_birth_dates(dob):
    out, _ = redact(f"Date of birth: {dob}\nKINH NGHIỆM\nIntern 01/2023 – 06/2023")
    assert out.startswith("Date of birth: [DOB]\n")
    assert "01/2023 – 06/2023" in out


def test_names_in_body_references_and_without_diacritics():
    text = HEADER + """
KINH NGHIỆM
• Hướng dẫn bởi TS. Trần Thị Bích Ngọc; làm việc cùng anh Lê Hoàng Nam.

NGƯỜI THAM CHIẾU
ThS. Phạm Minh Tuấn – Trưởng nhóm AI, Tiki Corporation
Điện thoại: +84 28 3822 1234 · Email: tuan.pm@fpt.com
Mr. John Smith, Head of Data
Ghi chú: liên hệ An Nguyen hoặc NGUYEN VAN AN.
"""
    out, found = redact(text)
    for value in ["Trần Thị Bích Ngọc", "Lê Hoàng Nam", "Phạm Minh Tuấn", "John Smith", "An Nguyen", "NGUYEN VAN AN"]:
        assert ("NAME", value) in found
        assert value not in out
    assert "Tiki Corporation" in out
    assert "tuan.pm@fpt.com" not in out


@pytest.mark.parametrize("keep", [
    "ASP.NET Core, Socket.io, Node.js, Power BI, scikit-learn",
    "Trường Đại học Tôn Đức Thắng, 2019 – 2023, GPA 3.6/4.0",
    "THPT chuyên Lê Quý Đôn",
    "Đại học Bách khoa TP. Hồ Chí Minh",
    "Thiết kế dashboard theo dõi 10.000.000 bản ghi mỗi tháng, đạt F1 0.91",
    "Long Short-Term Memory networks and Hugging Face transformers",
    "Hệ thống gợi ý khóa học; sinh viên ngành Khoa học máy tính",
])
def test_non_pii_survives(keep):
    out, found = redact(f"KINH NGHIỆM\n{keep}")
    assert out == f"KINH NGHIỆM\n{keep}", found


def test_headings_are_never_redacted():
    text = "QUÁ TRÌNH CÔNG TÁC\nKHÓA HỌC\nHỒ SƠ\n"
    assert redact(text)[0] == text


def test_urls_and_handles():
    out, _ = redact("NGUYỄN AN\nLinkedIn: linkedin.com/in/an-nguyen-123 · GitHub: annv · https://an.dev/blog\n"
                    "DỰ ÁN\nDemo tại https://demo.example.com/app (React, Socket.io)")
    assert out.splitlines()[1] == "LinkedIn: [URL] · GitHub: [URL] · [URL]"
    assert "(React, Socket.io)" in out


def test_identifiers_with_labels():
    out, _ = redact("MSSV: 20521234\nSố tài khoản: 0071 0003 12345\nPassport No: C1234567")
    assert out == "MSSV: [ID_NUMBER]\nSố tài khoản: [ID_NUMBER]\nPassport No: [ID_NUMBER]"



def test_ocr_misreadings_of_labels_and_at_signs():
    out, _ = redact("Dién thoai: 0912 345 678 | Email: dong.ngo102(@st.uit.edu.vn\n"
                    "Địa chi: Số 195 Hùng Vương, P. Bến Nghé, Q.1, Ha Nội\nNgay sinh: 12/03/2001")
    assert out == "Dién thoai: [PHONE] | Email: [EMAIL]\nĐịa chi: [ADDRESS]\nNgay sinh: [DOB]"

def test_repeated_identifiers_are_replaced_on_word_boundaries():
    out, _ = redact("Họ tên: Lò Thị Mến\nLiên hệ lò thị mến hoặc lò thị mếnh; email ab.cdef@x.com, AB.CDEF@X.COM")
    assert out == "Họ tên: [NAME]\nLiên hệ [NAME] hoặc lò thị mếnh; email [EMAIL], [EMAIL]"


@pytest.mark.parametrize("text, expected", [
    ("Làm việc cùng Lò Thị Mếnh và Nguyen Van Khuyen.", "Làm việc cùng [NAME] và [NAME]."),
    ("Mentor Trần Minh Software Engineer tại FPT", "Mentor [NAME] Software Engineer tại FPT"),
])
def test_rare_given_names_are_covered(text, expected):
    assert redact(f"KINH NGHIỆM\n{text}")[0] == f"KINH NGHIỆM\n{expected}"
