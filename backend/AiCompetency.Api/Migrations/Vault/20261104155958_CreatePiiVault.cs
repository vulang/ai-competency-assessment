using System;
using Microsoft.EntityFrameworkCore.Migrations;
using Npgsql.EntityFrameworkCore.PostgreSQL.Metadata;

#nullable disable

namespace AiCompetency.Api.Migrations.Vault
{
    /// <inheritdoc />
    public partial class CreatePiiVault : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.EnsureSchema(
                name: "vault");

            migrationBuilder.CreateTable(
                name: "cv_audit_log",
                schema: "vault",
                columns: table => new
                {
                    id = table.Column<long>(type: "bigint", nullable: false)
                        .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                    occurred_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false),
                    actor_id = table.Column<string>(type: "character varying(450)", maxLength: 450, nullable: true),
                    actor_role = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    action = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    purpose = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    pseudo_id = table.Column<Guid>(type: "uuid", nullable: true),
                    document_id = table.Column<Guid>(type: "uuid", nullable: true),
                    detail = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: true)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_audit_log", x => x.id);
                    table.CheckConstraint("ck_cv_audit_log_actor", "actor_role IN ('subject','admin','annotator','system')");
                });

            migrationBuilder.CreateTable(
                name: "cv_consents",
                schema: "vault",
                columns: table => new
                {
                    id = table.Column<long>(type: "bigint", nullable: false)
                        .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                    user_id = table.Column<string>(type: "character varying(450)", maxLength: 450, nullable: false),
                    form_version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    text_sha256 = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    confirmations = table.Column<string>(type: "jsonb", nullable: false),
                    retention_months = table.Column<int>(type: "integer", nullable: false),
                    accepted_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false),
                    withdrawn_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_consents", x => x.id);
                });

            migrationBuilder.CreateTable(
                name: "cv_subjects",
                schema: "vault",
                columns: table => new
                {
                    pseudo_id = table.Column<Guid>(type: "uuid", nullable: false),
                    user_id = table.Column<string>(type: "character varying(450)", maxLength: 450, nullable: false),
                    created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_subjects", x => x.pseudo_id);
                });

            migrationBuilder.CreateTable(
                name: "cv_files",
                schema: "vault",
                columns: table => new
                {
                    document_id = table.Column<Guid>(type: "uuid", nullable: false),
                    pseudo_id = table.Column<Guid>(type: "uuid", nullable: false),
                    object_key = table.Column<string>(type: "character varying(128)", maxLength: 128, nullable: false),
                    original_file_name = table.Column<string>(type: "character varying(255)", maxLength: 255, nullable: false),
                    content_type = table.Column<string>(type: "character varying(128)", maxLength: 128, nullable: false),
                    size_bytes = table.Column<long>(type: "bigint", nullable: false),
                    sha256 = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                    uploaded_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false),
                    purge_after = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_files", x => x.document_id);
                    table.CheckConstraint("ck_cv_files_size", "size_bytes > 0");
                    table.ForeignKey(
                        name: "FK_cv_files_cv_subjects_pseudo_id",
                        column: x => x.pseudo_id,
                        principalSchema: "vault",
                        principalTable: "cv_subjects",
                        principalColumn: "pseudo_id",
                        onDelete: ReferentialAction.Restrict);
                });

            migrationBuilder.CreateTable(
                name: "cv_pii_entities",
                schema: "vault",
                columns: table => new
                {
                    id = table.Column<long>(type: "bigint", nullable: false)
                        .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                    document_id = table.Column<Guid>(type: "uuid", nullable: false),
                    entity_type = table.Column<string>(type: "character varying(16)", maxLength: 16, nullable: false),
                    token = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                    start_offset = table.Column<int>(type: "integer", nullable: false),
                    end_offset = table.Column<int>(type: "integer", nullable: false),
                    value = table.Column<string>(type: "text", nullable: false),
                    detector = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_cv_pii_entities", x => x.id);
                    table.CheckConstraint("ck_cv_pii_entities_offsets", "start_offset >= 0 AND end_offset > start_offset");
                    table.CheckConstraint("ck_cv_pii_entities_type", "entity_type IN ('EMAIL','URL','PHONE','ID_NUMBER','DOB','ADDRESS','NAME','DEMOGRAPHIC')");
                    table.ForeignKey(
                        name: "FK_cv_pii_entities_cv_files_document_id",
                        column: x => x.document_id,
                        principalSchema: "vault",
                        principalTable: "cv_files",
                        principalColumn: "document_id",
                        onDelete: ReferentialAction.Cascade);
                });

            migrationBuilder.CreateIndex(
                name: "IX_cv_audit_log_document_id",
                schema: "vault",
                table: "cv_audit_log",
                column: "document_id");

            migrationBuilder.CreateIndex(
                name: "IX_cv_audit_log_occurred_at",
                schema: "vault",
                table: "cv_audit_log",
                column: "occurred_at");

            migrationBuilder.CreateIndex(
                name: "IX_cv_consents_user_id_form_version",
                schema: "vault",
                table: "cv_consents",
                columns: new[] { "user_id", "form_version" },
                unique: true,
                filter: "withdrawn_at IS NULL");

            migrationBuilder.CreateIndex(
                name: "IX_cv_files_object_key",
                schema: "vault",
                table: "cv_files",
                column: "object_key",
                unique: true);

            migrationBuilder.CreateIndex(
                name: "IX_cv_files_pseudo_id",
                schema: "vault",
                table: "cv_files",
                column: "pseudo_id");

            migrationBuilder.CreateIndex(
                name: "IX_cv_files_purge_after",
                schema: "vault",
                table: "cv_files",
                column: "purge_after");

            migrationBuilder.CreateIndex(
                name: "IX_cv_pii_entities_document_id",
                schema: "vault",
                table: "cv_pii_entities",
                column: "document_id");

            migrationBuilder.CreateIndex(
                name: "IX_cv_subjects_user_id",
                schema: "vault",
                table: "cv_subjects",
                column: "user_id",
                unique: true);

            // The audit trail is append-only (thesis §2.4.3): updates, deletes and truncation are refused.
            migrationBuilder.Sql("""
                CREATE OR REPLACE FUNCTION vault.cv_audit_log_append_only() RETURNS trigger LANGUAGE plpgsql AS $fn$
                BEGIN
                    RAISE EXCEPTION 'vault.cv_audit_log is append-only';
                END $fn$;
                CREATE TRIGGER cv_audit_log_no_change BEFORE UPDATE OR DELETE ON vault.cv_audit_log
                    FOR EACH ROW EXECUTE FUNCTION vault.cv_audit_log_append_only();
                CREATE TRIGGER cv_audit_log_no_truncate BEFORE TRUNCATE ON vault.cv_audit_log
                    FOR EACH STATEMENT EXECUTE FUNCTION vault.cv_audit_log_append_only();
                """);
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.Sql("DROP FUNCTION IF EXISTS vault.cv_audit_log_append_only() CASCADE;");

            migrationBuilder.DropTable(
                name: "cv_audit_log",
                schema: "vault");

            migrationBuilder.DropTable(
                name: "cv_consents",
                schema: "vault");

            migrationBuilder.DropTable(
                name: "cv_pii_entities",
                schema: "vault");

            migrationBuilder.DropTable(
                name: "cv_files",
                schema: "vault");

            migrationBuilder.DropTable(
                name: "cv_subjects",
                schema: "vault");
        }
    }
}
