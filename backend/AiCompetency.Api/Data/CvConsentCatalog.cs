using AiCompetency.Api.Models;

namespace AiCompetency.Api.Data;

/// <summary>
/// Draft consent form for CV collection (thesis §2.4.3, Appendix C). It names the purpose, data types,
/// retention, withdrawal and scope of use. Bracketed placeholders must be completed, and the form
/// approved, before it can be published; until then candidates cannot upload CVs.
/// </summary>
public static class CvConsentCatalog
{
    public const string RetentionToken = "{retention_months}";
    public static readonly string[] Placeholders = ["[Cần điền", "[To fill"];

    public const string Confirmations = """
        [{"code":"read","textVi":"Tôi đã đọc và hiểu các thông tin trên.","textEn":"I have read and understood the information above."},
         {"code":"adult","textVi":"Tôi từ đủ 18 tuổi trở lên.","textEn":"I am 18 or older."},
         {"code":"processing","textVi":"Tôi đồng ý để CV của tôi được khử định danh và sử dụng cho nghiên cứu như mô tả.","textEn":"I agree that my CV is de-identified and used for this research as described."},
         {"code":"withdrawal","textVi":"Tôi hiểu rằng tôi có thể rút lui bất kỳ lúc nào mà không cần nêu lý do.","textEn":"I understand that I can withdraw at any time without giving a reason."}]
        """;

    public const string BodyVi = """
        1. Mục đích
        Nghiên cứu "Nghiên cứu phương pháp học máy trong đánh giá năng lực sử dụng AI" do [Cần điền: họ tên nghiên cứu viên], [Cần điền: đơn vị/trường] thực hiện. CV của bạn được dùng để xây dựng và đánh giá các mô hình học máy suy luận năng lực sử dụng AI theo bảy nhóm năng lực, và để so sánh với kết quả bài trắc nghiệm nếu bạn làm bài. Kết quả không được dùng để tuyển dụng hay ra quyết định về cá nhân bạn.

        2. Dữ liệu được thu thập
        - Tệp CV bạn tải lên (PDF hoặc DOCX) và nội dung của nó: học vấn, kinh nghiệm, dự án, kỹ năng, chứng chỉ, hoạt động.
        - Thông tin định danh có trong CV: họ tên, số điện thoại, email, địa chỉ, ngày sinh, số giấy tờ, đường dẫn hồ sơ cá nhân, ảnh; và thông tin về người tham chiếu nếu có.
        - Thời điểm bạn đồng ý và thời điểm tải lên.

        3. Khử định danh và lưu trữ
        - Ngay sau khi tải lên, hệ thống trích xuất văn bản và thay thông tin định danh bằng nhãn như [NAME], [EMAIL]. Ảnh không được trích xuất.
        - Văn bản đã khử định danh được lưu với một mã giả danh, tách khỏi tài khoản của bạn. Tệp gốc, liên kết giữa tài khoản và mã giả danh, và các giá trị đã bị thay được lưu riêng trong kho dữ liệu định danh; chỉ nhóm nghiên cứu được truy cập.
        - Chỉ văn bản đã khử định danh được dùng để gán nhãn và huấn luyện mô hình. CV chưa khử định danh không bao giờ được gửi tới dịch vụ AI của bên thứ ba.
        - Mọi thao tác đọc và ghi dữ liệu CV đều được ghi nhật ký: ai, khi nào, với mục đích gì.

        4. Thời gian lưu
        Tệp gốc, liên kết với tài khoản và các giá trị định danh được tự động xóa sau {retention_months} tháng kể từ khi tải lên. Văn bản đã khử định danh được giữ để phục vụ nghiên cứu đến [Cần điền: thời điểm kết thúc nghiên cứu], trừ khi bạn rút lui trước đó.

        5. Quyền rút lui
        Việc tham gia là tự nguyện. Bạn có thể xóa từng CV hoặc rút lại đồng ý bất kỳ lúc nào trong mục "CV của tôi", không cần nêu lý do và không chịu bất lợi nào. Khi bạn rút lui, hệ thống xóa tệp gốc, văn bản đã khử định danh và dữ liệu phân tích liên quan. Mô hình đã huấn luyện và kết quả tổng hợp đã công bố trước thời điểm rút lui không thể hoàn tác, nhưng không chứa thông tin định danh của bạn. Sau khi liên kết với tài khoản bị xóa theo thời hạn lưu, dữ liệu còn lại không còn truy ngược được về bạn nên không thể xóa theo yêu cầu.

        6. Phạm vi sử dụng
        Dữ liệu chỉ được dùng cho nghiên cứu này: gán nhãn bởi người gán nhãn đã được hướng dẫn, huấn luyện và đánh giá mô hình, và báo cáo kết quả ở dạng tổng hợp. Trích đoạn ngắn đã khử định danh có thể được dùng làm ví dụ trong luận văn. Dữ liệu không được bán hay chia sẻ cho mục đích thương mại.

        7. Liên hệ
        [Cần điền: họ tên và email người phụ trách nghiên cứu]. [Cần điền: giảng viên hướng dẫn hoặc hội đồng đạo đức, nếu có].
        """;

    public const string BodyEn = """
        1. Purpose
        The study "Machine learning methods for assessing AI-use competency" is carried out by [To fill: researcher name], [To fill: institution]. Your CV is used to build and evaluate machine learning models that infer AI-use competency across seven groups, and to compare with your test results if you take the test. Results are not used for hiring or for decisions about you.

        2. Data collected
        - The CV file you upload (PDF or DOCX) and its content: education, experience, projects, skills, certifications, activities.
        - Identifying information in the CV: name, phone, e-mail, address, date of birth, ID numbers, profile links, photo; and details of referees, if any.
        - When you consented and when you uploaded.

        3. De-identification and storage
        - Right after upload, the system extracts the text and replaces identifying information with labels such as [NAME] and [EMAIL]. Photos are not extracted.
        - The de-identified text is stored under a pseudonym, separate from your account. The original file, the link between your account and the pseudonym, and the replaced values are kept apart in an identity vault that only the research team can access.
        - Only de-identified text is used for annotation and model training. A CV that has not been de-identified is never sent to a third-party AI service.
        - Every read and write of CV data is logged: who, when and for what purpose.

        4. Retention
        The original file, the link to your account and the identifying values are deleted automatically {retention_months} months after upload. The de-identified text is kept for the research until [To fill: end of the study], unless you withdraw earlier.

        5. Withdrawal
        Taking part is voluntary. You can delete a CV or withdraw your consent at any time under "My CV", without giving a reason and without any disadvantage. When you withdraw, the system deletes the original file, the de-identified text and related analysis data. Models trained and aggregate results published before you withdraw cannot be undone, but they contain no identifying information about you. Once the link to your account has been deleted at the end of the retention period, the remaining data can no longer be traced to you and so cannot be deleted on request.

        6. Scope of use
        The data is used only for this study: annotation by trained annotators, model training and evaluation, and aggregate reporting. Short de-identified excerpts may appear as examples in the thesis. The data is not sold or shared for commercial purposes.

        7. Contact
        [To fill: name and e-mail of the responsible researcher]. [To fill: supervisor or ethics committee, if any].
        """;

    public static CvConsentForm Draft { get; } = new()
    {
        Id = 1,
        Version = "consent-v1-draft",
        Status = "Draft",
        IsActive = false,
        Title = "Phiếu đồng thuận tham gia nghiên cứu: phân tích CV / Research consent: CV analysis",
        BodyVi = BodyVi,
        BodyEn = BodyEn,
        RetentionMonths = 24,
        Confirmations = Confirmations,
        CreatedAt = new DateTimeOffset(2026, 11, 4, 0, 0, 0, TimeSpan.Zero)
    };

    public static string Render(string body, int retentionMonths) =>
        body.Replace(RetentionToken, retentionMonths.ToString(System.Globalization.CultureInfo.InvariantCulture));
}
