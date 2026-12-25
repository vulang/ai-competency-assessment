using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using AiCompetency.Api.Models;
using AiCompetency.Api.Services;
using Npgsql;
using Xunit;

namespace AiCompetency.Api.Tests;

public class UsabilityScaleTests
{
    [Theory]
    [InlineData(new[] { 5, 1, 5, 1, 5, 1, 5, 1, 5, 1 }, 100)]
    [InlineData(new[] { 1, 5, 1, 5, 1, 5, 1, 5, 1, 5 }, 0)]
    [InlineData(new[] { 3, 3, 3, 3, 3, 3, 3, 3, 3, 3 }, 50)]
    [InlineData(new[] { 4, 2, 4, 1, 5, 2, 4, 2, 3, 3 }, 75)]
    public void OddStatementsCountUpAndEvenOnesDown(int[] answers, double score) => Assert.Equal(score, UsabilityScale.Score(answers));

    [Fact]
    public void OnlyTenAnswersFromOneToFiveAreValid()
    {
        Assert.True(UsabilityScale.IsValid([1, 2, 3, 4, 5, 1, 2, 3, 4, 5]));
        Assert.False(UsabilityScale.IsValid(null));
        Assert.False(UsabilityScale.IsValid([1, 2, 3, 4, 5, 1, 2, 3, 4]));
        Assert.False(UsabilityScale.IsValid([0, 2, 3, 4, 5, 1, 2, 3, 4, 5]));
        Assert.False(UsabilityScale.IsValid([6, 2, 3, 4, 5, 1, 2, 3, 4, 5]));
    }

    [Fact]
    public void SummaryAndCsvDescribeTheResponsesWithoutTheirAuthors()
    {
        static UsabilityResponse Response(string user, int odd, int even) => new()
        {
            UserId = user, InstrumentVersion = "sus-v1", Language = "vi", UsedTest = true, Comment = "secret comment",
            Answers = Enumerable.Range(0, 10).Select(i => i % 2 == 0 ? odd : even).ToArray()
        };
        UsabilityResponse[] responses = [Response("u1", 5, 1), Response("u2", 3, 3), Response("u3", 4, 2)];
        var summary = UsabilityScale.Summarise(responses);
        Assert.Equal((3, 75d, 25d, 75d, 50d, 100d), (summary.Responses, summary.Mean, summary.StandardDeviation, summary.Median, summary.Minimum, summary.Maximum));
        Assert.Equal([4d, 2d], summary.ItemMeans.Take(2));
        Assert.Null(UsabilityScale.Summarise(responses[..1]).StandardDeviation);
        Assert.Null(UsabilityScale.Summarise([]).Mean);

        var csv = UsabilityScale.Csv(responses);
        Assert.Equal("sus-v1,vi,0,1,100,5,1,5,1,5,1,5,1,5,1", csv.Split('\n')[1]);
        Assert.DoesNotContain("u1", csv);
        Assert.DoesNotContain("secret", csv);
    }
}

/// <summary>Phase 10: the survey is open to people who used the system, counts each once and hides who answered.</summary>
[Trait("Category", "Integration")]
public class UsabilityTests(CvPredictionFixture fixture) : IClassFixture<CvPredictionFixture>
{
    private static readonly int[] Answers = [4, 2, 4, 1, 5, 2, 4, 2, 3, 3];

    [Fact]
    public async Task ParticipantsAnswerOnceAndStaffSeeNoNames()
    {
        using var admin = await fixture.LoginAsync("admin@example.com");
        await fixture.ActivateAsync(admin, "cv-bundle-usability");
        using var user = await fixture.RegisterAsync("survey@example.com");

        Assert.False((await user.GetFromJsonAsync<JsonElement>("/api/usability")).GetProperty("eligible").GetBoolean());
        Assert.Equal("nothing_used", await CvIntakeTests.Error(await Save(user, Answers, null)));

        await CvIntakeTests.Consent(user);
        var cv = await CvIntakeTests.IdOf(await CvIntakeTests.Upload(user, CvIntakeTests.Pdf("survey")));
        Assert.Equal("Done", await CvPredictionTests.WaitForAnalysis(user, cv));
        Assert.Equal("invalid_response", await CvIntakeTests.Error(await Save(user, Answers[..9], null)));
        Assert.Equal(HttpStatusCode.NoContent, (await Save(user, [3, 3, 3, 3, 3, 3, 3, 3, 3, 3], null)).StatusCode);
        Assert.Equal(HttpStatusCode.NoContent, (await Save(user, Answers, "  Dễ dùng ")).StatusCode);
        var mine = await user.GetFromJsonAsync<JsonElement>("/api/usability");
        Assert.True(mine.GetProperty("eligible").GetBoolean());
        Assert.Equal("Dễ dùng", mine.GetProperty("response").GetProperty("comment").GetString());

        Assert.Equal(HttpStatusCode.Forbidden, (await user.GetAsync("/api/admin/usability/summary")).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, (await user.GetAsync("/api/admin/usability/export")).StatusCode);
        var text = await admin.GetStringAsync("/api/admin/usability/summary");
        var summary = JsonDocument.Parse(text).RootElement;
        Assert.Equal((1, 75d), (summary.GetProperty("scores").GetProperty("responses").GetInt32(), summary.GetProperty("scores").GetProperty("mean").GetDouble()));
        Assert.Equal((1, 0), (summary.GetProperty("usedCv").GetInt32(), summary.GetProperty("usedTest").GetInt32()));
        Assert.DoesNotContain("userId", text);
        Assert.Equal(2, (await admin.GetStringAsync("/api/admin/usability/export")).Trim().Split('\n').Length);

        await using var db = await fixture.OpenDatabaseAsync();
        await using var invalid = new NpgsqlCommand("UPDATE usability_responses SET answers = '{1,2,3,4,5,6,7,8,9,10}'", db);
        Assert.Equal("23514", (await Assert.ThrowsAsync<PostgresException>(() => invalid.ExecuteNonQueryAsync())).SqlState);

        var operations = await admin.GetFromJsonAsync<JsonElement>("/api/admin/cv/predictions/summary");
        Assert.True(operations.GetProperty("preprocessing").GetProperty("processed").GetInt32() >= 1);
        Assert.Equal(0, operations.GetProperty("preprocessing").GetProperty("failed").GetInt32());

        Assert.Equal(HttpStatusCode.NoContent, (await user.DeleteAsync("/api/usability")).StatusCode);
        Assert.Equal(0, await CvIntakeTests.ScalarAsync(db, "SELECT count(*) FROM usability_responses"));
    }

    private static Task<HttpResponseMessage> Save(HttpClient client, int[] answers, string? comment) =>
        client.PutAsJsonAsync("/api/usability", new { answers, comment, language = "vi" });
}
