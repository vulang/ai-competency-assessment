# Phương pháp học máy và đo lường

Tài liệu mô tả các phương pháp của hệ thống theo luận văn:

- **Nhánh CV (chính):** từ CV tiếng Việt hoặc tiếng Anh, suy ra mức của bảy nhóm năng lực AI kèm bằng chứng.
- **Nhánh trắc nghiệm (song song):** đề chuẩn 35–42 câu, phân tích bằng lý thuyết trắc nghiệm cổ điển (CTT).
- **Đối chiếu:** so hai hồ sơ theo từng nhóm, không gộp thành một điểm chung.
- **Phần mở rộng:** IRT, CAT và BKT. Phần này là thử nghiệm và mặc định tắt.

Số liệu lấy từ các lần chạy đã ghi; `make thesis-tables` dựng lại các bảng (xem [phase-10-progress.md](phase-10-progress.md)).

## 1. Bài toán

Mỗi CV nhận một mức cho từng nhóm trong bảy nhóm: Nền tảng, Dữ liệu, Tư duy phản biện, Ứng dụng AI, Đạo đức, Công cụ và
Tương lai việc làm.

| Mức | Ý nghĩa |
|---|---|
| 0 | CV không đủ bằng chứng; đây không phải kết luận rằng ứng viên thiếu năng lực |
| 1–3 | Basic, Intermediate, Advanced, theo rubric `cv-v1` |

Các mức có thứ tự, nên thước đo gồm macro-F1, QWK (kappa có trọng số bậc hai) và MAE. Khoảng 83% nhãn là mức 0. Hai nhóm Tư duy
phản biện và Đạo đức gần như không có mẫu trên mức 0, nên macro-F1 còn được báo cáo riêng cho **năm nhóm học được**.

## 2. Dữ liệu và tiền xử lý

- **Tiền xử lý `pp-v1`:** trích văn bản PDF/DOCX (OCR khi cần), chuẩn hóa, thay thông tin định danh bằng token loại, chia section.
- **Bộ dữ liệu `cvds-v2`:** 394 hồ sơ công khai (299 train, 39 validation, 56 test), phần lớn được dịch sang tiếng Việt.
- **Nhãn:** hai LLM gán nhãn độc lập và một người phân xử. Krippendorff α giữa hai LLM là 0,86; đây không phải độ nhất trí giữa người
  với người.
- **Đánh giá:** 5-fold phân tầng theo nhóm hồ sơ, 5 seed, trên 338 CV phát triển. Tập test khóa được mở đúng một lần, sau khi mọi tham
  số đã cố định.

Chi tiết: [cv-datasheet.md](cv-datasheet.md), [annotation-guide.md](annotation-guide.md).

## 3. Các tầng mô hình

| Tầng | Phương pháp | Mã nguồn |
|---|---|---|
| 0 | Từ điển `cv-lexicon-v1` và luật trên từng câu | `research/tier0.py` |
| 1 | TF-IDF từ (1–2) và ký tự (3–5) với Logistic Regression, Linear SVM hoặc XGBoost | `research/tier1.py` |
| 2 | PhoBERT hoặc XLM-R mã hóa từng section, đầu ra thứ bậc CORAL | `research/tier2.py` |
| 3 | LLM (DeepSeek V4.1 Flash, bản 1017), trả lời JSON có trích dẫn | `research/tier3.py` |
| Nhánh E | Tìm span bằng chứng và gắn với chỉ báo hành vi | `research/branch_e.py` |

Mã nguồn nằm trong `src/cv_analyzer/`.

**Tầng 0.** Chỉ câu có động từ hành động, nằm ngoài các section liệt kê, mới đặt mức. Mức Intermediate cần thêm lựa chọn kỹ thuật
hoặc bước kiểm chứng; mức Advanced cần thêm dấu hiệu chịu trách nhiệm hoặc dẫn dắt. Mức của nhóm là mức cao nhất mà một câu đạt được.

**Tầng 1.** Mã hóa tích lũy dùng ba mô hình nhị phân cho P(y ≥ 1), P(y ≥ 2), P(y ≥ 3), ép đơn điệu; mức là số ngưỡng có xác suất ≥ 0,5.
Tham số được chọn bằng nested CV.

**Tầng 2.** Vector đại diện của các cửa sổ được lấy trung bình cho cả CV. Mỗi nhóm có một đầu CORAL: một vector trọng số chung và ba
bias có thứ tự.

**Tầng 3.** Prompt chứa rubric và yêu cầu mức, độ tin cậy, trích dẫn nguyên văn và chỉ báo còn thiếu. Trích dẫn không có trong CV bị
loại. CV còn dấu vết thông tin định danh không được gửi đi.

**Nhánh E.** Luật và mô hình BIO (XLM-R) đề xuất span; BGE-M3 với bộ phân loại có giám sát gắn span với chỉ báo. Span đạt F1 0,49 so
với nhãn chuẩn, và chuyên gia chấp nhận 40/48 span được lấy mẫu.

### Kết quả trên tập test khóa (Bảng 3.8, 56 CV)

| Mô hình | Macro-F1, 7 nhóm (5 nhóm) | QWK | MAE | Tỷ lệ trả lời |
|---|---|---|---|---|
| Tầng 0 | 0,55 (0,51) | 0,46 | 0,16 | 89,5% |
| Tầng 1 | 0,47 (0,40) | 0,36 | 0,15 | 93,4% |
| Tầng 2 | 0,47 (0,39) | 0,40 | 0,17 | 87,0% |
| Nhánh E | 0,48 (0,41) | 0,41 | 0,16 | 83,9% |
| Tầng 3, có kiểm chứng bằng chứng | 0,64 (0,62) | 0,61 | 0,08 | 97,0% |

Mô hình phức tạp hơn không mặc nhiên tốt hơn: với cỡ dữ liệu này, Tầng 1 và Tầng 2 không vượt được bộ luật.

## 4. Hiệu chỉnh, từ chối trả lời và dự phòng

- **Hiệu chỉnh:** temperature scaling cho từng tầng, ước lượng trên dự đoán ngoài fold.
- **Từ chối trả lời:** nhóm nhận `NEEDS_REVIEW` khi độ tin cậy đã hiệu chỉnh thấp hơn ngưỡng τ của tầng, hoặc khi mức 1–3 không có span.
- **Dự phòng:** Tầng 3 → Tầng 1 → Tầng 0. Tầng 3 cần khóa API và, với CV của người tham gia, cần recall PII đã được kiểm chứng.
- **Khuyến nghị:** các chỉ báo của mức kế tiếp mà CV chưa thể hiện, ưu tiên các chỉ báo Tầng 3 nêu.

Mô hình, tham số và SHA-256 được đóng gói thành bundle có phiên bản. Hồ sơ của ứng viên lưu bundle và tầng đã trả lời.

## 5. Độ bền và công bằng

Thuộc tính nền không bao giờ là đặc trưng của mô hình. Kết quả và giới hạn: [phase-10-progress.md](phase-10-progress.md).

- **Proxy:** so dự đoán trên CV gốc với CV đã che tên trường và tên tổ chức (`research/sensitivity.py`).
- **Độ bền:** lỗi gõ, bỏ dấu, mất định dạng và đổi thứ tự section (`research/sensitivity.py`).
- **Chênh lệch giữa các nhóm nền:** số năm kinh nghiệm, trình độ tiếng Anh, ngôn ngữ CV và nhóm nghề (`research/fairness.py`). Dữ liệu
  không có giới tính, năm tốt nghiệp hay trường của tác giả.

## 6. Nhánh trắc nghiệm (CTT)

Đề chuẩn có 5–6 câu khách quan mỗi nhóm. Mức của nhóm theo quy tắc `tl-v1`: dưới 50% là Basic, 50–79,99% là Intermediate, từ 80% là
Advanced.

| Thống kê | Định nghĩa |
|---|---|
| Độ khó *p* | Tỷ lệ trả lời đúng |
| Tương quan câu–tổng *r* | Tương quan giữa câu và tổng điểm trừ câu đó |
| Chỉ số phân biệt *D* | *p* của 27% điểm cao nhất trừ *p* của 27% điểm thấp nhất |
| Cronbach α, McDonald ω | Độ tin cậy của toàn đề và của từng nhóm |

Dưới 30 người làm bài, kết quả được đánh dấu là thăm dò. Chi tiết: [phase-2-progress.md](phase-2-progress.md).

## 7. Đối chiếu hai nhánh

Quy tắc `int-v1` xếp mỗi nhóm vào một trạng thái: `CONSISTENT`, `CV_HIGHER`, `TEST_HIGHER` hoặc `CV_NO_EVIDENCE`. Hai mức lệch nhau tối đa
1 được coi là nhất quán. Không có điểm tổng. Chi tiết: [phase-9-progress.md](phase-9-progress.md).

## 8. Phần mở rộng: IRT, CAT và BKT

Phần này không thuộc phương pháp hay kết quả của luận văn. Các endpoint và giao diện chỉ hoạt động khi bật `Features:AdaptiveTesting`.
Tham số mặc định chưa được hiệu chỉnh bằng dữ liệu thật, nên θ và xác suất thành thạo không phải kết quả đã kiểm định. Mã nguồn:
`src/ml_service/`.

### IRT, mô hình 3PL

```
P(X = 1 | θ) = c + (1 − c) / (1 + exp(−a(θ − b)))
```

| Tham số | Ý nghĩa | Mặc định |
|---|---|---|
| θ | Năng lực ẩn, tiên nghiệm N(0, 1) | 0 |
| a | Độ phân biệt | 1,0 |
| b | Độ khó | `difficulty_level` 1–5 ứng với −2 đến 2 |
| c | Xác suất đoán đúng | 0,25 |

θ được ước lượng bằng hợp lý cực đại (MLE) hoặc kỳ vọng hậu nghiệm (EAP).

### CAT

Câu tiếp theo là câu có thông tin Fisher lớn nhất tại θ hiện tại:

```
I(θ) = a² (P − c)² (1 − P) / [(1 − c)² P]
```

### BKT

BKT theo dõi xác suất thành thạo `L` của từng kỹ năng, với mặc định P(L₀) = 0,3; P(T) = 0,1; P(S) = 0,1; P(G) = 0,25:

```
đúng:  L' = L(1 − S) / [L(1 − S) + (1 − L)G]
sai:   L' = L·S / [L·S + (1 − L)(1 − G)]
sau đó L  = L' + (1 − L')T
```

Kỹ năng được coi là thành thạo khi L ≥ 0,95.

## 9. Tài liệu tham khảo của phần mở rộng

Tài liệu của phương pháp chính nằm trong luận văn.

- Embretson & Reise (2000), *Item Response Theory for Psychologists*.
- van der Linden & Glas (2010), *Elements of Adaptive Testing*.
- Corbett & Anderson (1994), *Knowledge Tracing: Modeling the Acquisition of Procedural Knowledge*,
  [doi:10.1007/BF01099821](https://doi.org/10.1007/BF01099821).
