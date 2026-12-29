using System.Net;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;
using AiCompetency.Api.Models;
using AiCompetency.Api.Services;
using Npgsql;
using Testcontainers.RabbitMq;
using Xunit;

namespace AiCompetency.Api.Tests;

public class CvPredictionRulesTests
{
    private const string Text = "📧 PhoBERT";
    private static readonly CvModelBundle Bundle = new() { Version = "cv-bundle-a", ManifestSha256 = "hash" };
    private static readonly Dictionary<string, HashSet<string>> Framework = new() { ["DATA"] = ["DATA.1.1", "DATA.2.1"] };

    private static CvAnalyzerProfile Profile(CvAnalyzerGroup group) => new("cv-bundle-a", "hash", "cv-v1", "pp-v1", "lex", "tier1", true,
        [], new CvAnalyzerLlm(false, null, null, null), [group], 5);

    private static readonly CvAnalyzerGroup Scored = new("DATA", 1, CvGroupStatus.Scored, [], 0.9, null,
        [new CvAnalyzerEvidence(2, 9, "SKILLS", "DATA.1.1", "llm")], ["DATA.2.1"]);

    [Fact]
    public void AnalyzerOutputMustComeFromTheBundleAndBeCoherent()
    {
        string? Check(CvAnalyzerProfile p) => CvPredictionRunner.Validate(p, Bundle, Framework, Text);
        const string invalid = "invalid_analyzer_output";
        Assert.Null(Check(Profile(Scored))); // offsets count code points, so the last one is 9, not 10
        Assert.Equal(invalid, Check(Profile(Scored) with { BundleSha256 = "other" }));
        Assert.Equal(invalid, Check(Profile(Scored) with { TierUsed = "tier9" }));
        Assert.Equal(invalid, Check(Profile(Scored with { Group = "TOOLS" })));
        Assert.Equal(invalid, Check(Profile(Scored with { Evidence = [new CvAnalyzerEvidence(2, 10, "SKILLS", null, "rule")] })));
        Assert.Equal(invalid, Check(Profile(Scored with { Evidence = [] })));
        Assert.Equal(invalid, Check(Profile(Scored with { Status = CvGroupStatus.NoEvidence })));
        Assert.Equal(invalid, Check(Profile(Scored with { Status = CvGroupStatus.NeedsReview })));
        Assert.Equal(invalid, Check(Profile(Scored with { MissingIndicators = ["TOOLS.1.1"] })));
        Assert.Null(Check(Profile(Scored with { Status = CvGroupStatus.NeedsReview, AbstainReasons = ["no_evidence_span"], Evidence = [] })));
    }

    [Fact]
    public void PercentilesUseTheNearestRank()
    {
        var values = Enumerable.Range(1, 20).Select(v => (double)v).Reverse().ToList();
        Assert.Equal((10d, 19d), (CvPredictionService.Percentile(values, 50), CvPredictionService.Percentile(values, 95)));
        Assert.Null(CvPredictionService.Percentile([], 50));
    }
}

/// <summary>The CV host with a real RabbitMQ broker.</summary>
public sealed class CvPredictionFixture : CvIntakeFixture
{
    private readonly RabbitMqContainer _queue = new RabbitMqBuilder().WithImage("rabbitmq:3-management")
        .WithLabel("ai-cas.phase0-validation", "true").Build();

    protected override async Task<string> StartQueueAsync()
    {
        await _queue.StartAsync();
        return _queue.GetConnectionString();
    }

    public override async Task DisposeAsync()
    {
        await base.DisposeAsync();
        await _queue.DisposeAsync();
    }

    public void PublishBundle(string version, string framework = "cv-v1") => Models.Manifests[version] = Encoding.UTF8.GetBytes(
        JsonSerializer.Serialize(new
        {
            bundle_version = version, framework_version = framework, preprocessing_version = "pp-test", dictionary_version = "cv-lexicon-test"
        }));

    /// <summary>Publishes, registers and activates a bundle.</summary>
    public async Task ActivateAsync(HttpClient admin, string version)
    {
        PublishBundle(version);
        (await admin.PostAsync("/api/admin/cv/models/sync", null)).EnsureSuccessStatusCode();
        (await admin.PostAsync($"/api/admin/cv/models/{version}/activate", null)).EnsureSuccessStatusCode();
    }
}

/// <summary>
/// Phase 8 inference against PostgreSQL and RabbitMQ: model registry, queueing, fallback without PII
/// verification, abstention, audit, retries, feedback and cascade deletion (thesis §2.11, §2.15).
/// </summary>
[Trait("Category", "Integration")]
public class CvPredictionTests(CvPredictionFixture fixture) : IClassFixture<CvPredictionFixture>
{
    [Fact]
    public async Task AProfileThatBranchEDecidesIsStoredAsThePrimaryResult()
    {
        using var admin = await fixture.LoginAsync("admin@example.com");
        using var candidate = await fixture.RegisterAsync("branch-e@example.com");
        await CvIntakeTests.Consent(candidate);
        await fixture.ActivateAsync(admin, FakeInference.BranchEBundle);
        var id = await CvIntakeTests.IdOf(await CvIntakeTests.Upload(candidate, CvIntakeTests.Pdf("branch-e")));
        Assert.Equal("Ready", await CvIntakeTests.WaitForProcessing(candidate, id));
        Assert.Equal("Done", await WaitForAnalysis(candidate, id));
        var profile = await candidate.GetFromJsonAsync<JsonElement>($"/api/cv/{id}/profile");
        Assert.Equal(("branch_e", false), (profile.GetProperty("tierUsed").GetString(), profile.GetProperty("fallback").GetBoolean()));
        var listed = await admin.GetFromJsonAsync<JsonElement>("/api/admin/cv/predictions?purpose=quality_review&tier=branch_e");
        Assert.Equal(id, Assert.Single(listed.EnumerateArray()).GetProperty("cvId").GetString());
    }

    [Fact]
    public async Task FromUploadToProfileThroughRegistryQueueAndFeedback()
    {
        using var admin = await fixture.LoginAsync("admin@example.com");
        using var candidate = await fixture.RegisterAsync("analysed@example.com");
        await CvIntakeTests.Consent(candidate);
        await using var db = await fixture.OpenDatabaseAsync();
        await using (var deactivate = new NpgsqlCommand("UPDATE cv_model_bundles SET is_active = false", db)) await deactivate.ExecuteNonQueryAsync();

        // Without an active model the CV is stored but not analysed.
        var id = await CvIntakeTests.IdOf(await CvIntakeTests.Upload(candidate, CvIntakeTests.Pdf("analyse")));
        Assert.Equal("Ready", await CvIntakeTests.WaitForProcessing(candidate, id));
        Assert.Equal("not_analysed", await CvIntakeTests.Error(await candidate.GetAsync($"/api/cv/{id}/profile")));
        Assert.Equal("no_active_model", await CvIntakeTests.Error(await candidate.PostAsync($"/api/cv/{id}/analyze", null)));

        fixture.PublishBundle("cv-bundle-a");
        fixture.PublishBundle("cv-bundle-other-framework", "cv-v9");
        fixture.Models.Manifests["cv-bundle-broken"] = "{}"u8.ToArray();
        Assert.Equal(HttpStatusCode.Forbidden, (await candidate.PostAsync("/api/admin/cv/models/sync", null)).StatusCode);
        var synced = await (await admin.PostAsync("/api/admin/cv/models/sync", null)).Content.ReadFromJsonAsync<JsonElement>();
        Assert.Contains("cv-bundle-a", Strings(synced.GetProperty("registered")));
        Assert.Equal(["cv-bundle-broken"], Strings(synced.GetProperty("invalid")));
        Assert.Equal("framework_not_published", await CvIntakeTests.Error(await admin.PostAsync("/api/admin/cv/models/cv-bundle-other-framework/activate", null)));
        Assert.Equal(HttpStatusCode.NotFound, (await admin.PostAsync("/api/admin/cv/models/none/activate", null)).StatusCode);
        Assert.Equal(HttpStatusCode.OK, (await admin.PostAsync("/api/admin/cv/models/cv-bundle-a/activate", null)).StatusCode);

        Assert.Equal(HttpStatusCode.Accepted, (await candidate.PostAsync($"/api/cv/{id}/analyze", null)).StatusCode);
        Assert.Equal("Done", await WaitForAnalysis(candidate, id));
        Assert.Equal("already_analysed", await CvIntakeTests.Error(await candidate.PostAsync($"/api/cv/{id}/analyze", null)));
        var profile = await candidate.GetFromJsonAsync<JsonElement>($"/api/cv/{id}/profile");
        // PII recall is not verified for this preprocessing version, so nothing goes to the LLM.
        Assert.Equal(("tier1", true), (profile.GetProperty("tierUsed").GetString(), profile.GetProperty("fallback").GetBoolean()));
        var groups = profile.GetProperty("groups").EnumerateArray().ToDictionary(g => g.GetProperty("code").GetString()!);
        Assert.Equal(7, groups.Count);
        Assert.Equal(2, groups["FOUNDATION"].GetProperty("level").GetInt32());
        var text = (await candidate.GetFromJsonAsync<JsonElement>($"/api/cv/{id}")).GetProperty("text").GetString()!;
        var evidence = groups["FOUNDATION"].GetProperty("evidence")[0];
        Assert.Equal(FakeAnnotator.Evidence, text[evidence.GetProperty("start").GetInt32()..evidence.GetProperty("end").GetInt32()]);
        Assert.False(string.IsNullOrEmpty(evidence.GetProperty("indicator").GetProperty("textVi").GetString()));
        Assert.Equal("FOUNDATION.3.1", groups["FOUNDATION"].GetProperty("missingIndicators")[0].GetProperty("code").GetString());
        // An abstained group shows the participant no level at all.
        Assert.Equal(("NEEDS_REVIEW", JsonValueKind.Null), (groups["DATA"].GetProperty("status").GetString(), groups["DATA"].GetProperty("level").ValueKind));
        Assert.Equal(JsonValueKind.Null, groups["DATA"].GetProperty("details").ValueKind);

        using var stranger = await fixture.RegisterAsync("stranger@example.com");
        Assert.Equal(HttpStatusCode.NotFound, (await stranger.GetAsync($"/api/cv/{id}/profile")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await stranger.PostAsync($"/api/cv/{id}/analyze", null)).StatusCode);

        // After verification, a new analysis reaches the primary tier, and the disclosure is audited.
        (await admin.PostAsJsonAsync("/api/admin/annotation/pii-verifications", new
        {
            preprocessingVersion = "pp-test", documents = 30,
            byType = new[] { "EMAIL", "PHONE", "NAME" }.ToDictionary(t => t, _ => new { total = 30, removed = 30, recall = 1.0 })
        })).EnsureSuccessStatusCode();
        var rerun = await CvIntakeTests.IdOf(await admin.PostAsync($"/api/admin/cv/documents/{id}/analyze", null));
        Assert.Equal("Done", await WaitForAnalysis(candidate, id));
        Assert.Equal("purpose_required", await CvIntakeTests.Error(await admin.GetAsync($"/api/admin/cv/predictions/{rerun}")));
        var detail = await admin.GetFromJsonAsync<JsonElement>($"/api/admin/cv/predictions/{rerun}?purpose=quality_review");
        Assert.Equal(40, detail.GetProperty("tierAttempts")[0].GetProperty("latencyMs").GetInt32());
        Assert.Equal(("tier3", 0.0008m), (detail.GetProperty("tierUsed").GetString(), detail.GetProperty("llmCost").GetDecimal()));
        Assert.Equal(1, Group(detail, "DATA").GetProperty("details").GetProperty("predictedLevel").GetInt32());
        var audit = (await admin.GetFromJsonAsync<JsonElement>($"/api/admin/cv/audit?documentId={id}")).EnumerateArray()
            .Select(a => $"{a.GetProperty("action").GetString()}|{a.GetProperty("purpose").GetString()}|{a.GetProperty("detail").GetString()}").ToList();
        Assert.Contains("analyze|inference|cv-bundle-a; tier1 (llm_not_allowed); local", audit);
        Assert.Contains("analyze|inference|cv-bundle-a; tier3; sent to llm.test", audit);
        Assert.Contains(audit, a => a.StartsWith("read_profile|self_access"));

        Assert.Equal("invalid_feedback", await CvIntakeTests.Error(await Feedback(admin, rerun, new { group = "LEADERSHIP", level = 1 })));
        Assert.Equal("invalid_feedback", await CvIntakeTests.Error(await Feedback(admin, rerun, new { group = "DATA", level = 4 })));
        Assert.Equal(HttpStatusCode.OK, (await Feedback(admin, rerun, new { group = "DATA", level = 1 })).StatusCode);
        Assert.Equal(HttpStatusCode.OK, (await Feedback(admin, rerun, new { group = "DATA", level = 0, note = "Only a tool list" })).StatusCode);
        detail = await admin.GetFromJsonAsync<JsonElement>($"/api/admin/cv/predictions/{rerun}?purpose=quality_review");
        Assert.Equal("Only a tool list", Assert.Single(detail.GetProperty("feedback").EnumerateArray()).GetProperty("note").GetString());
        var listed = await admin.GetFromJsonAsync<JsonElement>("/api/admin/cv/predictions?purpose=quality_review&tier=tier3&needsReview=true");
        Assert.Contains(listed.EnumerateArray(), p => p.GetProperty("id").GetString() == rerun && p.GetProperty("feedback").GetInt32() == 1);
        var summary = await admin.GetFromJsonAsync<JsonElement>("/api/admin/cv/predictions/summary");
        Assert.True(summary.GetProperty("fallbackReasons").GetProperty("llm_not_allowed").GetInt32() >= 1);
        Assert.True(summary.GetProperty("analysisMs").GetProperty("p95").GetDouble() > 0);

        // Activating an earlier version is the rollback; a bundle changed under its version is reported.
        await fixture.ActivateAsync(admin, "cv-bundle-b");
        var rollback = await (await admin.PostAsync("/api/admin/cv/models/cv-bundle-a/activate", null)).Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal("cv-bundle-b", rollback.GetProperty("previous").GetString());
        var models = await admin.GetFromJsonAsync<JsonElement>("/api/admin/cv/models");
        Assert.Equal("cv-bundle-a", models.EnumerateArray().Single(m => m.GetProperty("isActive").GetBoolean()).GetProperty("version").GetString());
        fixture.PublishBundle("cv-bundle-b", "cv-v1-changed");
        synced = await (await admin.PostAsync("/api/admin/cv/models/sync", null)).Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(["cv-bundle-b"], Strings(synced.GetProperty("changed")));

        Assert.Equal(HttpStatusCode.NoContent, (await candidate.DeleteAsync($"/api/cv/{id}")).StatusCode);
        Assert.Equal(0, await CvIntakeTests.ScalarAsync(db, $"SELECT count(*) FROM cv_predictions WHERE cv_id = '{id}'"));
        Assert.Equal(0, await CvIntakeTests.ScalarAsync(db, $"SELECT count(*) FROM cv_prediction_feedback WHERE prediction_id = '{rerun}'"));
        Assert.DoesNotContain(fixture.Logs, line => line.Contains(FakeAnnotator.Evidence));
    }

    [Fact]
    public async Task OutagesAreRetriedAndLostMessagesPublishedAgain()
    {
        using var admin = await fixture.LoginAsync("admin@example.com");
        await fixture.ActivateAsync(admin, "cv-bundle-retry");
        using var candidate = await fixture.RegisterAsync("outage@example.com");
        await CvIntakeTests.Consent(candidate);
        var down = await CvIntakeTests.IdOf(await CvIntakeTests.Upload(candidate, CvIntakeTests.Pdf("ANALYZERDOWN")));
        var invalid = await CvIntakeTests.IdOf(await CvIntakeTests.Upload(candidate, CvIntakeTests.Pdf("BADSPAN")));
        var good = await CvIntakeTests.IdOf(await CvIntakeTests.Upload(candidate, CvIntakeTests.Pdf("good")));
        var blocked = await CvIntakeTests.IdOf(await CvIntakeTests.Upload(candidate, CvIntakeTests.Pdf("BLOCKED")));
        Assert.Equal("Failed", await WaitForAnalysis(candidate, down));
        Assert.Equal("Failed", await WaitForAnalysis(candidate, invalid));
        Assert.Equal("Done", await WaitForAnalysis(candidate, good));
        Assert.Equal("NeedsReview", await CvIntakeTests.WaitForProcessing(candidate, blocked));
        Assert.Equal("document_not_ready", await CvIntakeTests.Error(await candidate.PostAsync($"/api/cv/{blocked}/analyze", null)));

        await using var db = await fixture.OpenDatabaseAsync();
        Assert.Equal(1, await CvIntakeTests.ScalarAsync(db,
            $"SELECT count(*) FROM cv_predictions WHERE cv_id = '{down}' AND attempts = 2 AND error_code = 'bundle_download_failed'"));
        Assert.Equal(1, await CvIntakeTests.ScalarAsync(db,
            $"SELECT count(*) FROM cv_predictions WHERE cv_id = '{invalid}' AND attempts = 1 AND error_code = 'invalid_analyzer_output'"));
        // A row without a message, as after a broker outage, and one abandoned by a stopped worker.
        await using (var lose = new NpgsqlCommand($"UPDATE cv_predictions SET status = 'Queued', published_at = NULL, started_at = NULL, attempts = 0, completed_at = NULL WHERE cv_id = '{good}'", db))
            await lose.ExecuteNonQueryAsync();
        Assert.Equal("Done", await WaitForAnalysis(candidate, good));
        await using (var abandon = new NpgsqlCommand($"UPDATE cv_predictions SET status = 'Processing', started_at = now() - interval '1 hour', attempts = 1, completed_at = NULL WHERE cv_id = '{good}'", db))
            await abandon.ExecuteNonQueryAsync();
        Assert.Equal("Done", await WaitForAnalysis(candidate, good));

        // A failed analysis can be requested again, and reprocessing starts a new one.
        Assert.Equal(HttpStatusCode.Accepted, (await candidate.PostAsync($"/api/cv/{down}/analyze", null)).StatusCode);
        Assert.Equal(HttpStatusCode.Accepted, (await admin.PostAsJsonAsync($"/api/admin/cv/documents/{good}/reprocess", new { })).StatusCode);
        Assert.Equal("Ready", await CvIntakeTests.WaitForProcessing(candidate, good));
        Assert.Equal("Done", await WaitForAnalysis(candidate, good));
        Assert.Equal(2, await CvIntakeTests.ScalarAsync(db, $"SELECT count(*) FROM cv_predictions WHERE cv_id = '{good}'"));
    }

    private static List<string> Strings(JsonElement array) => array.EnumerateArray().Select(e => e.GetString()!).ToList();

    private static JsonElement Group(JsonElement prediction, string code) =>
        prediction.GetProperty("groups").EnumerateArray().Single(g => g.GetProperty("code").GetString() == code);

    private static Task<HttpResponseMessage> Feedback(HttpClient admin, string id, object request) =>
        admin.PutAsJsonAsync($"/api/admin/cv/predictions/{id}/feedback", request);

    internal static async Task<string> WaitForAnalysis(HttpClient client, string id)
    {
        for (var attempt = 0; attempt < 120; attempt++)
        {
            var status = (await client.GetFromJsonAsync<JsonElement>($"/api/cv/{id}/status")).GetProperty("analysisStatus").GetString();
            if (status is "Done" or "Failed") return status;
            await Task.Delay(250);
        }
        throw new TimeoutException($"CV {id} was not analysed.");
    }
}

/// <summary>
/// Stands in for competency inference: FOUNDATION 2 with evidence, DATA abstains on low confidence. The
/// answer comes from tier 3, or from tier 1 when the text may not leave the system. In the Branch E bundle,
/// Branch E answers without an LLM.
/// </summary>
internal static class FakeInference
{
    public const string BranchEBundle = "cv-bundle-branch-e";

    private static readonly string[] Codes = ["FOUNDATION", "DATA", "CRITICAL_THINKING", "APPLICATION", "ETHICS", "TOOLS", "FUTURE_OF_WORK"];

    public static HttpResponseMessage Respond(JsonElement request)
    {
        var document = request.GetProperty("document");
        var text = document.GetProperty("text").GetString()!;
        if (text.Contains("ANALYZERDOWN"))
            return new HttpResponseMessage(HttpStatusCode.ServiceUnavailable) { Content = JsonContent.Create(new { error = "bundle_download_failed" }) };
        var start = text.IndexOf(FakeAnnotator.Evidence, StringComparison.Ordinal);
        var end = text.Contains("BADSPAN") ? text.Length + 1 : start + FakeAnnotator.Evidence.Length;
        var bundle = request.GetProperty("bundle");
        var branchE = bundle.GetProperty("version").GetString() == BranchEBundle;
        var allowed = !branchE && request.GetProperty("allow_llm").GetBoolean();
        object[] evidence = [new { start, end, section = "EXPERIENCE", indicator = "FOUNDATION.2.1", source = branchE ? "branch_e" : "llm" }];
        return new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = JsonContent.Create(new
            {
                bundle_version = bundle.GetProperty("version").GetString(), bundle_sha256 = bundle.GetProperty("sha256").GetString(),
                framework_version = "cv-v1", preprocessing_version = document.GetProperty("preprocessing_version").GetString(),
                dictionary_version = "cv-lexicon-test", tier_used = branchE ? "branch_e" : allowed ? "tier3" : "tier1",
                fallback = !branchE && !allowed,
                attempts = branchE
                    ? new object[] { new { tier = "branch_e", error = (string?)null, latency_ms = 40 } }
                    : allowed
                    ? new object[] { new { tier = "tier3", error = (string?)null, latency_ms = 40 } }
                    : [new { tier = "tier3", error = "llm_not_allowed", latency_ms = 0 }, new { tier = "tier1", error = (string?)null, latency_ms = 2 }],
                llm = allowed
                    ? (object)new { sent = true, model = "fake-llm", endpoint_host = "llm.test", cost_usd = 0.0008 }
                    : new { sent = false },
                latency_ms = 42,
                groups = Codes.Select(code => new
                {
                    group = code, level = code == "FOUNDATION" ? 2 : code == "DATA" ? 1 : 0,
                    status = code == "FOUNDATION" ? "SCORED" : code == "DATA" ? "NEEDS_REVIEW" : "NO_EVIDENCE",
                    abstain_reasons = code == "DATA" ? new[] { "low_confidence" } : [],
                    confidence = code == "DATA" ? 0.4 : 0.95, threshold_probabilities = (double[]?)null,
                    evidence = code is "FOUNDATION" ? evidence : [],
                    missing_indicators = new[] { code == "FOUNDATION" ? "FOUNDATION.3.1" : $"{code}.1.1" }
                })
            })
        };
    }
}
