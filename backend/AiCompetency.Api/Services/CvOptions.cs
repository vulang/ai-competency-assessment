namespace AiCompetency.Api.Services;

public sealed class CvOptions
{
    public const string Section = "Cv";

    public string AnalyzerUrl { get; set; } = "http://localhost:8002";
    public int AnalyzerTimeoutSeconds { get; set; } = 180;
    public long MaxUploadBytes { get; set; } = 10 * 1024 * 1024;
    public int MaxDocumentsPerSubject { get; set; } = 10;
    public int MaxAttempts { get; set; } = 3;
    public int PollSeconds { get; set; } = 15;
    public int RetryDelaySeconds { get; set; } = 30;
    /// <summary>A document left in Processing longer than this (e.g. after a crash) is retried.</summary>
    public int StaleProcessingMinutes { get; set; } = 10;
    public int RetentionSweepMinutes { get; set; } = 60;
    /// <summary>Uploads that never got both vault and analysis records are removed after this delay.</summary>
    public int OrphanGraceMinutes { get; set; } = 60;
    public bool WorkersEnabled { get; set; } = true;
    public CvStorageOptions Storage { get; set; } = new();
    public CvAnnotationOptions Annotation { get; set; } = new();
    public CvAnalysisOptions Analysis { get; set; } = new();
}

public sealed class CvAnnotationOptions
{
    /// <summary>LLM calls run in parallel up to this many; each takes tens of seconds.</summary>
    public int Concurrency { get; set; } = 2;
    public int MaxAttempts { get; set; } = 3;
    public int RetryDelaySeconds { get; set; } = 60;
    public int StaleProcessingMinutes { get; set; } = 15;
    /// <summary>
    /// Source-A CVs go to an LLM only after PII recall on real CVs passed for their preprocessing
    /// version (the Phase 3 criterion deferred to Phase 4).
    /// </summary>
    public bool RequirePiiVerification { get; set; } = true;
    public int MinVerifiedDocuments { get; set; } = 30;
    public double MinRecall { get; set; } = 0.98;
    /// <summary>Retention of the original file of an imported (source B, C, D) document.</summary>
    public int ImportRetentionMonths { get; set; } = 24;
}

/// <summary>Competency inference (thesis §2.15): the RabbitMQ queue and its retry policy.</summary>
public sealed class CvAnalysisOptions
{
    public string QueueUrl { get; set; } = "amqp://guest:guest@localhost:5672";
    public string QueueName { get; set; } = "cv-analysis";
    public int Concurrency { get; set; } = 2;
    public int MaxAttempts { get; set; } = 3;
    public int RetryDelaySeconds { get; set; } = 60;
    /// <summary>How often queued rows without a message are published, and how long to wait for a lost broker.</summary>
    public int SweepSeconds { get; set; } = 15;
    /// <summary>A queued row whose message was published longer ago than this is published again.</summary>
    public int RepublishMinutes { get; set; } = 30;
    /// <summary>A prediction left in Processing longer than this (e.g. after a crash) is retried.</summary>
    public int StaleProcessingMinutes { get; set; } = 10;
}

public sealed class CvStorageOptions
{
    public string Endpoint { get; set; } = "localhost:9000";
    public string AccessKey { get; set; } = "minio";
    public string SecretKey { get; set; } = "minio123";
    public bool UseSsl { get; set; }
    /// <summary>Private bucket for original uploads; it holds PII (thesis §2.4.3).</summary>
    public string Bucket { get; set; } = "cv-raw";
    /// <summary>Bucket for model bundles; it holds no CV data.</summary>
    public string ModelsBucket { get; set; } = "cv-models";
}

/// <summary>Why CV data is read or written; recorded in the audit log.</summary>
public static class CvPurpose
{
    public const string SelfAccess = "self_access";
    public const string DataCollection = "data_collection";
    public const string Preprocessing = "preprocessing";
    public const string Inference = "inference";
    public const string QualityReview = "quality_review";
    public const string Annotation = "annotation";
    public const string ResearchAnalysis = "research_analysis";
    public const string DataManagement = "data_management";
    public const string Retention = "retention";
    public const string Withdrawal = "withdrawal";
    public const string Consent = "consent";

    /// <summary>Purposes staff may give when reading de-identified CVs.</summary>
    public static readonly string[] StaffReads = [QualityReview, Annotation, ResearchAnalysis, DataManagement];
}

public sealed record CvActor(string? Id, string Role)
{
    public static CvActor Subject { get; } = new(null, "subject");
    public static CvActor System { get; } = new(null, "system");
    public static CvActor Admin(string id) => new(id, "admin");
    public static CvActor Annotator(string id) => new(id, "annotator");
}
