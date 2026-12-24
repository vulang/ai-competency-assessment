using System;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace AiCompetency.Api.Migrations.Vault
{
    /// <inheritdoc />
    public partial class AddIntegrationReports : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.CreateTable(
                name: "integration_reports",
                schema: "vault",
                columns: table => new
                {
                    id = table.Column<Guid>(type: "uuid", nullable: false),
                    pseudo_id = table.Column<Guid>(type: "uuid", nullable: false),
                    cv_id = table.Column<Guid>(type: "uuid", nullable: false),
                    cv_prediction_id = table.Column<Guid>(type: "uuid", nullable: false),
                    test_session_id = table.Column<Guid>(type: "uuid", nullable: false),
                    rules_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    per_group = table.Column<string>(type: "jsonb", nullable: false),
                    created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_integration_reports", x => x.id);
                    table.ForeignKey(
                        name: "FK_integration_reports_cv_subjects_pseudo_id",
                        column: x => x.pseudo_id,
                        principalSchema: "vault",
                        principalTable: "cv_subjects",
                        principalColumn: "pseudo_id",
                        onDelete: ReferentialAction.Cascade);
                });

            migrationBuilder.CreateIndex(
                name: "IX_integration_reports_cv_id",
                schema: "vault",
                table: "integration_reports",
                column: "cv_id");

            migrationBuilder.CreateIndex(
                name: "IX_integration_reports_cv_prediction_id_test_session_id_rules_~",
                schema: "vault",
                table: "integration_reports",
                columns: new[] { "cv_prediction_id", "test_session_id", "rules_version" },
                unique: true);

            migrationBuilder.CreateIndex(
                name: "IX_integration_reports_pseudo_id",
                schema: "vault",
                table: "integration_reports",
                column: "pseudo_id");
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropTable(
                name: "integration_reports",
                schema: "vault");
        }
    }
}
