using System;
using Microsoft.EntityFrameworkCore.Migrations;
using Npgsql.EntityFrameworkCore.PostgreSQL.Metadata;

#nullable disable

namespace AiCompetency.Api.Migrations
{
    /// <inheritdoc />
    public partial class AddCvPredictions : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.CreateTable(
                name: "cv_model_bundles",
                columns: table => new
                {
                    version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    manifest_sha256 = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    manifest = table.Column<string>(type: "jsonb", nullable: false),
                    framework_version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    preprocessing_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    dictionary_version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    is_active = table.Column<bool>(type: "boolean", nullable: false),
                    registered_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false),
                    activated_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_model_bundles", x => x.version);
                    table.CheckConstraint("ck_cv_model_bundles_active", "NOT is_active OR activated_at IS NOT NULL");
                });

            migrationBuilder.CreateTable(
                name: "cv_predictions",
                columns: table => new
                {
                    id = table.Column<Guid>(type: "uuid", nullable: false),
                    cv_id = table.Column<Guid>(type: "uuid", nullable: false),
                    status = table.Column<string>(type: "character varying(16)", maxLength: 16, nullable: false),
                    trigger = table.Column<string>(type: "character varying(16)", maxLength: 16, nullable: false),
                    text_sha256 = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    model_version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    dictionary_version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: true),
                    preprocessing_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    framework_version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    tier_used = table.Column<string>(type: "character varying(16)", maxLength: 16, nullable: true),
                    fallback = table.Column<bool>(type: "boolean", nullable: false),
                    fallback_reason = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: true),
                    tier_attempts = table.Column<string>(type: "jsonb", nullable: true),
                    per_group = table.Column<string>(type: "jsonb", nullable: true),
                    needs_review = table.Column<bool>(type: "boolean", nullable: false),
                    latency_ms = table.Column<int>(type: "integer", nullable: true),
                    llm_model = table.Column<string>(type: "character varying(128)", maxLength: 128, nullable: true),
                    llm_cost = table.Column<decimal>(type: "numeric(12,6)", nullable: true),
                    attempts = table.Column<int>(type: "integer", nullable: false),
                    error_code = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: true),
                    requested_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false),
                    published_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                    started_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                    completed_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_predictions", x => x.id);
                    table.CheckConstraint("ck_cv_predictions_fallback", "fallback = (fallback_reason IS NOT NULL)");
                    table.CheckConstraint("ck_cv_predictions_result", "status <> 'Done' OR (tier_used IS NOT NULL AND per_group IS NOT NULL AND latency_ms IS NOT NULL AND completed_at IS NOT NULL AND dictionary_version IS NOT NULL)");
                    table.CheckConstraint("ck_cv_predictions_status", "status IN ('Queued','Processing','Done','Failed')");
                    table.CheckConstraint("ck_cv_predictions_tier", "tier_used IN ('tier0','tier1','tier3')");
                    table.CheckConstraint("ck_cv_predictions_trigger", "trigger IN ('upload','candidate','admin')");
                    table.ForeignKey(
                        name: "FK_cv_predictions_cv_documents_cv_id",
                        column: x => x.cv_id,
                        principalTable: "cv_documents",
                        principalColumn: "id",
                        onDelete: ReferentialAction.Cascade);
                    table.ForeignKey(
                        name: "FK_cv_predictions_cv_model_bundles_model_version",
                        column: x => x.model_version,
                        principalTable: "cv_model_bundles",
                        principalColumn: "version",
                        onDelete: ReferentialAction.Restrict);
                });

            migrationBuilder.CreateTable(
                name: "cv_prediction_feedback",
                columns: table => new
                {
                    id = table.Column<long>(type: "bigint", nullable: false)
                        .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                    prediction_id = table.Column<Guid>(type: "uuid", nullable: false),
                    group_code = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    level = table.Column<int>(type: "integer", nullable: false),
                    note = table.Column<string>(type: "character varying(1000)", maxLength: 1000, nullable: true),
                    reviewer_id = table.Column<string>(type: "character varying(450)", maxLength: 450, nullable: false),
                    updated_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_prediction_feedback", x => x.id);
                    table.CheckConstraint("ck_cv_prediction_feedback_group", "group_code IN ('FOUNDATION','DATA','CRITICAL_THINKING','APPLICATION','ETHICS','TOOLS','FUTURE_OF_WORK')");
                    table.CheckConstraint("ck_cv_prediction_feedback_level", "level BETWEEN 0 AND 3");
                    table.ForeignKey(
                        name: "FK_cv_prediction_feedback_cv_predictions_prediction_id",
                        column: x => x.prediction_id,
                        principalTable: "cv_predictions",
                        principalColumn: "id",
                        onDelete: ReferentialAction.Cascade);
                });

            migrationBuilder.CreateIndex(
                name: "IX_cv_model_bundles_is_active",
                table: "cv_model_bundles",
                column: "is_active",
                unique: true,
                filter: "is_active = true");

            migrationBuilder.CreateIndex(
                name: "IX_cv_prediction_feedback_prediction_id_group_code",
                table: "cv_prediction_feedback",
                columns: new[] { "prediction_id", "group_code" },
                unique: true);

            migrationBuilder.CreateIndex(
                name: "IX_cv_predictions_cv_id_requested_at",
                table: "cv_predictions",
                columns: new[] { "cv_id", "requested_at" });

            migrationBuilder.CreateIndex(
                name: "IX_cv_predictions_model_version",
                table: "cv_predictions",
                column: "model_version");

            migrationBuilder.CreateIndex(
                name: "IX_cv_predictions_status_requested_at",
                table: "cv_predictions",
                columns: new[] { "status", "requested_at" });

            migrationBuilder.CreateIndex(
                name: "ux_cv_predictions_in_flight",
                table: "cv_predictions",
                column: "cv_id",
                unique: true,
                filter: "status IN ('Queued','Processing')");
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropTable(
                name: "cv_prediction_feedback");

            migrationBuilder.DropTable(
                name: "cv_predictions");

            migrationBuilder.DropTable(
                name: "cv_model_bundles");
        }
    }
}
