using System.ComponentModel.DataAnnotations;
using System.ComponentModel.DataAnnotations.Schema;

namespace AiCompetency.Api.Models;

// PII vault (schema "vault", VaultDbContext). Everything that identifies a person lives here and
// nowhere else: the user ↔ pseudonym link, consent records, original files and replaced values
// (thesis §2.4.3, §2.15). Analysis tables refer to people only by pseudonym.

/// <summary>The only link between an account and the pseudonym used in analysis data.</summary>
[Table("cv_subjects")]
public class CvSubject
{
    [Key, Column("pseudo_id")]
    public Guid PseudoId { get; set; }

    [Column("user_id"), MaxLength(450)]
    public string UserId { get; set; } = string.Empty;

    [Column("created_at")]
    public DateTimeOffset CreatedAt { get; set; } = DateTimeOffset.UtcNow;
}

/// <summary>A participant's agreement to one consent form version; kept after withdrawal.</summary>
[Table("cv_consents")]
public class CvConsent
{
    [Key, Column("id")]
    public long Id { get; set; }

    [Column("user_id"), MaxLength(450)]
    public string UserId { get; set; } = string.Empty;

    [Column("form_version"), MaxLength(64)]
    public string FormVersion { get; set; } = string.Empty;

    /// <summary>SHA-256 of the exact Vietnamese and English text shown.</summary>
    [Column("text_sha256"), MaxLength(64)]
    public string TextSha256 { get; set; } = string.Empty;

    [Column("confirmations", TypeName = "jsonb")]
    public string Confirmations { get; set; } = "[]";

    [Column("retention_months")]
    public int RetentionMonths { get; set; }

    [Column("accepted_at")]
    public DateTimeOffset AcceptedAt { get; set; } = DateTimeOffset.UtcNow;

    [Column("withdrawn_at")]
    public DateTimeOffset? WithdrawnAt { get; set; }
}

/// <summary>Original upload stored in the cv-raw bucket. The row is deleted with the file.</summary>
[Table("cv_files")]
public class CvFile
{
    /// <summary>Same ID as the analysis cv_documents row.</summary>
    [Key, Column("document_id")]
    public Guid DocumentId { get; set; }

    [Column("pseudo_id")]
    public Guid PseudoId { get; set; }

    [Column("object_key"), MaxLength(128)]
    public string ObjectKey { get; set; } = string.Empty;

    [Column("original_file_name"), MaxLength(255)]
    public string OriginalFileName { get; set; } = string.Empty;

    [Column("content_type"), MaxLength(128)]
    public string ContentType { get; set; } = string.Empty;

    [Column("size_bytes")]
    public long SizeBytes { get; set; }

    [Column("sha256"), MaxLength(64)]
    public string Sha256 { get; set; } = string.Empty;

    [Column("uploaded_at")]
    public DateTimeOffset UploadedAt { get; set; } = DateTimeOffset.UtcNow;

    [Column("purge_after")]
    public DateTimeOffset PurgeAfter { get; set; }
}

/// <summary>A value replaced by a token in the de-identified text, with the token's offsets there.</summary>
[Table("cv_pii_entities")]
public class CvPiiEntity
{
    [Key, Column("id")]
    public long Id { get; set; }

    [Column("document_id")]
    public Guid DocumentId { get; set; }

    [Column("entity_type"), MaxLength(16)]
    public string EntityType { get; set; } = string.Empty;

    [Column("token"), MaxLength(32)]
    public string Token { get; set; } = string.Empty;

    [Column("start_offset")]
    public int StartOffset { get; set; }

    [Column("end_offset")]
    public int EndOffset { get; set; }

    [Column("value")]
    public string Value { get; set; } = string.Empty;

    [Column("detector"), MaxLength(64)]
    public string Detector { get; set; } = string.Empty;
}

/// <summary>
/// Append-only record of every read and write of CV data: who, when, what and for which purpose.
/// A participant acting on their own data is recorded as role "subject" without an account ID, so the
/// log does not keep a person ↔ pseudonym link once the subject row is deleted.
/// </summary>
[Table("cv_audit_log")]
public class CvAuditEntry
{
    [Key, Column("id")]
    public long Id { get; set; }

    [Column("occurred_at")]
    public DateTimeOffset OccurredAt { get; set; } = DateTimeOffset.UtcNow;

    [Column("actor_id"), MaxLength(450)]
    public string? ActorId { get; set; }

    [Column("actor_role"), MaxLength(32)]
    public string ActorRole { get; set; } = string.Empty;

    [Column("action"), MaxLength(32)]
    public string Action { get; set; } = string.Empty;

    [Column("purpose"), MaxLength(32)]
    public string Purpose { get; set; } = string.Empty;

    [Column("pseudo_id")]
    public Guid? PseudoId { get; set; }

    [Column("document_id")]
    public Guid? DocumentId { get; set; }

    [Column("detail"), MaxLength(256)]
    public string? Detail { get; set; }
}

/// <summary>
/// The comparison of one CV profile with one test profile. It joins a pseudonym's CV to a test session, which
/// belongs to an account, so it is kept in the vault and deleted with the CV or with the account link.
/// </summary>
[Table("integration_reports")]
public class IntegrationReport
{
    [Key, Column("id")]
    public Guid Id { get; set; }

    [Column("pseudo_id")]
    public Guid PseudoId { get; set; }

    [Column("cv_id")]
    public Guid CvId { get; set; }

    [Column("cv_prediction_id")]
    public Guid CvPredictionId { get; set; }

    [Column("test_session_id")]
    public Guid TestSessionId { get; set; }

    [Column("rules_version"), MaxLength(32)]
    public string RulesVersion { get; set; } = string.Empty;

    /// <summary>The seven groups in snake_case: both levels, percent correct, state and recommendation.</summary>
    [Column("per_group", TypeName = "jsonb")]
    public string PerGroup { get; set; } = "[]";

    [Column("created_at")]
    public DateTimeOffset CreatedAt { get; set; } = DateTimeOffset.UtcNow;
}
