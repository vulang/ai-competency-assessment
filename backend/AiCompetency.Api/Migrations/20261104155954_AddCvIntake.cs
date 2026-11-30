using System;
using Microsoft.EntityFrameworkCore.Migrations;
using Npgsql.EntityFrameworkCore.PostgreSQL.Metadata;

#nullable disable

namespace AiCompetency.Api.Migrations
{
    /// <inheritdoc />
    public partial class AddCvIntake : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.CreateTable(
                name: "cv_consent_forms",
                columns: table => new
                {
                    id = table.Column<int>(type: "integer", nullable: false)
                        .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                    version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    status = table.Column<string>(type: "character varying(16)", maxLength: 16, nullable: false),
                    is_active = table.Column<bool>(type: "boolean", nullable: false),
                    title = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: false),
                    body_vi = table.Column<string>(type: "text", nullable: false),
                    body_en = table.Column<string>(type: "text", nullable: false),
                    retention_months = table.Column<int>(type: "integer", nullable: false),
                    confirmations = table.Column<string>(type: "jsonb", nullable: false),
                    approved_by = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: true),
                    approval_notes = table.Column<string>(type: "text", nullable: true),
                    published_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                    created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_consent_forms", x => x.id);
                    table.CheckConstraint("ck_cv_consent_forms_publication", "(status = 'Draft' AND published_at IS NULL AND NOT is_active) OR (status = 'Published' AND published_at IS NOT NULL AND approved_by IS NOT NULL)");
                    table.CheckConstraint("ck_cv_consent_forms_retention", "retention_months BETWEEN 1 AND 120");
                });

            migrationBuilder.CreateTable(
                name: "cv_documents",
                columns: table => new
                {
                    id = table.Column<Guid>(type: "uuid", nullable: false),
                    pseudo_id = table.Column<Guid>(type: "uuid", nullable: false),
                    source = table.Column<string>(type: "character varying(1)", maxLength: 1, nullable: false),
                    is_synthetic = table.Column<bool>(type: "boolean", nullable: false),
                    status = table.Column<string>(type: "character varying(16)", maxLength: 16, nullable: false),
                    format = table.Column<string>(type: "character varying(8)", maxLength: 8, nullable: false),
                    preprocessing_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: true),
                    text = table.Column<string>(type: "text", nullable: true),
                    sections = table.Column<string>(type: "jsonb", nullable: true),
                    quality_flags = table.Column<string>(type: "jsonb", nullable: false),
                    auto_inference_allowed = table.Column<bool>(type: "boolean", nullable: false),
                    quality_metrics = table.Column<string>(type: "jsonb", nullable: true),
                    languages = table.Column<string>(type: "jsonb", nullable: true),
                    institutions = table.Column<string>(type: "jsonb", nullable: true),
                    extraction = table.Column<string>(type: "jsonb", nullable: true),
                    pii_counts = table.Column<string>(type: "jsonb", nullable: true),
                    error_code = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: true),
                    attempts = table.Column<int>(type: "integer", nullable: false),
                    created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false),
                    processing_started_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                    processed_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_documents", x => x.id);
                    table.CheckConstraint("ck_cv_documents_inference", "NOT auto_inference_allowed OR status = 'Ready'");
                    table.CheckConstraint("ck_cv_documents_processed", "status NOT IN ('Ready','NeedsReview') OR (text IS NOT NULL AND preprocessing_version IS NOT NULL AND processed_at IS NOT NULL)");
                    table.CheckConstraint("ck_cv_documents_source", "source IN ('A','B','C','D')");
                    table.CheckConstraint("ck_cv_documents_status", "status IN ('Pending','Processing','Ready','NeedsReview','Failed')");
                    table.CheckConstraint("ck_cv_documents_synthetic", "(source = 'D') = is_synthetic");
                });

            migrationBuilder.InsertData(
                table: "cv_consent_forms",
                columns: new[] { "id", "approval_notes", "approved_by", "body_en", "body_vi", "confirmations", "created_at", "is_active", "published_at", "retention_months", "status", "title", "version" },
                values: new object[] { 1, null, null, "1. Purpose\nThe study \"Machine learning methods for assessing AI-use competency\" is carried out by [To fill: researcher name], [To fill: institution]. Your CV is used to build and evaluate machine learning models that infer AI-use competency across seven groups, and to compare with your test results if you take the test. Results are not used for hiring or for decisions about you.\n\n2. Data collected\n- The CV file you upload (PDF or DOCX) and its content: education, experience, projects, skills, certifications, activities.\n- Identifying information in the CV: name, phone, e-mail, address, date of birth, ID numbers, profile links, photo; and details of referees, if any.\n- When you consented and when you uploaded.\n\n3. De-identification and storage\n- Right after upload, the system extracts the text and replaces identifying information with labels such as [NAME] and [EMAIL]. Photos are not extracted.\n- The de-identified text is stored under a pseudonym, separate from your account. The original file, the link between your account and the pseudonym, and the replaced values are kept apart in an identity vault that only the research team can access.\n- Only de-identified text is used for annotation and model training. A CV that has not been de-identified is never sent to a third-party AI service.\n- Every read and write of CV data is logged: who, when and for what purpose.\n\n4. Retention\nThe original file, the link to your account and the identifying values are deleted automatically {retention_months} months after upload. The de-identified text is kept for the research until [To fill: end of the study], unless you withdraw earlier.\n\n5. Withdrawal\nTaking part is voluntary. You can delete a CV or withdraw your consent at any time under \"My CV\", without giving a reason and without any disadvantage. When you withdraw, the system deletes the original file, the de-identified text and related analysis data. Models trained and aggregate results published before you withdraw cannot be undone, but they contain no identifying information about you. Once the link to your account has been deleted at the end of the retention period, the remaining data can no longer be traced to you and so cannot be deleted on request.\n\n6. Scope of use\nThe data is used only for this study: annotation by trained annotators, model training and evaluation, and aggregate reporting. Short de-identified excerpts may appear as examples in the thesis. The data is not sold or shared for commercial purposes.\n\n7. Contact\n[To fill: name and e-mail of the responsible researcher]. [To fill: supervisor or ethics committee, if any].", "1. Mục đích\nNghiên cứu \"Nghiên cứu phương pháp học máy trong đánh giá năng lực sử dụng AI\" do [Cần điền: họ tên nghiên cứu viên], [Cần điền: đơn vị/trường] thực hiện. CV của bạn được dùng để xây dựng và đánh giá các mô hình học máy suy luận năng lực sử dụng AI theo bảy nhóm năng lực, và để so sánh với kết quả bài trắc nghiệm nếu bạn làm bài. Kết quả không được dùng để tuyển dụng hay ra quyết định về cá nhân bạn.\n\n2. Dữ liệu được thu thập\n- Tệp CV bạn tải lên (PDF hoặc DOCX) và nội dung của nó: học vấn, kinh nghiệm, dự án, kỹ năng, chứng chỉ, hoạt động.\n- Thông tin định danh có trong CV: họ tên, số điện thoại, email, địa chỉ, ngày sinh, số giấy tờ, đường dẫn hồ sơ cá nhân, ảnh; và thông tin về người tham chiếu nếu có.\n- Thời điểm bạn đồng ý và thời điểm tải lên.\n\n3. Khử định danh và lưu trữ\n- Ngay sau khi tải lên, hệ thống trích xuất văn bản và thay thông tin định danh bằng nhãn như [NAME], [EMAIL]. Ảnh không được trích xuất.\n- Văn bản đã khử định danh được lưu với một mã giả danh, tách khỏi tài khoản của bạn. Tệp gốc, liên kết giữa tài khoản và mã giả danh, và các giá trị đã bị thay được lưu riêng trong kho dữ liệu định danh; chỉ nhóm nghiên cứu được truy cập.\n- Chỉ văn bản đã khử định danh được dùng để gán nhãn và huấn luyện mô hình. CV chưa khử định danh không bao giờ được gửi tới dịch vụ AI của bên thứ ba.\n- Mọi thao tác đọc và ghi dữ liệu CV đều được ghi nhật ký: ai, khi nào, với mục đích gì.\n\n4. Thời gian lưu\nTệp gốc, liên kết với tài khoản và các giá trị định danh được tự động xóa sau {retention_months} tháng kể từ khi tải lên. Văn bản đã khử định danh được giữ để phục vụ nghiên cứu đến [Cần điền: thời điểm kết thúc nghiên cứu], trừ khi bạn rút lui trước đó.\n\n5. Quyền rút lui\nViệc tham gia là tự nguyện. Bạn có thể xóa từng CV hoặc rút lại đồng ý bất kỳ lúc nào trong mục \"CV của tôi\", không cần nêu lý do và không chịu bất lợi nào. Khi bạn rút lui, hệ thống xóa tệp gốc, văn bản đã khử định danh và dữ liệu phân tích liên quan. Mô hình đã huấn luyện và kết quả tổng hợp đã công bố trước thời điểm rút lui không thể hoàn tác, nhưng không chứa thông tin định danh của bạn. Sau khi liên kết với tài khoản bị xóa theo thời hạn lưu, dữ liệu còn lại không còn truy ngược được về bạn nên không thể xóa theo yêu cầu.\n\n6. Phạm vi sử dụng\nDữ liệu chỉ được dùng cho nghiên cứu này: gán nhãn bởi người gán nhãn đã được hướng dẫn, huấn luyện và đánh giá mô hình, và báo cáo kết quả ở dạng tổng hợp. Trích đoạn ngắn đã khử định danh có thể được dùng làm ví dụ trong luận văn. Dữ liệu không được bán hay chia sẻ cho mục đích thương mại.\n\n7. Liên hệ\n[Cần điền: họ tên và email người phụ trách nghiên cứu]. [Cần điền: giảng viên hướng dẫn hoặc hội đồng đạo đức, nếu có].", "[{\"code\":\"read\",\"textVi\":\"Tôi đã đọc và hiểu các thông tin trên.\",\"textEn\":\"I have read and understood the information above.\"},\n {\"code\":\"adult\",\"textVi\":\"Tôi từ đủ 18 tuổi trở lên.\",\"textEn\":\"I am 18 or older.\"},\n {\"code\":\"processing\",\"textVi\":\"Tôi đồng ý để CV của tôi được khử định danh và sử dụng cho nghiên cứu như mô tả.\",\"textEn\":\"I agree that my CV is de-identified and used for this research as described.\"},\n {\"code\":\"withdrawal\",\"textVi\":\"Tôi hiểu rằng tôi có thể rút lui bất kỳ lúc nào mà không cần nêu lý do.\",\"textEn\":\"I understand that I can withdraw at any time without giving a reason.\"}]", new DateTimeOffset(new DateTime(2026, 11, 4, 0, 0, 0, 0, DateTimeKind.Unspecified), new TimeSpan(0, 0, 0, 0, 0)), false, null, 24, "Draft", "Phiếu đồng thuận tham gia nghiên cứu: phân tích CV / Research consent: CV analysis", "consent-v1-draft" });

            migrationBuilder.Sql("""
                DO $$ BEGIN
                    PERFORM setval(pg_get_serial_sequence('cv_consent_forms', 'id'), GREATEST((SELECT MAX(id) FROM cv_consent_forms), 1));
                END $$;
                """);

            migrationBuilder.CreateIndex(
                name: "IX_cv_consent_forms_is_active",
                table: "cv_consent_forms",
                column: "is_active",
                unique: true,
                filter: "is_active = true");

            migrationBuilder.CreateIndex(
                name: "IX_cv_consent_forms_version",
                table: "cv_consent_forms",
                column: "version",
                unique: true);

            migrationBuilder.CreateIndex(
                name: "IX_cv_documents_pseudo_id",
                table: "cv_documents",
                column: "pseudo_id");

            migrationBuilder.CreateIndex(
                name: "IX_cv_documents_status_created_at",
                table: "cv_documents",
                columns: new[] { "status", "created_at" });
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropTable(
                name: "cv_consent_forms");

            migrationBuilder.DropTable(
                name: "cv_documents");
        }
    }
}
