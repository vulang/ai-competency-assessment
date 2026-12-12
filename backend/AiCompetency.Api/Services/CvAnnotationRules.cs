using System.Text.Json;
using AiCompetency.Api.Models;

namespace AiCompetency.Api.Services;

public sealed record CvSpan(int Start, int End, string Section, string? Indicator);

public sealed record CvGroupLabel(string Group, int? Level, List<CvSpan> Spans, string Rationale, List<string> Issues);

/// <summary>Final label of one group, or why a person must decide it.</summary>
public sealed record CvGroupResolution(string Group, int? Level, List<CvSpan> Spans, string Resolution, string? NeedsAdjudication)
{
    public bool Pending => Resolution == CvAnnotationRules.Pending;
}

/// <summary>
/// How two annotators' labels become the gold label (thesis §2.3, §2.4.2). A person decides a group
/// when the levels differ by two or more, when one annotator finds evidence and the other does not, or
/// when a label is unusable (missing, out of range, or 1–3 without a located span). Equal levels are
/// kept. Adjacent non-zero levels take the lower one: the thesis leaves this case to the rule, and the
/// lower level never claims more than both annotators found. Spans of both annotators are kept, except
/// those citing an indicator above the resolved level (guide v3: no span may cite an indicator above its
/// label's level), so the higher annotator's evidence for its own level does not stay on a lower label;
/// a level 1–3 left with no span goes to a person. An adjudication overrides both annotators.
/// </summary>
public static class CvAnnotationRules
{
    public const string GuidelineVersion = "cv-guide-v3";
    public static readonly string[] Annotators = ["A", "B"];

    public const string Agreed = "agreed";
    public const string LowerOfAdjacent = "lower_of_adjacent";
    public const string Adjudicated = "adjudicated";
    public const string Pending = "pending";

    public const string MissingAnnotation = "missing_annotation";
    public const string InvalidLabel = "invalid_label";
    public const string MissingSpan = "missing_span";
    public const string EvidenceDisagreement = "evidence_disagreement";
    public const string LevelGap = "level_gap";

    public static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = true,
    };

    public static string AnnotatorId(string annotator) => $"llm:{annotator}";

    public static List<CvGroupLabel> ParseLabels(string json) => JsonSerializer.Deserialize<List<CvGroupLabel>>(json, Json) ?? [];

    public static List<CvSpan> ParseSpans(string json) => JsonSerializer.Deserialize<List<CvSpan>>(json, Json) ?? [];

    /// <summary>Level of an indicator code such as DATA.2.1 (group, level, number), or null for any other code.</summary>
    public static int? IndicatorLevel(string? indicator) =>
        indicator?.Split('.') is [_, var level, _] && int.TryParse(level, out var value) ? value : null;

    public static CvGroupResolution Resolve(string group, CvGroupLabel? a, CvGroupLabel? b, CvAdjudication? adjudication)
    {
        if (adjudication != null)
            return new(group, adjudication.Level, ParseSpans(adjudication.Spans), Adjudicated, null);
        if (a == null || b == null) return new(group, null, [], Pending, MissingAnnotation);
        if (a.Level is not { } la || b.Level is not { } lb) return new(group, null, [], Pending, InvalidLabel);
        if (a.Issues.Contains(MissingSpan) || b.Issues.Contains(MissingSpan)) return new(group, null, [], Pending, MissingSpan);
        if ((la == 0) != (lb == 0)) return new(group, null, [], Pending, EvidenceDisagreement);
        if (Math.Abs(la - lb) >= 2) return new(group, null, [], Pending, LevelGap);
        var level = Math.Min(la, lb);
        var spans = a.Spans.Concat(b.Spans).Where(s => IndicatorLevel(s.Indicator) is not { } cited || cited <= level)
            .DistinctBy(s => (s.Start, s.End, s.Indicator)).OrderBy(s => s.Start).ThenBy(s => s.End).ToList();
        if (level > 0 && spans.Count == 0) return new(group, null, [], Pending, MissingSpan);
        return new(group, level, spans, la == lb ? Agreed : LowerOfAdjacent, null);
    }

    /// <summary>Resolution of every group in framework order.</summary>
    public static List<CvGroupResolution> ResolveAll(IEnumerable<string> groups, List<CvGroupLabel>? a, List<CvGroupLabel>? b,
        IReadOnlyCollection<CvAdjudication> adjudications) => groups.Select(g => Resolve(g,
            a?.FirstOrDefault(l => l.Group == g), b?.FirstOrDefault(l => l.Group == g),
            adjudications.FirstOrDefault(x => x.GroupCode == g))).ToList();

    public const string StateUnannotated = "unannotated";
    public const string StateNeedsAdjudication = "needs_adjudication";
    public const string StateNeedsReview = "needs_review";
    public const string StateComplete = "complete";

    public static string State(IReadOnlyList<CvGroupResolution> groups, bool annotated, bool reviewRequested)
    {
        if (groups.Any(g => g.Pending)) return annotated ? StateNeedsAdjudication : StateUnannotated;
        if (reviewRequested && groups.Any(g => g.Resolution != Adjudicated)) return StateNeedsReview;
        return StateComplete;
    }

    /// <summary>
    /// Checks a person's label for one group: a level 1–3 needs at least one span (thesis §2.3), and
    /// spans must lie in the text and use an indicator of the same group. Guide v3: at least one span
    /// cites an indicator at the label's level, and none cites one above it.
    /// </summary>
    public static string? ValidateAdjudication(int level, IReadOnlyList<CvSpan> spans, int textLength, ISet<string> indicators)
    {
        if (level is < 0 or > 3) return "invalid_level";
        if (level > 0 && spans.Count == 0) return "span_required";
        if (level == 0 && spans.Count > 0) return "spans_need_level";
        foreach (var span in spans)
        {
            if (span.Start < 0 || span.End > textLength || span.End <= span.Start) return "invalid_span";
            if (span.Indicator == null || !indicators.Contains(span.Indicator)) return "invalid_indicator";
        }
        var cited = spans.Select(s => IndicatorLevel(s.Indicator)).ToList();
        if (cited.Any(c => c > level)) return "indicator_above_level";
        if (level > 0 && !cited.Contains(level)) return "indicator_at_level_required";
        return null;
    }
}
