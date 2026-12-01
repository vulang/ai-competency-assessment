using System.ComponentModel.DataAnnotations;
using System.ComponentModel.DataAnnotations.Schema;

namespace AiCompetency.Api.Models;

// CV annotation (Phase 4, thesis §2.3, §2.4.2). Two LLM annotators label every CV independently;
// a person adjudicates groups where they disagree and reviews every CV of the locked test set.
// Labels and spans are stored as JSON in the analyzer's snake_case shape:
// [{ group, level, spans: [{ start, end, section, indicator }], rationale, issues }].

public static class CvAnnotationTaskStatus
{
    public const string Pending = "Pending";
    public const string Processing = "Processing";
    public const string Done = "Done";
    public const string Failed = "Failed";
}

/// <summary>Queue entry: one annotator to run on one document. The newest request replaces older ones.</summary>
[Table("cv_annotation_tasks")]
public class CvAnnotationTask
{
    [Key, Column("id")]
    public long Id { get; set; }

    [Column("document_id")]
    public Guid DocumentId { get; set; }

    /// <summary>Profile name in cv-analyzer: "A" or "B".</summary>
    [Column("annotator"), MaxLength(8)]
    public string Annotator { get; set; } = string.Empty;

    [Column("status"), MaxLength(16)]
    public string Status { get; set; } = CvAnnotationTaskStatus.Pending;

    [Column("attempts")]
    public int Attempts { get; set; }

    [Column("error_code"), MaxLength(64)]
    public string? ErrorCode { get; set; }

    [Column("requested_by"), MaxLength(450)]
    public string? RequestedBy { get; set; }

    [Column("requested_at")]
    public DateTimeOffset RequestedAt { get; set; } = DateTimeOffset.UtcNow;

    [Column("started_at")]
    public DateTimeOffset? StartedAt { get; set; }

    [Column("completed_at")]
    public DateTimeOffset? CompletedAt { get; set; }
}

/// <summary>One annotator's labels for all seven groups of one document. Rows are never edited.</summary>
[Table("cv_annotations")]
public class CvAnnotation
{
    [Key, Column("id")]
    public Guid Id { get; set; }

    [Column("document_id")]
    public Guid DocumentId { get; set; }

    /// <summary>"llm:A" or "llm:B".</summary>
    [Column("annotator_id"), MaxLength(64)]
    public string AnnotatorId { get; set; } = string.Empty;

    [Column("annotator_kind"), MaxLength(16)]
    public string AnnotatorKind { get; set; } = "llm";

    [Column("model"), MaxLength(128)]
    public string Model { get; set; } = string.Empty;

    [Column("prompt_version"), MaxLength(32)]
    public string PromptVersion { get; set; } = string.Empty;

    [Column("temperature")]
    public double Temperature { get; set; }

    [Column("seed")]
    public int? Seed { get; set; }

    [Column("endpoint_host"), MaxLength(256)]
    public string? EndpointHost { get; set; }

    [Column("guideline_version"), MaxLength(32)]
    public string GuidelineVersion { get; set; } = string.Empty;

    [Column("framework_version"), MaxLength(64)]
    public string FrameworkVersion { get; set; } = string.Empty;

    [Column("preprocessing_version"), MaxLength(32)]
    public string PreprocessingVersion { get; set; } = string.Empty;

    [Column("labels", TypeName = "jsonb")]
    public string Labels { get; set; } = "[]";

    [Column("usage", TypeName = "jsonb")]
    public string? Usage { get; set; }

    /// <summary>SHA-256 of the raw LLM reply; the reply itself repeats CV text and is not stored.</summary>
    [Column("reply_sha256"), MaxLength(64)]
    public string? ReplySha256 { get; set; }

    [Column("created_at")]
    public DateTimeOffset CreatedAt { get; set; } = DateTimeOffset.UtcNow;
}

public static class CvAdjudicationReason
{
    public const string Disagreement = "disagreement";
    public const string TestReview = "test_review";
    public const string Correction = "correction";
    public static readonly string[] All = [Disagreement, TestReview, Correction];
}

/// <summary>A person's final label for one group of one document; it overrides both annotators.</summary>
[Table("cv_adjudications")]
public class CvAdjudication
{
    [Key, Column("id")]
    public long Id { get; set; }

    [Column("document_id")]
    public Guid DocumentId { get; set; }

    [Column("group_code"), MaxLength(64)]
    public string GroupCode { get; set; } = string.Empty;

    [Column("level")]
    public int Level { get; set; }

    [Column("spans", TypeName = "jsonb")]
    public string Spans { get; set; } = "[]";

    [Column("reason"), MaxLength(32)]
    public string Reason { get; set; } = CvAdjudicationReason.Disagreement;

    [Column("note")]
    public string? Note { get; set; }

    [Column("adjudicator_id"), MaxLength(450)]
    public string AdjudicatorId { get; set; } = string.Empty;

    [Column("guideline_version"), MaxLength(32)]
    public string GuidelineVersion { get; set; } = string.Empty;

    [Column("framework_version"), MaxLength(64)]
    public string FrameworkVersion { get; set; } = string.Empty;

    [Column("preprocessing_version"), MaxLength(32)]
    public string PreprocessingVersion { get; set; } = string.Empty;

    [Column("updated_at")]
    public DateTimeOffset UpdatedAt { get; set; } = DateTimeOffset.UtcNow;
}

/// <summary>A document whose seven groups must all be confirmed by a person, e.g. because it is in the test split.</summary>
[Table("cv_review_requests")]
public class CvReviewRequest
{
    [Key, Column("document_id")]
    public Guid DocumentId { get; set; }

    [Column("reason"), MaxLength(32)]
    public string Reason { get; set; } = "test_split";

    [Column("requested_by"), MaxLength(450)]
    public string? RequestedBy { get; set; }

    [Column("requested_at")]
    public DateTimeOffset RequestedAt { get; set; } = DateTimeOffset.UtcNow;
}

/// <summary>
/// PII recall measured on hand-labelled real CVs for one preprocessing version (deferred from Phase 3).
/// Source-A CVs are sent to an LLM annotator only after a passing measurement for their version.
/// Only aggregate figures are stored; the evaluation's leak list names people and stays offline.
/// </summary>
[Table("cv_pii_verifications")]
public class CvPiiVerification
{
    [Key, Column("id")]
    public int Id { get; set; }

    [Column("preprocessing_version"), MaxLength(32)]
    public string PreprocessingVersion { get; set; } = string.Empty;

    [Column("documents")]
    public int Documents { get; set; }

    /// <summary>{ "EMAIL": { "total": 31, "removed": 31, "recall": 1.0 }, ... }</summary>
    [Column("by_type", TypeName = "jsonb")]
    public string ByType { get; set; } = "{}";

    [Column("passed")]
    public bool Passed { get; set; }

    [Column("notes")]
    public string? Notes { get; set; }

    [Column("recorded_by"), MaxLength(450)]
    public string RecordedBy { get; set; } = string.Empty;

    [Column("recorded_at")]
    public DateTimeOffset RecordedAt { get; set; } = DateTimeOffset.UtcNow;
}
