using System;
using Microsoft.EntityFrameworkCore.Migrations;
using Npgsql.EntityFrameworkCore.PostgreSQL.Metadata;

#nullable disable

namespace AiCompetency.Api.Migrations
{
    /// <inheritdoc />
    public partial class AddCvAnnotation : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.AddColumn<string>(
                name: "provenance",
                table: "cv_documents",
                type: "jsonb",
                nullable: true);

            migrationBuilder.CreateTable(
                name: "cv_adjudications",
                columns: table => new
                {
                    id = table.Column<long>(type: "bigint", nullable: false)
                        .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                    document_id = table.Column<Guid>(type: "uuid", nullable: false),
                    group_code = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    level = table.Column<int>(type: "integer", nullable: false),
                    spans = table.Column<string>(type: "jsonb", nullable: false),
                    reason = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    note = table.Column<string>(type: "text", nullable: true),
                    adjudicator_id = table.Column<string>(type: "character varying(450)", maxLength: 450, nullable: false),
                    guideline_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    framework_version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    preprocessing_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    updated_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_adjudications", x => x.id);
                    table.CheckConstraint("ck_cv_adjudications_group", "group_code IN ('FOUNDATION','DATA','CRITICAL_THINKING','APPLICATION','ETHICS','TOOLS','FUTURE_OF_WORK')");
                    table.CheckConstraint("ck_cv_adjudications_level", "level BETWEEN 0 AND 3");
                    table.CheckConstraint("ck_cv_adjudications_reason", "reason IN ('disagreement','test_review','correction')");
                    table.CheckConstraint("ck_cv_adjudications_spans", "(level = 0) = (spans = '[]')");
                    table.ForeignKey(
                        name: "FK_cv_adjudications_cv_documents_document_id",
                        column: x => x.document_id,
                        principalTable: "cv_documents",
                        principalColumn: "id",
                        onDelete: ReferentialAction.Cascade);
                });

            migrationBuilder.CreateTable(
                name: "cv_annotation_tasks",
                columns: table => new
                {
                    id = table.Column<long>(type: "bigint", nullable: false)
                        .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                    document_id = table.Column<Guid>(type: "uuid", nullable: false),
                    annotator = table.Column<string>(type: "character varying(8)", maxLength: 8, nullable: false),
                    status = table.Column<string>(type: "character varying(16)", maxLength: 16, nullable: false),
                    attempts = table.Column<int>(type: "integer", nullable: false),
                    error_code = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: true),
                    requested_by = table.Column<string>(type: "character varying(450)", maxLength: 450, nullable: true),
                    requested_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false),
                    started_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                    completed_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_annotation_tasks", x => x.id);
                    table.CheckConstraint("ck_cv_annotation_tasks_annotator", "annotator IN ('A','B')");
                    table.CheckConstraint("ck_cv_annotation_tasks_status", "status IN ('Pending','Processing','Done','Failed')");
                    table.ForeignKey(
                        name: "FK_cv_annotation_tasks_cv_documents_document_id",
                        column: x => x.document_id,
                        principalTable: "cv_documents",
                        principalColumn: "id",
                        onDelete: ReferentialAction.Cascade);
                });

            migrationBuilder.CreateTable(
                name: "cv_annotations",
                columns: table => new
                {
                    id = table.Column<Guid>(type: "uuid", nullable: false),
                    document_id = table.Column<Guid>(type: "uuid", nullable: false),
                    annotator_id = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    annotator_kind = table.Column<string>(type: "character varying(16)", maxLength: 16, nullable: false),
                    model = table.Column<string>(type: "character varying(128)", maxLength: 128, nullable: false),
                    prompt_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    temperature = table.Column<double>(type: "double precision", nullable: false),
                    seed = table.Column<int>(type: "integer", nullable: true),
                    endpoint_host = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: true),
                    guideline_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    framework_version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    preprocessing_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    labels = table.Column<string>(type: "jsonb", nullable: false),
                    usage = table.Column<string>(type: "jsonb", nullable: true),
                    reply_sha256 = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: true),
                    created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_annotations", x => x.id);
                    table.CheckConstraint("ck_cv_annotations_kind", "annotator_kind IN ('llm','human')");
                    table.ForeignKey(
                        name: "FK_cv_annotations_cv_documents_document_id",
                        column: x => x.document_id,
                        principalTable: "cv_documents",
                        principalColumn: "id",
                        onDelete: ReferentialAction.Cascade);
                });

            migrationBuilder.CreateTable(
                name: "cv_pii_verifications",
                columns: table => new
                {
                    id = table.Column<int>(type: "integer", nullable: false)
                        .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                    preprocessing_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    documents = table.Column<int>(type: "integer", nullable: false),
                    by_type = table.Column<string>(type: "jsonb", nullable: false),
                    passed = table.Column<bool>(type: "boolean", nullable: false),
                    notes = table.Column<string>(type: "text", nullable: true),
                    recorded_by = table.Column<string>(type: "character varying(450)", maxLength: 450, nullable: false),
                    recorded_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_pii_verifications", x => x.id);
                    table.CheckConstraint("ck_cv_pii_verifications_documents", "documents > 0");
                });

            migrationBuilder.CreateTable(
                name: "cv_review_requests",
                columns: table => new
                {
                    document_id = table.Column<Guid>(type: "uuid", nullable: false),
                    reason = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    requested_by = table.Column<string>(type: "character varying(450)", maxLength: 450, nullable: true),
                    requested_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_review_requests", x => x.document_id);
                    table.ForeignKey(
                        name: "FK_cv_review_requests_cv_documents_document_id",
                        column: x => x.document_id,
                        principalTable: "cv_documents",
                        principalColumn: "id",
                        onDelete: ReferentialAction.Cascade);
                });

            migrationBuilder.CreateIndex(
                name: "IX_cv_adjudications_document_id_group_code_framework_version_p~",
                table: "cv_adjudications",
                columns: new[] { "document_id", "group_code", "framework_version", "preprocessing_version" },
                unique: true);

            migrationBuilder.CreateIndex(
                name: "IX_cv_annotation_tasks_document_id_annotator",
                table: "cv_annotation_tasks",
                columns: new[] { "document_id", "annotator" },
                unique: true);

            migrationBuilder.CreateIndex(
                name: "IX_cv_annotation_tasks_status_requested_at",
                table: "cv_annotation_tasks",
                columns: new[] { "status", "requested_at" });

            migrationBuilder.CreateIndex(
                name: "IX_cv_annotations_document_id_annotator_id_created_at",
                table: "cv_annotations",
                columns: new[] { "document_id", "annotator_id", "created_at" });

            migrationBuilder.CreateIndex(
                name: "IX_cv_pii_verifications_preprocessing_version",
                table: "cv_pii_verifications",
                column: "preprocessing_version");
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropTable(
                name: "cv_adjudications");

            migrationBuilder.DropTable(
                name: "cv_annotation_tasks");

            migrationBuilder.DropTable(
                name: "cv_annotations");

            migrationBuilder.DropTable(
                name: "cv_pii_verifications");

            migrationBuilder.DropTable(
                name: "cv_review_requests");

            migrationBuilder.DropColumn(
                name: "provenance",
                table: "cv_documents");
        }
    }
}
