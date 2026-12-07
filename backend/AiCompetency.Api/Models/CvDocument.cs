using System.ComponentModel.DataAnnotations;
using System.ComponentModel.DataAnnotations.Schema;

namespace AiCompetency.Api.Models;

public static class CvStatus
{
    public const string Pending = "Pending";
    public const string Processing = "Processing";
    /// <summary>Preprocessed and fit for automatic inference.</summary>
    public const string Ready = "Ready";
    /// <summary>Preprocessed, but quality flags refuse automatic inference (thesis §2.5).</summary>
    public const string NeedsReview = "NeedsReview";
    public const string Failed = "Failed";
}

/// <summary>
/// De-identified CV text and preprocessing output (thesis §2.4.3, §2.5). Rows carry only a pseudonym:
/// the link to a person, the original file and the replaced PII values are kept in the vault schema.
/// </summary>
[Table("cv_documents")]
public class CvDocument
{
    [Key, Column("id")]
    public Guid Id { get; set; }

    [Column("pseudo_id")]
    public Guid PseudoId { get; set; }

    /// <summary>A real CV given with consent, B public resume, C job posting, D synthetic (thesis §2.4.1).</summary>
    [Column("source"), MaxLength(1)]
    public string Source { get; set; } = "A";

    [Column("is_synthetic")]
    public bool IsSynthetic { get; set; }

    [Column("status"), MaxLength(16)]
    public string Status { get; set; } = CvStatus.Pending;

    [Column("format"), MaxLength(8)]
    public string Format { get; set; } = string.Empty;

    [Column("preprocessing_version"), MaxLength(32)]
    public string? PreprocessingVersion { get; set; }

    [Column("text")]
    public string? Text { get; set; }

    /// <summary>Sections with label, heading and offsets into Text.</summary>
    [Column("sections", TypeName = "jsonb")]
    public string? Sections { get; set; }

    [Column("quality_flags", TypeName = "jsonb")]
    public string QualityFlags { get; set; } = "[]";

    [Column("auto_inference_allowed")]
    public bool AutoInferenceAllowed { get; set; }

    [Column("quality_metrics", TypeName = "jsonb")]
    public string? QualityMetrics { get; set; }

    [Column("languages", TypeName = "jsonb")]
    public string? Languages { get; set; }

    /// <summary>School and company spans, for the proxy-sensitivity configuration (thesis §1.3.4).</summary>
    [Column("institutions", TypeName = "jsonb")]
    public string? Institutions { get; set; }

    [Column("extraction", TypeName = "jsonb")]
    public string? Extraction { get; set; }

    /// <summary>Number of replaced values by type; the values themselves are in the vault.</summary>
    [Column("pii_counts", TypeName = "jsonb")]
    public string? PiiCounts { get; set; }

    /// <summary>
    /// Where an imported (source B, C or D) document came from: dataset, licence, generator and scenario.
    /// Null for participants' uploads. Never a link to a person.
    /// </summary>
    [Column("provenance", TypeName = "jsonb")]
    public string? Provenance { get; set; }

    [Column("error_code"), MaxLength(64)]
    public string? ErrorCode { get; set; }

    [Column("attempts")]
    public int Attempts { get; set; }

    [Column("created_at")]
    public DateTimeOffset CreatedAt { get; set; } = DateTimeOffset.UtcNow;

    [Column("processing_started_at")]
    public DateTimeOffset? ProcessingStartedAt { get; set; }

    [Column("processed_at")]
    public DateTimeOffset? ProcessedAt { get; set; }
}

/// <summary>
/// Versioned consent form shown before a CV upload (thesis §2.4.3, Appendix C). Drafts are editable;
/// a published version is immutable and at most one is active.
/// </summary>
[Table("cv_consent_forms")]
public class CvConsentForm
{
    [Key, Column("id")]
    public int Id { get; set; }

    [Column("version"), MaxLength(64)]
    public string Version { get; set; } = string.Empty;

    [Column("status"), MaxLength(16)]
    public string Status { get; set; } = "Draft";

    [Column("is_active")]
    public bool IsActive { get; set; }

    [Column("title"), MaxLength(256)]
    public string Title { get; set; } = string.Empty;

    [Column("body_vi")]
    public string BodyVi { get; set; } = string.Empty;

    [Column("body_en")]
    public string BodyEn { get; set; } = string.Empty;

    /// <summary>Months after upload when the original file and its PII are deleted.</summary>
    [Column("retention_months")]
    public int RetentionMonths { get; set; } = 24;

    /// <summary>Statements the participant must confirm: [{ code, textVi, textEn }].</summary>
    [Column("confirmations", TypeName = "jsonb")]
    public string Confirmations { get; set; } = "[]";

    [Column("approved_by"), MaxLength(256)]
    public string? ApprovedBy { get; set; }

    [Column("approval_notes")]
    public string? ApprovalNotes { get; set; }

    [Column("published_at")]
    public DateTimeOffset? PublishedAt { get; set; }

    [Column("created_at")]
    public DateTimeOffset CreatedAt { get; set; } = DateTimeOffset.UtcNow;
}
