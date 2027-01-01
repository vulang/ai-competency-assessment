# Appendix C — Consent form `consent-v1`

Consent form version: `consent-v1` · Retention of originals: 6 months · Status: **Completed, awaiting the supervisor's approval**

This is the completed form of this study. It is published at `/admin/cv` once the approver is known, and participants
upload CVs only after that. The [Appendix C draft](appendix-c-draft.md) keeps the seeded template with its placeholders,
the statements to confirm (C.3), the de-identification procedure (C.4) and the access and withdrawal rules (C.5). They
apply to this form too, with two differences:

- **Retention.** Originals, replaced values and the account link are deleted 6 months after upload. The study ends on
  2027-12-31, so CVs are collected until 2027-06-30 at the latest. The de-identified text is not deleted automatically;
  the researcher deletes it at the end of the study.
- **Third parties.** Participants' CVs are never sent to a third-party AI service, not even as de-identified text. So the
  active bundle must not use an LLM (`cv-bundle-v1.3` does not), people do any labelling of these CVs, and no passed PII
  verification is recorded at `/admin/annotation`, because that would allow sending them.

## C.1 Consent form — Vietnamese (shown by default)

```text
1. Mục đích
Nghiên cứu "Nghiên cứu phương pháp học máy trong đánh giá năng lực sử dụng AI" do Lăng Song Vũ, Trường Đại học Bách khoa – Đại học Đà Nẵng thực hiện. CV của bạn được dùng để xây dựng và đánh giá các mô hình học máy suy luận năng lực sử dụng AI theo bảy nhóm năng lực, và để so sánh với kết quả bài trắc nghiệm nếu bạn làm bài. Kết quả không được dùng để tuyển dụng hay ra quyết định về cá nhân bạn.

2. Dữ liệu được thu thập
- Tệp CV bạn tải lên (PDF hoặc DOCX) và nội dung của nó: học vấn, kinh nghiệm, dự án, kỹ năng, chứng chỉ, hoạt động.
- Thông tin định danh có trong CV: họ tên, số điện thoại, email, địa chỉ, ngày sinh, số giấy tờ, đường dẫn hồ sơ cá nhân, ảnh; và thông tin về người tham chiếu nếu có.
- Thời điểm bạn đồng ý và thời điểm tải lên.

3. Khử định danh và lưu trữ
- Ngay sau khi tải lên, hệ thống trích xuất văn bản và thay thông tin định danh bằng nhãn như [NAME], [EMAIL]. Ảnh không được trích xuất.
- Văn bản đã khử định danh được lưu với một mã giả danh, tách khỏi tài khoản của bạn. Tệp gốc, liên kết giữa tài khoản và mã giả danh, và các giá trị đã bị thay được lưu riêng trong kho dữ liệu định danh; chỉ nhóm nghiên cứu được truy cập.
- Chỉ văn bản đã khử định danh được dùng để gán nhãn và huấn luyện mô hình. CV của bạn, kể cả văn bản đã khử định danh, không bao giờ được gửi tới dịch vụ AI của bên thứ ba.
- Mọi thao tác đọc và ghi dữ liệu CV đều được ghi nhật ký: ai, khi nào, với mục đích gì.

4. Thời gian lưu
Tệp gốc, liên kết với tài khoản và các giá trị định danh được tự động xóa sau 6 tháng kể từ khi tải lên. Văn bản đã khử định danh được giữ để phục vụ nghiên cứu đến 31/12/2027, trừ khi bạn rút lui trước đó.

5. Quyền rút lui
Việc tham gia là tự nguyện. Bạn có thể xóa từng CV hoặc rút lại đồng ý bất kỳ lúc nào trong mục "CV của tôi", không cần nêu lý do và không chịu bất lợi nào. Khi bạn rút lui, hệ thống xóa tệp gốc, văn bản đã khử định danh và dữ liệu phân tích liên quan. Mô hình đã huấn luyện và kết quả tổng hợp đã công bố trước thời điểm rút lui không thể hoàn tác, nhưng không chứa thông tin định danh của bạn. Sau khi liên kết với tài khoản bị xóa theo thời hạn lưu, dữ liệu còn lại không còn truy ngược được về bạn nên không thể xóa theo yêu cầu.
Bạn cũng có quyền xem dữ liệu của mình, yêu cầu chỉnh sửa hoặc hạn chế xử lý, và khiếu nại, bằng cách liên hệ theo mục 7.

6. Phạm vi sử dụng
Dữ liệu chỉ được dùng cho nghiên cứu này: gán nhãn bởi người gán nhãn đã được hướng dẫn, huấn luyện và đánh giá mô hình, và báo cáo kết quả ở dạng tổng hợp. Trích đoạn ngắn đã khử định danh có thể được dùng làm ví dụ trong luận văn. Dữ liệu không được bán hay chia sẻ cho mục đích thương mại.

7. Liên hệ
Người phụ trách nghiên cứu: Lăng Song Vũ, songvu.lang@gmail.com.
Giảng viên hướng dẫn: PGS.TS. Võ Trung Hùng, Trường Đại học Bách khoa – Đại học Đà Nẵng.
```

## C.2 Consent form — English

```text
1. Purpose
The study "Machine learning methods for assessing AI-use competency" is carried out by Lăng Song Vũ, The University of Danang – University of Science and Technology. Your CV is used to build and evaluate machine learning models that infer AI-use competency across seven groups, and to compare with your test results if you take the test. Results are not used for hiring or for decisions about you.

2. Data collected
- The CV file you upload (PDF or DOCX) and its content: education, experience, projects, skills, certifications, activities.
- Identifying information in the CV: name, phone, e-mail, address, date of birth, ID numbers, profile links, photo; and details of referees, if any.
- When you consented and when you uploaded.

3. De-identification and storage
- Right after upload, the system extracts the text and replaces identifying information with labels such as [NAME] and [EMAIL]. Photos are not extracted.
- The de-identified text is stored under a pseudonym, separate from your account. The original file, the link between your account and the pseudonym, and the replaced values are kept apart in an identity vault that only the research team can access.
- Only de-identified text is used for annotation and model training. Your CV, including its de-identified text, is never sent to a third-party AI service.
- Every read and write of CV data is logged: who, when and for what purpose.

4. Retention
The original file, the link to your account and the identifying values are deleted automatically 6 months after upload. The de-identified text is kept for the research until 31 December 2027, unless you withdraw earlier.

5. Withdrawal
Taking part is voluntary. You can delete a CV or withdraw your consent at any time under "My CV", without giving a reason and without any disadvantage. When you withdraw, the system deletes the original file, the de-identified text and related analysis data. Models trained and aggregate results published before you withdraw cannot be undone, but they contain no identifying information about you. Once the link to your account has been deleted at the end of the retention period, the remaining data can no longer be traced to you and so cannot be deleted on request.
You also have the right to see your data, to ask for it to be corrected or for its processing to be restricted, and to complain, by using the contact in section 7.

6. Scope of use
The data is used only for this study: annotation by trained annotators, model training and evaluation, and aggregate reporting. Short de-identified excerpts may appear as examples in the thesis. The data is not sold or shared for commercial purposes.

7. Contact
Responsible researcher: Lăng Song Vũ, songvu.lang@gmail.com.
Supervisor: Assoc. Prof. Dr. Võ Trung Hùng, The University of Danang – University of Science and Technology.
```
