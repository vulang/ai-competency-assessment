using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using AiCompetency.Api.Services;
using Xunit;

namespace AiCompetency.Api.Tests;

public class IntegrationRuleTests
{
    [Theory]
    [InlineData(1, 1, IntegrationState.Consistent, IntegrationRecommendation.Learn)]
    [InlineData(1, 2, IntegrationState.Consistent, null)]
    [InlineData(3, 2, IntegrationState.Consistent, null)]
    [InlineData(3, 1, IntegrationState.CvHigher, IntegrationRecommendation.PracticalAssessment)]
    [InlineData(1, 3, IntegrationState.TestHigher, IntegrationRecommendation.UpdateCv)]
    [InlineData(0, 1, IntegrationState.CvNoEvidence, IntegrationRecommendation.Learn)]
    [InlineData(0, 2, IntegrationState.CvNoEvidence, IntegrationRecommendation.UpdateCv)]
    [InlineData(2, null, null, null)]
    public void LevelsDecideStateAndRecommendation(int cv, int? test, string? state, string? recommendation)
    {
        var status = cv == 0 ? CvGroupStatus.NoEvidence : CvGroupStatus.Scored;
        var result = IntegrationRule.V1.Compare("DATA", status, cv, test, 60);
        Assert.Equal((state, recommendation), (result.State, result.Recommendation));
    }

    [Fact]
    public void AnUncertainCvLevelIsNeitherComparedNorStored()
    {
        var result = IntegrationRule.V1.Compare("DATA", CvGroupStatus.NeedsReview, 3, 1, 20);
        Assert.Equal((null, null, null), (result.CvLevel, result.State, result.Recommendation));
    }

    [Fact]
    public void StatisticsKeepMissingEvidenceApartFromAgreement()
    {
        static IntegrationGroup Pair(int cv, int? test, decimal? percent) => IntegrationRule.V1.Compare("DATA",
            cv == 0 ? CvGroupStatus.NoEvidence : CvGroupStatus.Scored, cv, test, percent);
        IntegrationGroup[] pairs = [Pair(0, 1, 20), Pair(1, 1, 40), Pair(1, 2, 60), Pair(3, 1, 0), Pair(2, 3, 100), Pair(2, null, 50)];
        var data = IntegrationStatistics.ByGroup(pairs).Single(g => g.Group == "DATA");
        Assert.Equal((5, 1, 4), (data.Compared, data.NotCompared, data.BothLevels));
        Assert.Equal((0.25, 0.75), (data.ExactAgreement, data.AgreementWithinOne));
        Assert.Equal([3, 1, 0, 1], IntegrationState.All.Select(s => data.States[s]));
        Assert.Equal([[1, 0, 0], [1, 1, 0], [0, 0, 1], [1, 0, 0]], data.Matrix);
        // Reference values from scipy.stats on cv = [0,1,1,3,2] and percent = [20,40,60,0,100].
        Assert.Equal(-0.05129891760425771, data.Spearman!.Value, 9);
        Assert.Equal(-0.04559607525875525, data.Pearson!.Value, 9);

        var total = IntegrationStatistics.Compute(null, pairs);
        Assert.Equal((5, null, null), (total.Compared, total.Spearman, total.Pearson));
        var empty = IntegrationStatistics.Compute("TOOLS", []);
        Assert.Equal((null, null), (empty.Spearman, empty.ExactAgreement));
        Assert.Null(IntegrationStatistics.Correlation([1, 1, 1], [1, 2, 3]));

        var csv = IntegrationStatistics.Csv([data, empty, total]).Trim().Split('\n');
        Assert.StartsWith("DATA,5,1,-0.0513,-0.0456,4,25,75,60,20,0,20", csv[1]);
        Assert.Equal("TOOLS,0,0,,,0,,,,,,", csv[2]);
        Assert.StartsWith("ALL,5,1,,,4,", csv[3]);
    }
}

/// <summary>Phase 9: from a finished CV analysis and a submitted standard form to the report, cohort figures and deletion.</summary>
[Trait("Category", "Integration")]
public class IntegrationReportTests(CvPredictionFixture fixture) : IClassFixture<CvPredictionFixture>
{
    private static readonly string[] Codes = ["FOUNDATION", "DATA", "CRITICAL_THINKING", "APPLICATION", "ETHICS", "TOOLS", "FUTURE_OF_WORK"];

    [Fact]
    public async Task BothProfilesGiveAReportThatStaysInTheVault()
    {
        using var admin = await fixture.LoginAsync("admin@example.com");
        await fixture.ActivateAsync(admin, "cv-bundle-integration");
        await PublishStandardForm(admin);
        using var strong = await fixture.RegisterAsync("strong@example.com");
        using var weak = await fixture.RegisterAsync("weak@example.com");

        var none = await strong.GetFromJsonAsync<JsonElement>("/api/integration/report");
        Assert.Equal((false, false), Flags(none));
        await TakeTest(strong, "A");
        Assert.Equal((false, true), Flags(await strong.GetFromJsonAsync<JsonElement>("/api/integration/report")));
        var cv = await AnalysedCv(strong, "strong");
        await AnalysedCv(weak, "weak");
        Assert.Equal((true, false), Flags(await weak.GetFromJsonAsync<JsonElement>("/api/integration/report")));
        await TakeTest(weak, "B");

        // The analysis finds FOUNDATION 2, abstains on DATA and finds nothing for the other groups.
        var report = await Report(strong);
        Assert.Equal("int-v1", report.GetProperty("rulesVersion").GetString());
        Assert.False(report.TryGetProperty("score", out _));
        var groups = report.GetProperty("groups").EnumerateArray().ToDictionary(g => g.GetProperty("code").GetString()!);
        Assert.Equal(("CONSISTENT", null), Outcome(groups["FOUNDATION"]));
        Assert.Equal((null, null), Outcome(groups["DATA"]));
        Assert.Equal((JsonValueKind.Null, 3), (groups["DATA"].GetProperty("cvLevel").ValueKind, groups["DATA"].GetProperty("testLevel").GetInt32()));
        Assert.Equal(("CV_NO_EVIDENCE", "UPDATE_CV"), Outcome(groups["TOOLS"]));
        Assert.Equal("TOOLS.1.1", Assert.Single(groups["TOOLS"].GetProperty("indicators").EnumerateArray()).GetProperty("code").GetString());
        Assert.Empty(groups["FOUNDATION"].GetProperty("indicators").EnumerateArray());
        var weakGroups = (await Report(weak)).GetProperty("groups").EnumerateArray().ToDictionary(g => g.GetProperty("code").GetString()!);
        Assert.Equal(("CV_NO_EVIDENCE", "LEARN"), Outcome(weakGroups["TOOLS"]));

        await using var db = await fixture.OpenDatabaseAsync();
        await Task.WhenAll(Enumerable.Range(0, 4).Select(_ => Report(strong)));
        Assert.Equal(2, await CvIntakeTests.ScalarAsync(db, "SELECT count(*) FROM vault.integration_reports"));

        Assert.Equal(HttpStatusCode.Forbidden, (await strong.GetAsync("/api/admin/integration/summary")).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, (await strong.GetAsync("/api/admin/integration/cases?purpose=research_analysis")).StatusCode);
        var summary = await admin.GetFromJsonAsync<JsonElement>("/api/admin/integration/summary");
        Assert.Equal(2, summary.GetProperty("participants").GetInt32());
        var total = summary.GetProperty("total");
        Assert.Equal((12, 2, 2), (total.GetProperty("compared").GetInt32(), total.GetProperty("notCompared").GetInt32(), total.GetProperty("bothLevels").GetInt32()));
        Assert.Equal(10, total.GetProperty("states").GetProperty("CV_NO_EVIDENCE").GetInt32());
        var table = (await admin.GetStringAsync("/api/admin/integration/export")).Trim().Split('\n');
        Assert.Equal(9, table.Length);
        Assert.Equal("purpose_required", await CvIntakeTests.Error(await admin.GetAsync("/api/admin/integration/cases")));
        var cases = await admin.GetStringAsync("/api/admin/integration/cases?purpose=research_analysis");
        Assert.Equal(2, JsonDocument.Parse(cases).RootElement.GetArrayLength());
        // Staff see the sessions with their accounts elsewhere, so a session here would undo the pseudonym.
        var session = report.GetProperty("testSessionId").GetString()!;
        Assert.DoesNotContain(session, cases);
        Assert.Equal(0, await CvIntakeTests.ScalarAsync(db, $"SELECT count(*) FROM vault.cv_audit_log a WHERE a::text LIKE '%{session}%'"));
        Assert.Equal(2, await CvIntakeTests.ScalarAsync(db, "SELECT count(*) FROM vault.cv_audit_log WHERE action = 'integrate'"));

        // A new test gives a new report; the earlier one is kept but not counted.
        await TakeTest(weak, "A");
        Assert.Equal(("CV_NO_EVIDENCE", "UPDATE_CV"), Outcome((await Report(weak)).GetProperty("groups").EnumerateArray()
            .Single(g => g.GetProperty("code").GetString() == "TOOLS")));
        Assert.Equal(3, await CvIntakeTests.ScalarAsync(db, "SELECT count(*) FROM vault.integration_reports"));
        summary = await admin.GetFromJsonAsync<JsonElement>("/api/admin/integration/summary");
        Assert.Equal(2, summary.GetProperty("participants").GetInt32());

        Assert.Equal(HttpStatusCode.NoContent, (await strong.DeleteAsync($"/api/cv/{cv}")).StatusCode);
        Assert.Equal(0, await CvIntakeTests.ScalarAsync(db, $"SELECT count(*) FROM vault.integration_reports WHERE cv_id = '{cv}'"));
        Assert.Equal((false, true), Flags(await strong.GetFromJsonAsync<JsonElement>("/api/integration/report")));
        (await weak.PostAsync("/api/cv/consent/withdraw", null)).EnsureSuccessStatusCode();
        Assert.Equal(0, await CvIntakeTests.ScalarAsync(db, "SELECT count(*) FROM vault.integration_reports"));
        summary = await admin.GetFromJsonAsync<JsonElement>("/api/admin/integration/summary");
        Assert.Equal(0, summary.GetProperty("participants").GetInt32());
    }

    private static (bool Cv, bool Test) Flags(JsonElement body)
    {
        Assert.Equal(JsonValueKind.Null, body.GetProperty("report").ValueKind);
        return (body.GetProperty("hasCvProfile").GetBoolean(), body.GetProperty("hasTestProfile").GetBoolean());
    }

    private static async Task<JsonElement> Report(HttpClient client) =>
        (await client.GetFromJsonAsync<JsonElement>("/api/integration/report")).GetProperty("report");

    private static (string? State, string? Recommendation) Outcome(JsonElement group) =>
        (group.GetProperty("state").GetString(), group.GetProperty("recommendation").GetString());

    private static async Task<string> AnalysedCv(HttpClient client, string marker)
    {
        await CvIntakeTests.Consent(client);
        var id = await CvIntakeTests.IdOf(await CvIntakeTests.Upload(client, CvIntakeTests.Pdf(marker)));
        Assert.Equal("Done", await CvPredictionTests.WaitForAnalysis(client, id));
        return id;
    }

    private static async Task PublishStandardForm(HttpClient admin)
    {
        foreach (var group in Codes)
            foreach (var level in new[] { "Basic", "Basic", "Intermediate", "Intermediate", "Advanced" })
                await PostgresApiTests.CreateReviewedQuestion(admin, group, level);
        var form = await admin.PostAsJsonAsync("/api/tests", new
        {
            name = "Standard form", isStandard = true, seed = 5, passPercent = 70, groupQuotas = Codes.ToDictionary(g => g, _ => 5)
        });
        var id = (await form.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("id").GetString();
        (await admin.PostAsync($"/api/tests/{id}/publish", null)).EnsureSuccessStatusCode();
    }

    private static async Task TakeTest(HttpClient client, string answer)
    {
        var session = await PostgresApiTests.Start(client);
        var questions = (await client.GetFromJsonAsync<JsonElement>($"/api/candidate/tests/sessions/{session}")).GetProperty("questions");
        var responses = questions.EnumerateArray().Select(q => new { questionId = q.GetProperty("id").GetInt32(), answer }).ToList();
        (await client.PostAsJsonAsync($"/api/candidate/tests/sessions/{session}/submit", new { responses })).EnsureSuccessStatusCode();
    }
}
