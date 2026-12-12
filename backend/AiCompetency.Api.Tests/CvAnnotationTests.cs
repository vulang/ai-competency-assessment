using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;
using AiCompetency.Api.Models;
using AiCompetency.Api.Services;
using Npgsql;
using Xunit;

namespace AiCompetency.Api.Tests;

public class CvAnnotationRulesTests
{
    private static CvGroupLabel Label(int? level, params string[] issues) => new("DATA", level,
        level is > 0 ? [new CvSpan(0, 5, "EXPERIENCE", "DATA.1.1")] : [], "", [.. issues]);

    [Theory]
    [InlineData(2, 2, "agreed", 2, null)]
    [InlineData(0, 0, "agreed", 0, null)]
    [InlineData(1, 2, "lower_of_adjacent", 1, null)]
    [InlineData(3, 2, "lower_of_adjacent", 2, null)]
    [InlineData(1, 3, "pending", null, "level_gap")]
    [InlineData(0, 1, "pending", null, "evidence_disagreement")]
    [InlineData(null, 1, "pending", null, "invalid_label")]
    public void TwoAnnotatorsResolveByTheThesisRule(int? a, int? b, string resolution, int? level, string? reason)
    {
        var resolved = CvAnnotationRules.Resolve("DATA", Label(a), Label(b), null);
        Assert.Equal((resolution, level, reason), (resolved.Resolution, resolved.Level, resolved.NeedsAdjudication));
    }

    [Fact]
    public void MissingSpansAndAnnotationsNeedAPersonAndAdjudicationOverrides()
    {
        Assert.Equal("missing_span", CvAnnotationRules.Resolve("DATA", Label(1, "missing_span"), Label(1), null).NeedsAdjudication);
        Assert.Equal("missing_annotation", CvAnnotationRules.Resolve("DATA", Label(1), null, null).NeedsAdjudication);
        var adjudication = new CvAdjudication { GroupCode = "DATA", Level = 2, Spans = """[{"start":1,"end":4,"section":"SKILLS","indicator":"DATA.2.1"}]""" };
        var resolved = CvAnnotationRules.Resolve("DATA", Label(0), Label(3), adjudication);
        Assert.Equal(("adjudicated", 2), (resolved.Resolution, resolved.Level));
        Assert.Equal(new CvSpan(1, 4, "SKILLS", "DATA.2.1"), Assert.Single(resolved.Spans));
        var both = CvAnnotationRules.Resolve("DATA", Label(2), Label(2) with { Spans = [new CvSpan(0, 5, "EXPERIENCE", "DATA.1.1"), new CvSpan(9, 12, "PROJECTS", "DATA.2.2")] }, null);
        Assert.Equal(2, both.Spans.Count); // spans of both annotators, without duplicates
    }

    [Fact]
    public void SpansCitingAnIndicatorAboveTheResolvedLevelAreDropped()
    {
        static CvGroupLabel Cited(int level, params string[] indicators) => new("DATA", level,
            [.. indicators.Select((code, i) => new CvSpan(10 * i, 10 * i + 5, "EXPERIENCE", code))], "", []);
        // Adjacent levels: the higher annotator's evidence for its own level does not stay on the lower label.
        var adjacent = CvAnnotationRules.Resolve("DATA", Cited(1, "DATA.1.1"), Cited(2, "DATA.1.3", "DATA.2.2"), null);
        Assert.Equal(("lower_of_adjacent", 1), (adjacent.Resolution, adjacent.Level));
        Assert.Equal(["DATA.1.1", "DATA.1.3"], adjacent.Spans.Select(s => s.Indicator!));
        // Equal levels drop an indicator cited above them too.
        var agreed = CvAnnotationRules.Resolve("DATA", Cited(2, "DATA.2.1", "DATA.3.1"), Cited(2, "DATA.2.2"), null);
        Assert.Equal(["DATA.2.1", "DATA.2.2"], agreed.Spans.Select(s => s.Indicator!));
        // A level 1–3 left with no span goes to a person.
        var none = CvAnnotationRules.Resolve("DATA", Cited(1, "DATA.2.2"), Cited(1, "DATA.3.1"), null);
        Assert.Equal(("pending", "missing_span"), (none.Resolution, none.NeedsAdjudication));
        Assert.Equal(2, CvAnnotationRules.IndicatorLevel("FUTURE_OF_WORK.2.1"));
        Assert.Null(CvAnnotationRules.IndicatorLevel("DATA"));
    }

    [Fact]
    public void DocumentStateFollowsTheGroups()
    {
        var agreed = new CvGroupResolution("DATA", 1, [], CvAnnotationRules.Agreed, null);
        var pending = new CvGroupResolution("TOOLS", null, [], CvAnnotationRules.Pending, CvAnnotationRules.LevelGap);
        var adjudicated = new CvGroupResolution("ETHICS", 0, [], CvAnnotationRules.Adjudicated, null);
        Assert.Equal("unannotated", CvAnnotationRules.State([agreed, pending], annotated: false, reviewRequested: false));
        Assert.Equal("needs_adjudication", CvAnnotationRules.State([agreed, pending], annotated: true, reviewRequested: false));
        Assert.Equal("complete", CvAnnotationRules.State([agreed, adjudicated], annotated: true, reviewRequested: false));
        Assert.Equal("needs_review", CvAnnotationRules.State([agreed, adjudicated], annotated: true, reviewRequested: true));
        Assert.Equal("complete", CvAnnotationRules.State([adjudicated], annotated: false, reviewRequested: true));
    }

    [Fact]
    public void AdjudicationNeedsEvidenceForLevelsOneToThree()
    {
        var indicators = new HashSet<string> { "DATA.1.1", "DATA.2.1" };
        var span = new CvSpan(0, 10, "EXPERIENCE", "DATA.2.1");
        var basic = new CvSpan(12, 18, "EXPERIENCE", "DATA.1.1");
        Assert.Null(CvAnnotationRules.ValidateAdjudication(2, [span], 20, indicators));
        Assert.Null(CvAnnotationRules.ValidateAdjudication(2, [basic, span], 20, indicators));
        Assert.Null(CvAnnotationRules.ValidateAdjudication(0, [], 20, indicators));
        Assert.Equal("span_required", CvAnnotationRules.ValidateAdjudication(1, [], 20, indicators));
        Assert.Equal("spans_need_level", CvAnnotationRules.ValidateAdjudication(0, [span], 20, indicators));
        Assert.Equal("invalid_span", CvAnnotationRules.ValidateAdjudication(2, [span with { End = 21 }], 20, indicators));
        Assert.Equal("invalid_indicator", CvAnnotationRules.ValidateAdjudication(2, [span with { Indicator = "TOOLS.2.1" }], 20, indicators));
        Assert.Equal("invalid_level", CvAnnotationRules.ValidateAdjudication(4, [span], 20, indicators));
    }

    [Fact]
    public void AdjudicationSpansCiteTheLabelsLevelAndNoneAbove()
    {
        var indicators = new HashSet<string> { "DATA.1.1", "DATA.2.1" };
        var basic = new CvSpan(0, 5, "EXPERIENCE", "DATA.1.1");
        var intermediate = new CvSpan(6, 10, "EXPERIENCE", "DATA.2.1");
        Assert.Equal("indicator_above_level", CvAnnotationRules.ValidateAdjudication(1, [basic, intermediate], 20, indicators));
        Assert.Equal("indicator_at_level_required", CvAnnotationRules.ValidateAdjudication(2, [basic], 20, indicators));
        Assert.Equal("indicator_at_level_required", CvAnnotationRules.ValidateAdjudication(3, [intermediate], 20, indicators));
        Assert.Null(CvAnnotationRules.ValidateAdjudication(1, [basic], 20, indicators));
    }

    [Fact]
    public void AnnotatorOutputMustCoverTheFrameworkAndStayInTheText()
    {
        var framework = new CvFrameworkVersion
        {
            Version = "cv-test",
            Groups = [new CvCompetencyGroup { Code = "DATA", Indicators = [new BehaviorIndicator { Code = "DATA.1.1" }] }]
        };
        CvAnalyzerAnnotation Result(params CvGroupLabel[] labels) => new("A", "m", "rubric-v1", 0, 7, "llm.test", "g", "cv-test",
            [.. labels], 1, default, null);
        Assert.Null(CvAnnotator.Validate(Result(Label(1)), framework, 10));
        Assert.Null(CvAnnotator.Validate(Result(Label(null, "invalid_level")), framework, 10));
        Assert.Equal("invalid_analyzer_output", CvAnnotator.Validate(Result(Label(1)), framework, 3));
        Assert.Equal("invalid_analyzer_output", CvAnnotator.Validate(Result(Label(1) with { Group = "TOOLS" }), framework, 10));
        Assert.Equal("invalid_analyzer_output", CvAnnotator.Validate(Result(Label(1), Label(1)), framework, 10));
        Assert.Equal("invalid_analyzer_output", CvAnnotator.Validate(Result(Label(1) with
        {
            Spans = [new CvSpan(0, 5, "EXPERIENCE", "DATA.3.3")]
        }), framework, 10));
    }
}

/// <summary>
/// Phase 4 annotation against PostgreSQL: the PII-verification gate, two LLM annotators through the
/// analyzer, adjudication, test-set review, export, imports and cascade deletion (thesis §2.3, §2.4).
/// </summary>
[Trait("Category", "Integration")]
public class CvAnnotationTests(CvIntakeFixture fixture) : IClassFixture<CvIntakeFixture>
{
    [Fact]
    public async Task TwoAnnotatorsAdjudicationReviewAndExport()
    {
        using var candidate = await fixture.RegisterAsync("annotated@example.com");
        await CvIntakeTests.Consent(candidate);
        var id = await CvIntakeTests.IdOf(await CvIntakeTests.Upload(candidate, CvIntakeTests.Pdf("annotate")));
        Assert.Equal("Ready", await CvIntakeTests.WaitForProcessing(candidate, id));
        using var admin = await fixture.LoginAsync("admin@example.com");
        Assert.Equal(HttpStatusCode.Forbidden, (await candidate.GetAsync("/api/admin/annotation/summary")).StatusCode);

        // Real CVs wait until PII recall on real CVs passed for their preprocessing version.
        var run = await Run(admin, new { sources = new[] { "A" } });
        Assert.Equal((0, 1), (run.GetProperty("queued").GetInt32(), run.GetProperty("awaitingPiiVerification").GetInt32()));
        Assert.False(await Verify(admin, 12, 1.0));
        Assert.False(await Verify(admin, 30, 0.97));
        Assert.True(await Verify(admin, 30, 0.99));
        Assert.Equal(1, (await Run(admin, new { sources = new[] { "A" } })).GetProperty("queued").GetInt32());
        var listed = await WaitForState(admin, id, "needs_adjudication");
        Assert.Equal(["DATA:level_gap", "ETHICS:missing_span"], listed.GetProperty("pending").EnumerateArray()
            .Select(p => $"{p.GetProperty("group").GetString()}:{p.GetProperty("reason").GetString()}").Order());
        Assert.Equal(1, (await Run(admin, new { sources = new[] { "A" } })).GetProperty("alreadyAnnotated").GetInt32());

        var detail = await admin.GetFromJsonAsync<JsonElement>($"/api/admin/annotation/documents/{id}?purpose=annotation");
        var text = detail.GetProperty("text").GetString()!;
        var groups = detail.GetProperty("groups").EnumerateArray().ToDictionary(g => g.GetProperty("code").GetString()!);
        Assert.Equal(7, groups.Count);
        Assert.Equal(("agreed", 2), Resolution(groups["APPLICATION"]));
        Assert.Equal(("lower_of_adjacent", 1), Resolution(groups["TOOLS"]));
        Assert.Equal("fake-b", detail.GetProperty("annotations").GetProperty("b").GetProperty("model").GetString());

        var start = text.IndexOf(FakeAnnotator.Evidence, StringComparison.Ordinal);
        var span = new { start, end = start + FakeAnnotator.Evidence.Length, indicator = "DATA.2.1" };
        Assert.Equal("span_required", await CvIntakeTests.Error(await Adjudicate(admin, id, "DATA", new { level = 2 })));
        Assert.Equal("invalid_indicator", await CvIntakeTests.Error(await Adjudicate(admin, id, "DATA",
            new { level = 2, spans = new[] { span with { indicator = "TOOLS.2.1" } } })));
        Assert.Equal("invalid_span", await CvIntakeTests.Error(await Adjudicate(admin, id, "DATA",
            new { level = 2, spans = new[] { span with { end = text.Length + 1 } } })));
        var saved = await Adjudicate(admin, id, "DATA", new { level = 2, spans = new[] { span }, note = "role is explicit" });
        Assert.Equal(HttpStatusCode.OK, saved.StatusCode);
        Assert.Equal("EXPERIENCE", (await saved.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("spans")[0].GetProperty("section").GetString());
        Assert.Equal(HttpStatusCode.OK, (await Adjudicate(admin, id, "ETHICS", new { level = 0 })).StatusCode);
        await WaitForState(admin, id, "complete");

        // A test-split CV needs a person to confirm all seven groups.
        var review = await (await admin.PostAsJsonAsync("/api/admin/annotation/review-requests",
            new { documentIds = new[] { Guid.Parse(id), Guid.NewGuid() } })).Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal((1, 1), (review.GetProperty("added").GetInt32(), review.GetProperty("unknown").GetInt32()));
        await WaitForState(admin, id, "needs_review");
        foreach (var group in groups.Keys.Except(["DATA", "ETHICS"]))
        {
            var level = group is "APPLICATION" ? 2 : group is "TOOLS" ? 1 : 0;
            object request = level == 0
                ? new { level, reason = "test_review" }
                : new { level, reason = "test_review", spans = new[] { new { span.start, span.end, indicator = $"{group}.{level}.1" } } };
            Assert.Equal(HttpStatusCode.OK, (await Adjudicate(admin, id, group, request)).StatusCode);
        }
        var reviewed = await WaitForState(admin, id, "complete");
        Assert.True(reviewed.GetProperty("humanReviewed").GetBoolean());

        Assert.Equal("purpose_required", await CvIntakeTests.Error(await admin.GetAsync("/api/admin/annotation/export")));
        var export = await admin.GetAsync("/api/admin/annotation/export?purpose=research_analysis&sources=A");
        Assert.Equal("application/x-ndjson", export.Content.Headers.ContentType?.MediaType);
        var record = (await export.Content.ReadAsStringAsync()).Split('\n', StringSplitOptions.RemoveEmptyEntries)
            .Select(l => JsonDocument.Parse(l).RootElement).Single(r => r.GetProperty("id").GetString() == id);
        Assert.Equal(text, record.GetProperty("text").GetString());
        Assert.Equal(["llm:A", "llm:B"], record.GetProperty("annotations").EnumerateArray().Select(a => a.GetProperty("annotator_id").GetString()));
        Assert.True(record.GetProperty("human_reviewed").GetBoolean());
        Assert.Equal(2, record.GetProperty("gold").GetProperty("DATA").GetProperty("level").GetInt32());
        Assert.Equal("cv-guide-v3", record.GetProperty("guideline_version").GetString());
        var dataDecision = record.GetProperty("adjudications").EnumerateArray().Single(a => a.GetProperty("group").GetString() == "DATA");
        Assert.Equal("role is explicit", dataDecision.GetProperty("note").GetString());
        Assert.Equal("cv-guide-v3", dataDecision.GetProperty("guideline_version").GetString());

        var audit = (await admin.GetFromJsonAsync<JsonElement>($"/api/admin/cv/audit?documentId={id}")).EnumerateArray().ToList();
        Assert.Contains(audit, a => a.GetProperty("action").GetString() == "annotate" && a.GetProperty("detail").GetString()!.Contains("llm.test"));
        Assert.Contains(audit, a => a.GetProperty("action").GetString() == "adjudicate");

        // Withdrawal of the CV removes its annotation data too.
        Assert.Equal(HttpStatusCode.NoContent, (await candidate.DeleteAsync($"/api/cv/{id}")).StatusCode);
        await using var db = await fixture.OpenDatabaseAsync();
        foreach (var table in new[] { "cv_annotations", "cv_adjudications", "cv_annotation_tasks", "cv_review_requests" })
            Assert.Equal(0, await CvIntakeTests.ScalarAsync(db, $"SELECT count(*) FROM {table} WHERE document_id = '{id}'"));
    }

    [Fact]
    public async Task ImportsAndAnnotatorOutages()
    {
        using var admin = await fixture.LoginAsync("admin@example.com");
        Assert.Equal("provenance_required", await CvIntakeTests.Error(await Import(admin, CvIntakeTests.Pdf("public"), "B", null)));
        Assert.Equal("invalid_source", await CvIntakeTests.Error(await Import(admin, CvIntakeTests.Pdf("x"), "A", "{}")));
        Assert.Equal("invalid_provenance", await CvIntakeTests.Error(await Import(admin, CvIntakeTests.Pdf("x"), "B", "[1]")));
        var posting = await CvIntakeTests.IdOf(await Import(admin, CvIntakeTests.Pdf("posting"), "C", """{"dataset":"jobs-2026"}"""));
        var synthetic = await CvIntakeTests.IdOf(await Import(admin, CvIntakeTests.Pdf("synthetic LLMDOWN"), "D",
            """{"generator":"synthetic_llm","scenario":{"TOOLS":2}}"""));
        Assert.Equal("duplicate_file", await CvIntakeTests.Error(await Import(admin, CvIntakeTests.Pdf("posting"), "C", "{}")));
        var document = await WaitForDocument(admin, synthetic);
        Assert.True(document.GetProperty("isSynthetic").GetBoolean());
        await WaitForDocument(admin, posting);

        Assert.Equal("invalid_source", await CvIntakeTests.Error(await admin.PostAsJsonAsync("/api/admin/annotation/runs", new { sources = new[] { "C" } })));
        var run = await Run(admin, new { documentIds = new[] { Guid.Parse(synthetic), Guid.Parse(posting) } });
        Assert.Equal((1, 1), (run.GetProperty("queued").GetInt32(), run.GetProperty("notEligible").GetInt32()));
        // Annotator B's endpoint is down for this CV: it is retried, then fails; A's labels are kept.
        for (var attempt = 0; ; attempt++)
        {
            var row = (await admin.GetFromJsonAsync<JsonElement>("/api/admin/annotation/documents?purpose=annotation&source=D"))
                .EnumerateArray().Single(d => d.GetProperty("id").GetString() == synthetic);
            var tasks = row.GetProperty("tasks").EnumerateArray().ToDictionary(t => t.GetProperty("annotator").GetString()!);
            if (tasks.Count == 2 && tasks["B"].GetProperty("status").GetString() == "Failed")
            {
                Assert.Equal("llm_unavailable", tasks["B"].GetProperty("errorCode").GetString());
                Assert.Equal(2, tasks["B"].GetProperty("attempts").GetInt32());
                Assert.Equal("Done", tasks["A"].GetProperty("status").GetString());
                Assert.Equal("unannotated", row.GetProperty("state").GetString());
                break;
            }
            Assert.True(attempt < 120, "annotation did not finish");
            await Task.Delay(250);
        }
        var summary = await admin.GetFromJsonAsync<JsonElement>("/api/admin/annotation/summary");
        Assert.Equal(1, summary.GetProperty("taskErrors").GetProperty("llm_unavailable").GetInt32());
        var cvSummary = await admin.GetFromJsonAsync<JsonElement>("/api/admin/cv/summary");
        Assert.True(cvSummary.GetProperty("bySource").GetProperty("D").GetInt32() >= 1);
    }

    private static (string, int?) Resolution(JsonElement group)
    {
        var resolution = group.GetProperty("resolution");
        return (resolution.GetProperty("resolution").GetString()!,
            resolution.GetProperty("level").ValueKind == JsonValueKind.Null ? null : resolution.GetProperty("level").GetInt32());
    }

    private static async Task<JsonElement> Run(HttpClient admin, object request)
    {
        var response = await admin.PostAsJsonAsync("/api/admin/annotation/runs", request);
        Assert.Equal(HttpStatusCode.Accepted, response.StatusCode);
        return await response.Content.ReadFromJsonAsync<JsonElement>();
    }

    private static async Task<bool> Verify(HttpClient admin, int documents, double nameRecall)
    {
        var response = await admin.PostAsJsonAsync("/api/admin/annotation/pii-verifications", new
        {
            preprocessingVersion = "pp-test", documents,
            byType = new Dictionary<string, object>
            {
                ["EMAIL"] = new { total = 30, removed = 30, recall = 1.0 },
                ["PHONE"] = new { total = 29, removed = 29, recall = 1.0 },
                ["NAME"] = new { total = 100, removed = (int)(nameRecall * 100), recall = nameRecall }
            }
        });
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        return (await response.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("passed").GetBoolean();
    }

    private static Task<HttpResponseMessage> Adjudicate(HttpClient admin, string id, string group, object request) =>
        admin.PutAsJsonAsync($"/api/admin/annotation/documents/{id}/groups/{group}", request);

    private static async Task<JsonElement> WaitForState(HttpClient admin, string id, string state)
    {
        for (var attempt = 0; attempt < 120; attempt++)
        {
            var row = (await admin.GetFromJsonAsync<JsonElement>("/api/admin/annotation/documents?purpose=annotation"))
                .EnumerateArray().SingleOrDefault(d => d.GetProperty("id").GetString() == id);
            if (row.ValueKind != JsonValueKind.Undefined && row.GetProperty("state").GetString() == state) return row;
            await Task.Delay(250);
        }
        throw new TimeoutException($"CV {id} did not reach {state}.");
    }

    private static async Task<JsonElement> WaitForDocument(HttpClient admin, string id)
    {
        for (var attempt = 0; attempt < 120; attempt++)
        {
            var document = await admin.GetFromJsonAsync<JsonElement>($"/api/admin/cv/documents/{id}?purpose=data_management");
            if (document.GetProperty("status").GetString() == "Ready") return document;
            await Task.Delay(250);
        }
        throw new TimeoutException($"Import {id} was not processed.");
    }

    private static async Task<HttpResponseMessage> Import(HttpClient admin, byte[] data, string source, string? provenance)
    {
        using var content = new MultipartFormDataContent();
        var file = new ByteArrayContent(data);
        file.Headers.ContentType = new MediaTypeHeaderValue("application/pdf");
        content.Add(file, "file", "import.pdf");
        content.Add(new StringContent(source), "source");
        if (provenance != null) content.Add(new StringContent(provenance), "provenance");
        return await admin.PostAsync("/api/admin/cv/import", content);
    }
}

/// <summary>
/// Stands in for the LLM annotators of cv-analyzer. A and B agree on APPLICATION, disagree by one
/// level on TOOLS, by two on DATA, and B gives ETHICS a level without evidence. B's endpoint is down
/// for a CV containing LLMDOWN.
/// </summary>
internal static class FakeAnnotator
{
    public const string Evidence = "Xây dựng mô hình phân loại văn bản bằng PhoBERT";

    public static HttpResponseMessage Respond(JsonElement request)
    {
        var annotator = request.GetProperty("annotator").GetString()!;
        var text = request.GetProperty("document").GetProperty("text").GetString()!;
        if (annotator == "B" && text.Contains("LLMDOWN"))
            return new HttpResponseMessage(HttpStatusCode.BadGateway) { Content = JsonContent.Create(new { error = "llm_unavailable" }) };
        var start = text.IndexOf(Evidence, StringComparison.Ordinal);
        var levels = annotator == "A"
            ? new Dictionary<string, int> { ["APPLICATION"] = 2, ["DATA"] = 1, ["TOOLS"] = 1 }
            : new Dictionary<string, int> { ["APPLICATION"] = 2, ["DATA"] = 3, ["TOOLS"] = 2, ["ETHICS"] = 1 };
        var labels = request.GetProperty("framework").GetProperty("groups").EnumerateArray().Select(g =>
        {
            var code = g.GetProperty("code").GetString()!;
            var level = levels.GetValueOrDefault(code);
            var withoutEvidence = annotator == "B" && code == "ETHICS";
            var spans = level == 0 || withoutEvidence || start < 0
                ? Array.Empty<object>()
                : [new { start, end = start + Evidence.Length, section = "EXPERIENCE", indicator = $"{code}.{level}.1" }];
            return new { group = code, level, spans, rationale = "fake", issues = withoutEvidence ? new[] { "missing_span" } : [] };
        }).ToList();
        return new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = JsonContent.Create(new
            {
                annotator, model = $"fake-{annotator.ToLowerInvariant()}", prompt_version = annotator == "A" ? "rubric-v1" : "evidence-v1",
                temperature = 0.0, seed = 7, endpoint_host = "llm.test",
                guideline_version = request.GetProperty("guideline_version").GetString(),
                framework_version = request.GetProperty("framework").GetProperty("version").GetString(),
                labels, attempts = 1, usage = new { total_tokens = 42 }, reply_sha256 = new string('a', 64)
            })
        };
    }
}
