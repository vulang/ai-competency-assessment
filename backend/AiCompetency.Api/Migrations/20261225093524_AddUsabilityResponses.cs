using System;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace AiCompetency.Api.Migrations
{
    /// <inheritdoc />
    public partial class AddUsabilityResponses : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.CreateTable(
                name: "usability_responses",
                columns: table => new
                {
                    user_id = table.Column<string>(type: "character varying(450)", maxLength: 450, nullable: false),
                    instrument_version = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    language = table.Column<string>(type: "character varying(2)", maxLength: 2, nullable: false),
                    answers = table.Column<int[]>(type: "integer[]", nullable: false),
                    comment = table.Column<string>(type: "character varying(2000)", maxLength: 2000, nullable: true),
                    used_cv = table.Column<bool>(type: "boolean", nullable: false),
                    used_test = table.Column<bool>(type: "boolean", nullable: false),
                    submitted_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_usability_responses", x => x.user_id);
                    table.CheckConstraint("ck_usability_responses_answers", "cardinality(answers) = 10 AND 1 <= ALL (answers) AND 5 >= ALL (answers)");
                    table.CheckConstraint("ck_usability_responses_language", "language IN ('vi','en')");
                    table.CheckConstraint("ck_usability_responses_used", "used_cv OR used_test");
                    table.ForeignKey(
                        name: "FK_usability_responses_AspNetUsers_user_id",
                        column: x => x.user_id,
                        principalTable: "AspNetUsers",
                        principalColumn: "Id",
                        onDelete: ReferentialAction.Cascade);
                });
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropTable(
                name: "usability_responses");
        }
    }
}
