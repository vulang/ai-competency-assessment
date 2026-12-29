using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace AiCompetency.Api.Migrations
{
    /// <inheritdoc />
    public partial class AllowBranchETier : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropCheckConstraint(
                name: "ck_cv_predictions_tier",
                table: "cv_predictions");

            migrationBuilder.AddCheckConstraint(
                name: "ck_cv_predictions_tier",
                table: "cv_predictions",
                sql: "tier_used IN ('tier0','tier1','tier3','branch_e')");
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropCheckConstraint(
                name: "ck_cv_predictions_tier",
                table: "cv_predictions");

            migrationBuilder.AddCheckConstraint(
                name: "ck_cv_predictions_tier",
                table: "cv_predictions",
                sql: "tier_used IN ('tier0','tier1','tier3')");
        }
    }
}
