using System.Globalization;
using System.Text;
using AiCompetency.Api.Data;

namespace AiCompetency.Api.Services;

/// <summary>How the CV and test levels of one group compare (thesis §2.12).</summary>
public static class IntegrationState
{
    public const string Consistent = "CONSISTENT";
    public const string CvHigher = "CV_HIGHER";
    public const string TestHigher = "TEST_HIGHER";
    public const string CvNoEvidence = "CV_NO_EVIDENCE";

    public static readonly string[] All = [Consistent, CvHigher, TestHigher, CvNoEvidence];
}

public static class IntegrationRecommendation
{
    public const string UpdateCv = "UPDATE_CV";
    public const string PracticalAssessment = "PRACTICAL_ASSESSMENT";
    public const string Learn = "LEARN";
}

/// <summary>
/// One group of an integrated report. CvLevel is null when the CV analysis abstained and TestLevel when the
/// test gave no level; without both there is no state. The two results are never merged into one score.
/// </summary>
public sealed record IntegrationGroup(string Group, string CvStatus, int? CvLevel, int? TestLevel, decimal? TestPercent,
    string? State, string? Recommendation);

/// <summary>
/// A version of the comparison rule. Both profiles use levels 1–3 (Basic to Advanced) of the shared
/// framework; level 0 exists only for CVs and means insufficient evidence, not a level below Basic.
/// </summary>
public sealed record IntegrationRule(string Version, int MaxConsistentDifference, int LowLevel)
{
    /// <summary>Approved by the project owner on 2026-12-24. Stored reports name it, so changes need a new version.</summary>
    public static readonly IntegrationRule V1 = new("int-v1", MaxConsistentDifference: 1, LowLevel: 1);

    public IntegrationGroup Compare(string group, string cvStatus, int? cvLevel, int? testLevel, decimal? testPercent)
    {
        if (cvStatus == CvGroupStatus.NeedsReview) cvLevel = null;
        var state = State(cvLevel, testLevel);
        return new IntegrationGroup(group, cvStatus, cvLevel, testLevel, testPercent, state, Recommend(state, cvLevel, testLevel));
    }

    private string? State(int? cvLevel, int? testLevel)
    {
        if (cvLevel is not { } cv || testLevel is not { } test) return null;
        if (cv == 0) return IntegrationState.CvNoEvidence;
        if (Math.Abs(cv - test) <= MaxConsistentDifference) return IntegrationState.Consistent;
        return cv > test ? IntegrationState.CvHigher : IntegrationState.TestHigher;
    }

    private string? Recommend(string? state, int? cvLevel, int? testLevel)
    {
        if (state == null) return null;
        if (cvLevel <= LowLevel && testLevel <= LowLevel) return IntegrationRecommendation.Learn;
        return state switch
        {
            IntegrationState.CvNoEvidence or IntegrationState.TestHigher => IntegrationRecommendation.UpdateCv,
            IntegrationState.CvHigher => IntegrationRecommendation.PracticalAssessment,
            _ => null
        };
    }
}

/// <summary>
/// Agreement of the two profiles in one group, or over all groups when Group is null (thesis §2.13, Table 3.9).
/// </summary>
/// <param name="Compared">Participants (or participant × group pairs) with a state.</param>
/// <param name="NotCompared">Pairs where the CV analysis abstained or the test gave no level.</param>
/// <param name="BothLevels">Compared pairs with a CV level of 1–3, the base of the two agreement rates.</param>
/// <param name="Matrix">Counts by CV level 0–3 (rows) and test level 1–3 (columns).</param>
public sealed record IntegrationStatistics(string? Group, int Compared, int NotCompared, int BothLevels, double? Spearman,
    double? Pearson, double? ExactAgreement, double? AgreementWithinOne, Dictionary<string, int> States, int[][] Matrix)
{
    public static List<IntegrationStatistics> ByGroup(IReadOnlyCollection<IntegrationGroup> groups) =>
        CompetencyCatalog.Groups.Select(g => Compute(g.Code, groups.Where(x => x.Group == g.Code).ToList())).ToList();

    /// <summary>
    /// Correlations relate the CV level (0–3) to the test's percent correct, which is finer than its level.
    /// They are not computed over all groups, where a participant would count seven times.
    /// </summary>
    public static IntegrationStatistics Compute(string? group, IReadOnlyCollection<IntegrationGroup> groups)
    {
        var compared = groups.Where(g => g.State != null).ToList();
        var levels = compared.Where(g => g.CvLevel > 0).ToList();
        var cv = compared.Select(g => (double)g.CvLevel!.Value).ToArray();
        var test = compared.Select(g => (double)g.TestPercent!.Value).ToArray();
        double? Rate(int maxDifference) => levels.Count == 0
            ? null : (double)levels.Count(g => Math.Abs(g.CvLevel!.Value - g.TestLevel!.Value) <= maxDifference) / levels.Count;
        return new IntegrationStatistics(group, compared.Count, groups.Count - compared.Count, levels.Count,
            group == null ? null : Correlation(Ranks(cv), Ranks(test)), group == null ? null : Correlation(cv, test), Rate(0), Rate(1),
            IntegrationState.All.ToDictionary(s => s, s => compared.Count(g => g.State == s)),
            Enumerable.Range(0, 4).Select(c => Enumerable.Range(1, 3)
                .Select(t => compared.Count(g => g.CvLevel == c && g.TestLevel == t)).ToArray()).ToArray());
    }

    /// <summary>Pearson's r, or null with fewer than three pairs or when a variable is constant.</summary>
    public static double? Correlation(double[] x, double[] y)
    {
        if (x.Length < 3) return null;
        double meanX = x.Average(), meanY = y.Average();
        var covariance = x.Zip(y, (a, b) => (a - meanX) * (b - meanY)).Sum();
        var scale = Math.Sqrt(x.Sum(a => (a - meanX) * (a - meanX)) * y.Sum(b => (b - meanY) * (b - meanY)));
        return scale < 1e-12 ? null : Math.Clamp(covariance / scale, -1, 1);
    }

    /// <summary>Ranks from 1, with ties sharing their mean rank.</summary>
    public static double[] Ranks(double[] values) =>
        values.Select(v => values.Count(o => o < v) + (values.Count(o => o == v) + 1) / 2.0).ToArray();

    /// <summary>Table 3.9, with the figures needed to interpret it.</summary>
    public static string Csv(IEnumerable<IntegrationStatistics> rows)
    {
        static string Number(double? value) => value?.ToString("0.####", CultureInfo.InvariantCulture) ?? "";
        var csv = new StringBuilder("group,n_compared,n_not_compared,spearman,pearson,n_both_levels,exact_agreement_percent,"
            + "within_one_level_percent,consistent_percent,cv_higher_percent,test_higher_percent,cv_no_evidence_percent\n");
        foreach (var row in rows)
            csv.Append(string.Join(',', new[]
            {
                row.Group ?? "ALL", row.Compared.ToString(CultureInfo.InvariantCulture), row.NotCompared.ToString(CultureInfo.InvariantCulture),
                Number(row.Spearman), Number(row.Pearson), row.BothLevels.ToString(CultureInfo.InvariantCulture),
                Number(row.ExactAgreement * 100), Number(row.AgreementWithinOne * 100)
            }.Concat(IntegrationState.All.Select(s => row.Compared == 0 ? "" : Number(100.0 * row.States[s] / row.Compared))))).Append('\n');
        return csv.ToString();
    }
}
