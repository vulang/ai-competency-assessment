using System.ComponentModel.DataAnnotations;
using System.ComponentModel.DataAnnotations.Schema;

namespace AiCompetency.Api.Models;

/// <summary>One participant's answers to the System Usability Scale, with an optional comment (thesis §2.13, §3.11).</summary>
[Table("usability_responses")]
public class UsabilityResponse
{
    /// <summary>The key, so that each participant counts once; answering again replaces the earlier answers.</summary>
    [Key, Column("user_id"), MaxLength(450)]
    public string UserId { get; set; } = string.Empty;

    [Column("instrument_version"), MaxLength(32)]
    public string InstrumentVersion { get; set; } = string.Empty;

    /// <summary>Language the statements were shown in: vi or en.</summary>
    [Column("language"), MaxLength(2)]
    public string Language { get; set; } = string.Empty;

    /// <summary>Ten answers in item order, from 1 (strongly disagree) to 5 (strongly agree).</summary>
    [Column("answers")]
    public int[] Answers { get; set; } = [];

    [Column("comment"), MaxLength(2000)]
    public string? Comment { get; set; }

    /// <summary>Whether the participant had an analysed CV when answering.</summary>
    [Column("used_cv")]
    public bool UsedCv { get; set; }

    /// <summary>Whether the participant had completed a test when answering.</summary>
    [Column("used_test")]
    public bool UsedTest { get; set; }

    [Column("submitted_at")]
    public DateTimeOffset SubmittedAt { get; set; } = DateTimeOffset.UtcNow;
}
