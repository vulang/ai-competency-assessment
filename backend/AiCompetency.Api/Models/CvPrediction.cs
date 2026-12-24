using System.ComponentModel.DataAnnotations;
using System.ComponentModel.DataAnnotations.Schema;

namespace AiCompetency.Api.Models;

public static class CvPredictionStatus
{
    public const string Queued = "Queued";
    public const string Processing = "Processing";
    public const string Done = "Done";
    public const string Failed = "Failed";

    public static bool InFlight(string status) => status is Queued or Processing;
}

public static class CvPredictionTrigger
{
    public const string Upload = "upload";
    public const string Candidate = "candidate";
    public const string Admin = "admin";
}

/// <summary>
/// A model bundle found in the model bucket. The recorded hash of its bundle.json, which lists the hash
/// of every artifact, is sent with each analysis, so a bundle changed after registration is refused.
/// </summary>
[Table("cv_model_bundles")]
public class CvModelBundle
{
    [Key, Column("version"), MaxLength(64)]
    public string Version { get; set; } = string.Empty;

    [Column("manifest_sha256"), MaxLength(64)]
    public string ManifestSha256 { get; set; } = string.Empty;

    /// <summary>bundle.json as registered: tiers, calibration, abstention thresholds and artifact hashes.</summary>
    [Column("manifest", TypeName = "jsonb")]
    public string Manifest { get; set; } = "{}";

    [Column("framework_version"), MaxLength(64)]
    public string FrameworkVersion { get; set; } = string.Empty;

    [Column("preprocessing_version"), MaxLength(32)]
    public string PreprocessingVersion { get; set; } = string.Empty;

    [Column("dictionary_version"), MaxLength(64)]
    public string DictionaryVersion { get; set; } = string.Empty;

    [Column("is_active")]
    public bool IsActive { get; set; }

    [Column("registered_at")]
    public DateTimeOffset RegisteredAt { get; set; } = DateTimeOffset.UtcNow;

    [Column("activated_at")]
    public DateTimeOffset? ActivatedAt { get; set; }
}

/// <summary>
/// One inference on one CV, with what is needed to audit it (thesis §2.15). It is also the queue record:
/// RabbitMQ messages carry only its ID, so no CV text reaches the broker.
/// </summary>
[Table("cv_predictions")]
public class CvPrediction
{
    [Key, Column("id")]
    public Guid Id { get; set; }

    [Column("cv_id")]
    public Guid CvId { get; set; }

    [Column("status"), MaxLength(16)]
    public string Status { get; set; } = CvPredictionStatus.Queued;

    /// <summary>What asked for it; a participant's account is never recorded here.</summary>
    [Column("trigger"), MaxLength(16)]
    public string Trigger { get; set; } = CvPredictionTrigger.Upload;

    /// <summary>Hash of the text analysed: spans apply only to a document that still has this text.</summary>
    [Column("text_sha256"), MaxLength(64)]
    public string TextSha256 { get; set; } = string.Empty;

    /// <summary>Version of the model bundle.</summary>
    [Column("model_version"), MaxLength(64)]
    public string ModelVersion { get; set; } = string.Empty;

    [Column("dictionary_version"), MaxLength(64)]
    public string? DictionaryVersion { get; set; }

    [Column("preprocessing_version"), MaxLength(32)]
    public string PreprocessingVersion { get; set; } = string.Empty;

    [Column("framework_version"), MaxLength(64)]
    public string FrameworkVersion { get; set; } = string.Empty;

    [Column("tier_used"), MaxLength(16)]
    public string? TierUsed { get; set; }

    [Column("fallback")]
    public bool Fallback { get; set; }

    /// <summary>Why the primary tier did not answer.</summary>
    [Column("fallback_reason"), MaxLength(64)]
    public string? FallbackReason { get; set; }

    /// <summary>Every tier tried: [{ tier, error, latency_ms }].</summary>
    [Column("tier_attempts", TypeName = "jsonb")]
    public string? TierAttempts { get; set; }

    /// <summary>
    /// The analyzer's groups in snake_case: level, status, confidence, evidence spans and missing
    /// indicators. Span offsets count code points of the document text; no text is quoted.
    /// </summary>
    [Column("per_group", TypeName = "jsonb")]
    public string? PerGroup { get; set; }

    /// <summary>Whether any group abstained.</summary>
    [Column("needs_review")]
    public bool NeedsReview { get; set; }

    [Column("latency_ms")]
    public int? LatencyMs { get; set; }

    [Column("llm_model"), MaxLength(128)]
    public string? LlmModel { get; set; }

    /// <summary>USD as reported by the LLM endpoint; null when unknown or when no LLM was called.</summary>
    [Column("llm_cost", TypeName = "numeric(12,6)")]
    public decimal? LlmCost { get; set; }

    [Column("attempts")]
    public int Attempts { get; set; }

    [Column("error_code"), MaxLength(64)]
    public string? ErrorCode { get; set; }

    [Column("requested_at")]
    public DateTimeOffset RequestedAt { get; set; } = DateTimeOffset.UtcNow;

    /// <summary>When a message was last put on the queue; null while one is still due.</summary>
    [Column("published_at")]
    public DateTimeOffset? PublishedAt { get; set; }

    [Column("started_at")]
    public DateTimeOffset? StartedAt { get; set; }

    [Column("completed_at")]
    public DateTimeOffset? CompletedAt { get; set; }
}

/// <summary>A reviewer's corrected level for one group, kept apart from the gold labels of the dataset.</summary>
[Table("cv_prediction_feedback")]
public class CvPredictionFeedback
{
    [Key, Column("id")]
    public long Id { get; set; }

    [Column("prediction_id")]
    public Guid PredictionId { get; set; }

    [Column("group_code"), MaxLength(64)]
    public string GroupCode { get; set; } = string.Empty;

    [Column("level")]
    public int Level { get; set; }

    [Column("note"), MaxLength(1000)]
    public string? Note { get; set; }

    [Column("reviewer_id"), MaxLength(450)]
    public string ReviewerId { get; set; } = string.Empty;

    [Column("updated_at")]
    public DateTimeOffset UpdatedAt { get; set; } = DateTimeOffset.UtcNow;
}
