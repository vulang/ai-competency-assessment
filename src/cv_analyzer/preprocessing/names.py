"""Vietnamese name gazetteer for de-identification.

Names are matched with diacritics when the CV has them and folded (no diacritics) otherwise.
Place names and historical figures that streets, schools and cities are named after are excluded,
because those mentions are not about the CV owner.
"""
import re

from .normalize import fold

SURNAMES = frozenset("""
Nguyễn Trần Lê Phạm Hoàng Huỳnh Phan Vũ Võ Đặng Bùi Đỗ Hồ Ngô Dương Lý Đào Đoàn Vương Trịnh Trương Lâm Phùng Mai
Tô Hà Tạ Lưu Đinh Cao Châu Thái Quách Lương Kiều Từ Tăng Hứa Mạc Khúc La Lại Triệu Diệp Thân Chu Giang Kim Đàm
Đồng Âu Tôn Nghiêm Ông Quan Bạch Lục Doãn Khổng Tiêu Vi Hầu Cù Ninh Phó Phương Thạch Mã Lã Nông Văn Viên Trình
Lò Hàn Khương Quang Lạc Ung Tiết Mẫn Biện Đào Dư Hoa Vưu Thiều Hồng Lưu
""".split())

GIVEN = frozenset("""
Văn Thị Hữu Đức Đình Công Bá Khắc Minh Anh Ngọc Thanh Thu Hoàng Quang Quốc Xuân Hồng Hải Tuấn Hùng Dũng Hà Linh Lan
Hương Huyền Trang Thảo Mai Phương Nam Bảo Khánh Long Phúc Thắng Thành Trung Hiếu Hiền Hòa Huy Khoa Kiên Lâm Lộc Luân
Mạnh My Nga Ngân Nhung Như Oanh Phong Quân Quý Sơn Tâm Tân Thái Thiện Thịnh Thơ Thuận Thủy Tiến Toàn Trâm Trí Trinh
Trọng Tú Tùng Uyên Vân Việt Vinh Vy Yến Duy Đạt Định Đông Giang Hạnh Hằng Hậu Hiệp Hoa Hoài Hưng Khang Khải Kim Lệ Liên
Loan Ly Lực Nguyên Nhân Nhật Ninh Phát Phú Phụng Quyên Quỳnh Sang Sinh Tài Thạch Thao Thông Thúy Thư Tín Trà Trường
Tuyết Vũ Vương Ý Ánh Ân An Bình Châu Chi Cường Diễm Diệp Dung Duyên Gia Hân Hào Hạo Học Khôi Khuê Lành Lợi Mến Mỹ
Ngà Nghĩa Nhi Nhàn Nhiên Phi Phượng Quế Sương Thục Thùy Tiên Trân Triết Trúc Tường Vi Viên Kha Khiêm Đăng Điệp Đan
Đào Hiển Hoan Hợp Huệ Hy Lam Lưu Mẫn Nghi Nhã Phước Quyết Sáng Tấn Thắm Thiên Thoa Thuần Thương Toản Tố Tuệ Tuyền Út
Vĩnh Xuyến Bích Cẩm Diệu Đoan Hạ Hiên Kiều Kỳ Lạc Lĩnh Luyến Mạc Nguyệt Nhạn Phấn Quyền Sa Sen Tịnh Tuyến Uy Vọng
Chính Cương Danh Hiếu Hoành Khiết Lượng Mạnh Nhạc Phẩm Quỳ Tạo Thiêm Thụy Thủ Trác Triều Tuân Tư Ước Vượng Xương
Khôi Khương Đại Đạo Đắc Đoàn Đồng Giao Hậu Hoằng Hồ Khả Khoát Lập Liêm Linh Lợi Luật Minh Nghị Ngôn Nhuận Phong
Phụng Quý Sĩ Sỹ Song Tiệp Toại Tôn Trị Trực Tuyên Văn Viễn Vỹ Hiển Thể Tịnh Kiệt Khuyên Diệu Mỵ Thắm Thơm Hảo Hường
""".split())

# Places and historical figures commonly appearing in street, school and city names.
_NOT_PERSON = """
Hồ Chí Minh|Hà Nội|Hải Phòng|Đà Nẵng|Cần Thơ|Huế|Nha Trang|Đà Lạt|Vũng Tàu|Biên Hòa|Thủ Đức|Hà Nam|Nam Định|Bình Định|
Quảng Nam|Quảng Ngãi|Quảng Ninh|Quảng Bình|Quảng Trị|Hải Dương|Bình Dương|Bình Phước|Bình Thuận|Long An|Bến Tre|
Tiền Giang|Vĩnh Long|Vĩnh Phúc|Trà Vinh|Hậu Giang|Kiên Giang|An Giang|Đồng Nai|Đồng Tháp|Tây Ninh|Lâm Đồng|Gia Lai|
Kon Tum|Đắk Lắk|Đắk Nông|Phú Yên|Khánh Hòa|Ninh Thuận|Ninh Bình|Thái Bình|Thái Nguyên|Bắc Ninh|Bắc Giang|Hưng Yên|
Hòa Bình|Phú Thọ|Lào Cai|Yên Bái|Tuyên Quang|Hà Giang|Cao Bằng|Lạng Sơn|Sơn La|Lai Châu|Điện Biên|Thanh Hóa|Nghệ An|
Hà Tĩnh|Sóc Trăng|Bạc Liêu|Cà Mau|Hạ Long|Mỹ Tho|Long Xuyên|Phan Thiết|Tân Bình|Tân Phú|Bình Thạnh|Gò Vấp|Phú Nhuận|
Cầu Giấy|Hoàn Kiếm|Ba Đình|Đống Đa|Hai Bà Trưng|Thanh Xuân|Long Biên|Hoàng Mai|Hà Đông|Nam Từ Liêm|Bắc Từ Liêm|
Lê Lợi|Lê Duẩn|Lê Thánh Tông|Lê Hồng Phong|Lê Quý Đôn|Lê Văn Sỹ|Lê Văn Việt|Trần Hưng Đạo|Trần Phú|Trần Đại Nghĩa|
Trần Quốc Toản|Trần Duy Hưng|Nguyễn Huệ|Nguyễn Trãi|Nguyễn Du|Nguyễn Văn Cừ|Nguyễn Văn Linh|Nguyễn Thị Minh Khai|
Nguyễn Đình Chiểu|Nguyễn Tất Thành|Nguyễn Thái Học|Nguyễn Khuyến|Nguyễn Chí Thanh|Nguyễn Hữu Thọ|Lý Thường Kiệt|
Lý Tự Trọng|Lý Thái Tổ|Võ Văn Tần|Võ Thị Sáu|Võ Nguyên Giáp|Phạm Văn Đồng|Phạm Ngũ Lão|Phạm Hùng|Tôn Đức Thắng|
Phan Châu Trinh|Phan Bội Châu|Phan Đình Phùng|Phan Xích Long|Chu Văn An|Đinh Tiên Hoàng|Hoàng Văn Thụ|Hoàng Hoa Thám|
Hùng Vương|Quang Trung|Hàm Nghi|Đào Duy Từ|Đào Duy Anh|Bùi Thị Xuân|Cách Mạng Tháng Tám|Điện Biên Phủ|Xuân Thủy|
Tạ Quang Bửu|Hồ Tùng Mậu|Huỳnh Thúc Kháng|Ngô Quyền|Ngô Gia Tự|Trương Định|Cao Thắng|Lương Thế Vinh|Kim Mã|Mai Dịch|
Phương Đông|Hoa Sen|Lạc Hồng|Kim Đồng|Gia Lâm|Hòa Lạc|Hồng Bàng|Văn Lang|Văn Hiến|Thăng Long|Duy Tân|Đông Á
"""
NOT_PERSON = frozenset(fold(p.strip()) for p in _NOT_PERSON.split("|") if p.strip())

SURNAMES_FOLDED = frozenset(fold(s) for s in SURNAMES)
GIVEN_FOLDED = frozenset(fold(g) for g in GIVEN)
_SURNAMES_LOWER = frozenset(s.lower() for s in SURNAMES)
_GIVEN_LOWER = frozenset(g.lower() for g in GIVEN)


def _has_marks(token: str) -> bool:
    return fold(token) != token.lower()


def is_surname(token: str) -> bool:
    return token.lower() in _SURNAMES_LOWER if _has_marks(token) else token.lower() in SURNAMES_FOLDED


def is_given(token: str) -> bool:
    return token.lower() in _GIVEN_LOWER if _has_marks(token) else token.lower() in GIVEN_FOLDED


def is_capitalized(token: str) -> bool:
    return token[:1].isupper() and (token[1:].islower() or token.isupper() or len(token) == 1)


def looks_vietnamese_name(tokens: list[str]) -> bool:
    """Surname first (Nguyễn Văn An) or last (An Nguyen), all other syllables given names."""
    if not 2 <= len(tokens) <= 5 or not all(is_capitalized(t) for t in tokens):
        return False
    if fold(" ".join(tokens)) in NOT_PERSON:
        return False
    if is_surname(tokens[0]) and all(is_given(t) for t in tokens[1:]):
        return True
    return len(tokens) <= 4 and is_surname(tokens[-1]) and all(is_given(t) for t in tokens[:-1])


# One Vietnamese syllable without diacritics: initial consonant(s), vowel nucleus, optional final.
_SYLLABLE = re.compile(r"(?:ngh|ng|nh|ch|gh|gi|kh|ph|qu|th|tr|[bcdghklmnpqrstvx])?"
                       r"(?:uye|uya|oai|oay|oeo|uoi|uou|ieu|yeu|uay|uau|uoi|uy|oa|oe|ai|ao|au|ay|eo|eu|ia|ie|iu|oi|"
                       r"ua|ue|ui|uo|uu|ye|[aeiouy])(?:ch|ng|nh|[cmnpt])?")


def may_continue_name(token: str) -> bool:
    """A capitalized token that can be a further given name: a rare name such as Mếnh or Khuyen.

    English words after a name (Software, Engineer) are not single Vietnamese syllables.
    """
    if fold(token) != token.lower() or is_given(token):
        return True
    return len(token) > 2 and _SYLLABLE.fullmatch(token.lower()) is not None
