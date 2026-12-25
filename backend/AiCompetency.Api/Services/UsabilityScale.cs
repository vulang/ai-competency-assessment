using System.Globalization;
using System.Text;
using AiCompetency.Api.Models;

namespace AiCompetency.Api.Services;

/// <summary>Figures over all usability responses; SD needs two responses.</summary>
public sealed record UsabilitySummary(int Responses, double? Mean, double? StandardDeviation, double? Median, double? Minimum,
    double? Maximum, IReadOnlyList<double> ItemMeans);

/// <summary>The System Usability Scale of Brooke (1996): ten statements, answered from 1 to 5, scored 0–100.</summary>
public static class UsabilityScale
{
    public const string Version = "sus-v1";
    public const int Items = 10;

    public static bool IsValid(IReadOnlyCollection<int>? answers) => answers is { Count: Items } && answers.All(a => a is >= 1 and <= 5);

    /// <summary>Odd statements are positive (answer − 1), even ones negative (5 − answer); the sum is multiplied by 2.5.</summary>
    public static double Score(IReadOnlyList<int> answers) => answers.Select((a, i) => i % 2 == 0 ? a - 1 : 5 - a).Sum() * 2.5;

    public static UsabilitySummary Summarise(IReadOnlyCollection<UsabilityResponse> responses)
    {
        if (responses.Count == 0) return new UsabilitySummary(0, null, null, null, null, null, []);
        var scores = responses.Select(r => Score(r.Answers)).Order().ToList();
        var (n, mean) = (scores.Count, scores.Average());
        return new UsabilitySummary(n, mean,
            n < 2 ? null : Math.Sqrt(scores.Sum(s => (s - mean) * (s - mean)) / (n - 1)),
            (scores[(n - 1) / 2] + scores[n / 2]) / 2, scores[0], scores[^1],
            Enumerable.Range(0, Items).Select(i => responses.Average(r => r.Answers[i])).ToList());
    }

    /// <summary>One row per response, without the account and without the comment, which may identify its author.</summary>
    public static string Csv(IEnumerable<UsabilityResponse> responses)
    {
        var csv = new StringBuilder("instrument,language,used_cv,used_test,score,")
            .AppendJoin(',', Enumerable.Range(1, Items).Select(i => $"q{i}")).Append('\n');
        foreach (var r in responses)
            csv.AppendJoin(',', [r.InstrumentVersion, r.Language, r.UsedCv ? "1" : "0", r.UsedTest ? "1" : "0",
                Score(r.Answers).ToString(CultureInfo.InvariantCulture), .. r.Answers.Select(a => a.ToString(CultureInfo.InvariantCulture))]).Append('\n');
        return csv.ToString();
    }
}
