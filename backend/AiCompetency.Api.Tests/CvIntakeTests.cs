using System.Collections.Concurrent;
using System.IO.Compression;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Runtime.CompilerServices;
using System.Text;
using System.Text.Json;
using AiCompetency.Api.Services;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Extensions.Logging;
using Npgsql;
using Testcontainers.PostgreSql;
using Xunit;

namespace AiCompetency.Api.Tests;

/// <summary>
/// Phase 3 CV intake against PostgreSQL: consent gating, upload validation, processing through the
/// analyzer, the PII vault boundary, audit, deletion, withdrawal and retention (thesis §2.4.3).
/// </summary>
[Trait("Category", "Integration")]
public class CvIntakeTests(CvIntakeFixture fixture) : IClassFixture<CvIntakeFixture>
{
    private const string Name = "Nguyễn Thị Kim Thoa";
    private const string Email = "kimthoa.nguyen@example.org";
    private const string FileName = "CV_NguyenThiKimThoa.pdf";

    [Fact]
    public async Task OffsetsCountCodePointsWhenTheTextHasEmoji()
    {
        using var candidate = await fixture.RegisterAsync("emoji@example.com");
        await Consent(candidate);
        var id = await IdOf(await Upload(candidate, Pdf("EMOJI")));
        Assert.Equal("Ready", await WaitForProcessing(candidate, id));
        var text = (await candidate.GetFromJsonAsync<JsonElement>($"/api/cv/{id}")).GetProperty("text").GetString()!;
        Assert.Contains("📧Email: [EMAIL]", text);

        using var admin = await fixture.LoginAsync("admin@example.com");
        Task<HttpResponseMessage> Adjudicate(int end) => admin.PutAsJsonAsync($"/api/admin/annotation/documents/{id}/groups/DATA",
            new { level = 1, spans = new[] { new { start = 0, end, indicator = "DATA.1.1" } } });
        Assert.Equal("invalid_span", await Error(await Adjudicate(text.Length)));
        Assert.Equal(HttpStatusCode.OK, (await Adjudicate(text.Length - 1)).StatusCode);
    }

    [Fact]
    public async Task PublishingAConsentFormNeedsAnApproverAndCompletedText()
    {
        using var admin = await fixture.LoginAsync("admin@example.com");
        var draft = await admin.PostAsJsonAsync("/api/admin/cv/consent-forms/consent-v1-draft/publish", new { approvedBy = "Supervisor" });
        Assert.Equal(HttpStatusCode.BadRequest, draft.StatusCode);
        Assert.Equal("placeholders_remain", await Error(draft));
        Assert.Equal(HttpStatusCode.BadRequest,
            (await admin.PostAsJsonAsync($"/api/admin/cv/consent-forms/{CvIntakeFixture.FormVersion}/publish", new { approvedBy = " " })).StatusCode);
        var forms = await admin.GetFromJsonAsync<JsonElement>("/api/admin/cv/consent-forms");
        var active = forms.EnumerateArray().Single(f => f.GetProperty("isActive").GetBoolean());
        Assert.Equal(CvIntakeFixture.FormVersion, active.GetProperty("version").GetString());
        Assert.Contains("{retention_months} tháng", active.GetProperty("bodyVi").GetString()); // staff edit the template
        Assert.Equal(HttpStatusCode.Conflict, (await admin.PutAsJsonAsync($"/api/admin/cv/consent-forms/{CvIntakeFixture.FormVersion}",
            CvIntakeFixture.FormRequest(CvIntakeFixture.FormVersion))).StatusCode);

        using var candidate = await fixture.RegisterAsync("forms@example.com");
        var shown = (await candidate.GetFromJsonAsync<JsonElement>("/api/cv/consent")).GetProperty("form");
        Assert.Contains("24 tháng", shown.GetProperty("bodyVi").GetString()); // participants see the period
        Assert.Equal(HttpStatusCode.Forbidden, (await candidate.GetAsync("/api/admin/cv/documents?purpose=quality_review")).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, (await candidate.GetAsync("/api/admin/cv/consent-forms")).StatusCode);
    }

    [Fact]
    public async Task UploadIsDeidentifiedAndIdentifyingDataStaysInTheVault()
    {
        using var carol = await fixture.RegisterAsync("carol@example.com");
        var consent = await carol.GetFromJsonAsync<JsonElement>("/api/cv/consent");
        Assert.False(consent.GetProperty("consentCurrent").GetBoolean());
        Assert.Equal("consent_required", await Error(await Upload(carol, Pdf("ok"))));
        Assert.Equal("confirmations_incomplete", await Error(await carol.PostAsJsonAsync("/api/cv/consent",
            new { version = CvIntakeFixture.FormVersion, confirmations = new[] { "read" } })));
        await Consent(carol);
        Assert.True((await carol.GetFromJsonAsync<JsonElement>("/api/cv/consent")).GetProperty("consentCurrent").GetBoolean());

        Assert.Equal(HttpStatusCode.UnsupportedMediaType, (await Upload(carol, Encoding.UTF8.GetBytes("plain text"), "cv.pdf")).StatusCode);
        Assert.Equal(HttpStatusCode.RequestEntityTooLarge, (await Upload(carol, Pdf("big", 70_000))).StatusCode);
        var accepted = await Upload(carol, Pdf("ok"));
        Assert.Equal(HttpStatusCode.Accepted, accepted.StatusCode);
        var id = (await accepted.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("id").GetString()!;
        Assert.Equal("Ready", await WaitForProcessing(carol, id));
        Assert.Equal("duplicate_file", await Error(await Upload(carol, Pdf("ok"))));
        var docx = await Upload(carol, Docx(), "cv.docx");
        Assert.Equal(HttpStatusCode.Accepted, docx.StatusCode);

        var detail = await carol.GetFromJsonAsync<JsonElement>($"/api/cv/{id}");
        Assert.Equal(FileName, detail.GetProperty("fileName").GetString());
        Assert.StartsWith("[NAME]\nEmail: [EMAIL]", detail.GetProperty("text").GetString());
        Assert.Equal("pp-test", detail.GetProperty("preprocessingVersion").GetString());
        Assert.Equal("EXPERIENCE", detail.GetProperty("sections")[1].GetProperty("label").GetString());
        Assert.True(detail.GetProperty("purgeAfter").GetDateTimeOffset() > DateTimeOffset.UtcNow.AddMonths(23));

        using var bob = await fixture.RegisterAsync("bob.cv@example.com");
        Assert.Equal(HttpStatusCode.NotFound, (await bob.GetAsync($"/api/cv/{id}")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await bob.DeleteAsync($"/api/cv/{id}")).StatusCode);
        Assert.Equal(0, (await bob.GetFromJsonAsync<JsonElement>("/api/cv")).GetArrayLength());

        using var admin = await fixture.LoginAsync("admin@example.com");
        Assert.Equal("purpose_required", await Error(await admin.GetAsync("/api/admin/cv/documents")));
        var listed = await admin.GetFromJsonAsync<JsonElement>("/api/admin/cv/documents?purpose=quality_review");
        var row = listed.EnumerateArray().Single(d => d.GetProperty("id").GetString() == id);
        Assert.Equal("A", row.GetProperty("source").GetString());
        Assert.False(row.TryGetProperty("fileName", out _));
        var staffView = await admin.GetFromJsonAsync<JsonElement>($"/api/admin/cv/documents/{id}?purpose=annotation");
        Assert.False(staffView.TryGetProperty("fileName", out _));
        var audit = (await admin.GetFromJsonAsync<JsonElement>($"/api/admin/cv/audit?documentId={id}")).EnumerateArray().ToList();
        Assert.Contains(audit, a => a.GetProperty("action").GetString() == "upload" && a.GetProperty("actor").GetString() == "subject");
        Assert.Contains(audit, a => a.GetProperty("action").GetString() == "preprocess" && a.GetProperty("purpose").GetString() == "preprocessing");
        Assert.Contains(audit, a => a.GetProperty("action").GetString() == "read" && a.GetProperty("purpose").GetString() == "annotation"
                                    && a.GetProperty("actor").GetString() == "admin@example.com");
        Assert.DoesNotContain(audit, a => a.GetProperty("actor").GetString() == "carol@example.com");

        // Thesis §2.4.3: identifying values exist only in the vault schema, never in analysis tables or logs.
        await using var db = await fixture.OpenDatabaseAsync();
        foreach (var value in new[] { Name, Email, FileName })
        {
            Assert.Equal(0, await CountInSchemaAsync(db, "public", value));
            Assert.True(await CountInSchemaAsync(db, "vault", value) > 0, value);
            Assert.DoesNotContain(fixture.Logs, line => line.Contains(value, StringComparison.OrdinalIgnoreCase));
        }
        await using var tamper = new NpgsqlCommand("UPDATE vault.cv_audit_log SET purpose = 'edited'", db);
        var refused = await Assert.ThrowsAsync<PostgresException>(() => tamper.ExecuteNonQueryAsync());
        Assert.Contains("append-only", refused.MessageText);
    }

    [Fact]
    public async Task QualityFlagsAndAnalyzerRejectionsAreRecorded()
    {
        using var erin = await fixture.RegisterAsync("erin@example.com");
        await Consent(erin);
        var flagged = await IdOf(await Upload(erin, Pdf("BLOCKED")));
        var unreadable = await IdOf(await Upload(erin, Pdf("UNREADABLE")));
        var residue = await IdOf(await Upload(erin, Pdf("RESIDUE")));
        Assert.Equal("NeedsReview", await WaitForProcessing(erin, flagged));
        Assert.Equal("Failed", await WaitForProcessing(erin, unreadable));
        Assert.Equal("Failed", await WaitForProcessing(erin, residue));
        var status = await erin.GetFromJsonAsync<JsonElement>($"/api/cv/{flagged}/status");
        Assert.False(status.GetProperty("autoInferenceAllowed").GetBoolean());
        Assert.Equal("too_short", status.GetProperty("qualityFlags")[0].GetString());
        Assert.Equal("pdf_unreadable", (await erin.GetFromJsonAsync<JsonElement>($"/api/cv/{unreadable}/status")).GetProperty("errorCode").GetString());
        var leaked = await erin.GetFromJsonAsync<JsonElement>($"/api/cv/{residue}");
        Assert.Equal("pii_residue", leaked.GetProperty("errorCode").GetString());
        Assert.Equal(JsonValueKind.Null, leaked.GetProperty("text").ValueKind);
        await using var db = await fixture.OpenDatabaseAsync();
        Assert.Equal(0, await CountInSchemaAsync(db, "public", Email));

        using var admin = await fixture.LoginAsync("admin@example.com");
        var summary = await admin.GetFromJsonAsync<JsonElement>("/api/admin/cv/summary");
        Assert.True(summary.GetProperty("flags").GetProperty("too_short").GetInt32() >= 1);
        Assert.Equal(HttpStatusCode.Accepted, (await admin.PostAsJsonAsync($"/api/admin/cv/documents/{unreadable}/reprocess", new { })).StatusCode);
        Assert.Equal("Failed", await WaitForProcessing(erin, unreadable));
    }

    [Fact]
    public async Task DeletionWithdrawalAndRetentionRemoveIdentifyingData()
    {
        using var dave = await fixture.RegisterAsync("dave@example.com");
        await Consent(dave);
        var stored = fixture.Store.Count; // the store is shared with the other tests in this class
        var first = await IdOf(await Upload(dave, Pdf("first")));
        var second = await IdOf(await Upload(dave, Pdf("second")));
        await WaitForProcessing(dave, first);
        await WaitForProcessing(dave, second);
        Assert.Equal(stored + 2, fixture.Store.Count);

        Assert.Equal(HttpStatusCode.NoContent, (await dave.DeleteAsync($"/api/cv/{first}")).StatusCode);
        Assert.Equal(stored + 1, fixture.Store.Count);
        Assert.Equal(HttpStatusCode.NotFound, (await dave.GetAsync($"/api/cv/{first}/status")).StatusCode);
        await using (var db = await fixture.OpenDatabaseAsync())
        {
            Assert.Equal(0L, await ScalarAsync(db, $"SELECT count(*) FROM cv_documents WHERE id = '{first}'"));
            Assert.Equal(0L, await ScalarAsync(db, $"SELECT count(*) FROM vault.cv_pii_entities WHERE document_id = '{first}'"));
        }

        var withdrawn = await dave.PostAsync("/api/cv/consent/withdraw", null);
        Assert.Equal(1, (await withdrawn.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("deletedDocuments").GetInt32());
        Assert.Equal(stored, fixture.Store.Count);
        Assert.Equal(0, (await dave.GetFromJsonAsync<JsonElement>("/api/cv")).GetArrayLength());
        Assert.Equal("consent_required", await Error(await Upload(dave, Pdf("third"))));

        // Consent again, then let the retention period of the new upload run out.
        await Consent(dave);
        var kept = await IdOf(await Upload(dave, Pdf("third")));
        Assert.Equal("Ready", await WaitForProcessing(dave, kept));
        await using (var db = await fixture.OpenDatabaseAsync())
        {
            Assert.Equal(1L, await ScalarAsync(db, "SELECT count(*) FROM vault.cv_consents WHERE withdrawn_at IS NOT NULL"
                + " AND user_id = (SELECT \"Id\" FROM \"AspNetUsers\" WHERE \"UserName\" = 'dave@example.com')"));
            await using var expire = new NpgsqlCommand($"UPDATE vault.cv_files SET purge_after = now() - interval '1 day', "
                + $"uploaded_at = now() - interval '2 days' WHERE document_id = '{kept}'", db);
            await expire.ExecuteNonQueryAsync();
            await using var age = new NpgsqlCommand("UPDATE vault.cv_subjects SET created_at = now() - interval '2 days'", db);
            await age.ExecuteNonQueryAsync();
        }
        await using (var scope = fixture.Services.CreateAsyncScope())
            Assert.Equal(1, await scope.ServiceProvider.GetRequiredService<CvDataService>().PurgeDueAsync(CancellationToken.None));
        Assert.Equal(stored, fixture.Store.Count);
        await using (var db = await fixture.OpenDatabaseAsync())
        {
            Assert.Equal(1L, await ScalarAsync(db, $"SELECT count(*) FROM cv_documents WHERE id = '{kept}' AND text IS NOT NULL"));
            Assert.Equal(0L, await ScalarAsync(db, $"SELECT count(*) FROM vault.cv_files WHERE document_id = '{kept}'"));
            Assert.Equal(0L, await ScalarAsync(db, $"SELECT count(*) FROM vault.cv_pii_entities WHERE document_id = '{kept}'"));
            Assert.Equal(0L, await ScalarAsync(db, "SELECT count(*) FROM vault.cv_subjects s JOIN \"AspNetUsers\" u ON u.\"Id\" = s.user_id"
                + " WHERE u.\"UserName\" = 'dave@example.com'"));
            Assert.Equal(1L, await ScalarAsync(db, $"SELECT count(*) FROM vault.cv_audit_log WHERE action = 'retention_purge' AND document_id = '{kept}'"));
        }
        // The remaining de-identified text can no longer be traced to the account.
        Assert.Equal(0, (await dave.GetFromJsonAsync<JsonElement>("/api/cv")).GetArrayLength());
    }

    internal static async Task Consent(HttpClient client)
    {
        var response = await client.PostAsJsonAsync("/api/cv/consent", new
        {
            version = CvIntakeFixture.FormVersion, confirmations = new[] { "read", "adult", "processing", "withdrawal" }
        });
        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
    }

    internal static async Task<HttpResponseMessage> Upload(HttpClient client, byte[] data, string fileName = FileName)
    {
        using var content = new MultipartFormDataContent();
        var file = new ByteArrayContent(data);
        file.Headers.ContentType = new MediaTypeHeaderValue("application/pdf");
        content.Add(file, "file", fileName);
        return await client.PostAsync("/api/cv", content);
    }

    internal static async Task<string> IdOf(HttpResponseMessage response)
    {
        Assert.Equal(HttpStatusCode.Accepted, response.StatusCode);
        return (await response.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("id").GetString()!;
    }

    internal static async Task<string> WaitForProcessing(HttpClient client, string id)
    {
        for (var attempt = 0; attempt < 120; attempt++)
        {
            var status = (await client.GetFromJsonAsync<JsonElement>($"/api/cv/{id}/status")).GetProperty("status").GetString()!;
            if (status is "Ready" or "NeedsReview" or "Failed") return status;
            await Task.Delay(250);
        }
        throw new TimeoutException($"CV {id} was not processed.");
    }

    internal static async Task<string?> Error(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("error").GetString();

    internal static byte[] Pdf(string marker, int size = 0)
    {
        var text = $"%PDF-1.4\n% {marker}\n";
        return Encoding.UTF8.GetBytes(text.PadRight(Math.Max(size, text.Length), ' '));
    }

    internal static byte[] Docx()
    {
        using var buffer = new MemoryStream();
        using (var archive = new ZipArchive(buffer, ZipArchiveMode.Create, leaveOpen: true))
        {
            foreach (var name in new[] { "[Content_Types].xml", "word/document.xml" })
            {
                using var writer = new StreamWriter(archive.CreateEntry(name).Open());
                writer.Write("<xml/>");
            }
        }
        return buffer.ToArray();
    }

    internal static async Task<long> ScalarAsync(NpgsqlConnection db, string sql)
    {
        await using var command = new NpgsqlCommand(sql, db);
        return Convert.ToInt64(await command.ExecuteScalarAsync());
    }

    /// <summary>Rows in any table of the schema whose text contains the value (case-insensitive).</summary>
    internal static async Task<long> CountInSchemaAsync(NpgsqlConnection db, string schema, string value)
    {
        var tables = new List<string>();
        await using (var list = new NpgsqlCommand(
                         "SELECT table_name FROM information_schema.tables WHERE table_schema = @s AND table_type = 'BASE TABLE'", db))
        {
            list.Parameters.AddWithValue("s", schema);
            await using var reader = await list.ExecuteReaderAsync();
            while (await reader.ReadAsync()) tables.Add(reader.GetString(0));
        }
        long total = 0;
        foreach (var table in tables)
        {
            await using var count = new NpgsqlCommand($"SELECT count(*) FROM \"{schema}\".\"{table}\" t WHERE t::text ILIKE @v", db);
            count.Parameters.AddWithValue("v", $"%{value}%");
            total += (long)(await count.ExecuteScalarAsync())!;
        }
        return total;
    }
}

public class CvIntakeFixture : IAsyncLifetime
{
    public const string FormVersion = "consent-test-v1";
    private readonly PostgreSqlContainer _database = new PostgreSqlBuilder().WithImage("postgres:16")
        .WithTmpfsMount("/var/lib/postgresql/data")
        .WithLabel("ai-cas.phase0-validation", "true")
        .WithDatabase("ai_cas_cv").WithUsername("postgres").WithPassword("integration-validation").Build();
    private CvFactory? _factory;

    public InMemoryCvFileStore Store { get; } = new();
    public InMemoryCvModelStore Models { get; } = new();
    public ConcurrentQueue<string> Logs { get; } = new();
    public IServiceProvider Services => _factory!.Services;

    public static object FormRequest(string version) => new
    {
        version, title = "Phiếu đồng thuận thử nghiệm", retentionMonths = 24,
        bodyVi = "Mục đích: nghiên cứu. Tệp gốc được xóa sau {retention_months} tháng.",
        bodyEn = "Purpose: research. The original file is deleted after {retention_months} months."
    };

    /// <summary>The broker address; by default none is reachable, and never a developer's local queue.</summary>
    protected virtual Task<string> StartQueueAsync() => Task.FromResult("amqp://127.0.0.1:1");

    public async Task InitializeAsync()
    {
        var queue = StartQueueAsync();
        await _database.StartAsync();
        _factory = new CvFactory(_database.GetConnectionString(), await queue, Store, Models, Logs);
        using var admin = await LoginAsync("admin@example.com");
        (await admin.PostAsJsonAsync("/api/admin/cv/consent-forms", FormRequest(FormVersion))).EnsureSuccessStatusCode();
        (await admin.PostAsJsonAsync($"/api/admin/cv/consent-forms/{FormVersion}/publish",
            new { approvedBy = "Integration supervisor" })).EnsureSuccessStatusCode();
    }

    public virtual async Task DisposeAsync()
    {
        if (_factory != null) await _factory.DisposeAsync();
        await _database.DisposeAsync();
    }

    public async Task<NpgsqlConnection> OpenDatabaseAsync()
    {
        var connection = new NpgsqlConnection(_database.GetConnectionString());
        await connection.OpenAsync();
        return connection;
    }

    public async Task<HttpClient> RegisterAsync(string email)
    {
        var client = _factory!.CreateClient();
        Assert.Equal(HttpStatusCode.Created,
            (await client.PostAsJsonAsync("/api/account/register", new { email, password = "Password123!" })).StatusCode);
        await AuthenticateAsync(client, email);
        return client;
    }

    public async Task<HttpClient> LoginAsync(string email)
    {
        var client = _factory!.CreateClient();
        await AuthenticateAsync(client, email);
        return client;
    }

    private static async Task AuthenticateAsync(HttpClient client, string email)
    {
        var response = await client.PostAsync("/connect/token", new FormUrlEncodedContent(new Dictionary<string, string>
        {
            ["grant_type"] = "password", ["client_id"] = "ai-competency-ui", ["username"] = email,
            ["password"] = "Password123!", ["scope"] = "openid profile email roles"
        }));
        response.EnsureSuccessStatusCode();
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();
        client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", body.GetProperty("access_token").GetString());
    }

    private sealed class CvFactory(string connection, string queueUrl, InMemoryCvFileStore store, InMemoryCvModelStore models,
        ConcurrentQueue<string> logs)
        : WebApplicationFactory<Program>
    {
        protected override void ConfigureWebHost(IWebHostBuilder builder)
        {
            builder.UseEnvironment("Development");
            builder.ConfigureAppConfiguration((_, config) => config.AddInMemoryCollection(new Dictionary<string, string?>
            {
                ["ConnectionStrings:Postgres"] = connection, ["Authentication:Issuer"] = "http://localhost:5080/",
                ["Cv:PollSeconds"] = "1", ["Cv:RetryDelaySeconds"] = "1", ["Cv:MaxUploadBytes"] = "65536",
                ["Cv:RetentionSweepMinutes"] = "600", ["Cv:OrphanGraceMinutes"] = "60",
                ["Cv:Annotation:RetryDelaySeconds"] = "1", ["Cv:Annotation:MaxAttempts"] = "2",
                ["Cv:Analysis:QueueUrl"] = queueUrl, ["Cv:Analysis:SweepSeconds"] = "1", ["Cv:Analysis:RetryDelaySeconds"] = "1",
                ["Cv:Analysis:MaxAttempts"] = "2"
            }));
            builder.ConfigureLogging(logging => logging.AddProvider(new CapturingLoggerProvider(logs)));
            builder.ConfigureServices(services =>
            {
                services.RemoveAll<ICvFileStore>();
                services.AddSingleton<ICvFileStore>(store);
                services.RemoveAll<ICvModelStore>();
                services.AddSingleton<ICvModelStore>(models);
                services.AddHttpClient<CvAnalyzerClient>().ConfigurePrimaryHttpMessageHandler(() => new FakeAnalyzerHandler());
                services.AddHttpClient<MlService>().ConfigurePrimaryHttpMessageHandler(() => new FakeAnalyzerHandler());
            });
        }
    }
}

public sealed class InMemoryCvFileStore : ICvFileStore
{
    private readonly ConcurrentDictionary<string, (byte[] Data, DateTimeOffset Modified)> _objects = new();
    public int Count => _objects.Count;

    public Task PutAsync(string key, byte[] data, string contentType, CancellationToken token)
    {
        _objects[key] = (data, DateTimeOffset.UtcNow);
        return Task.CompletedTask;
    }

    public Task<byte[]?> GetAsync(string key, CancellationToken token) =>
        Task.FromResult(_objects.TryGetValue(key, out var item) ? item.Data : null);

    public Task DeleteAsync(string key, CancellationToken token)
    {
        _objects.TryRemove(key, out _);
        return Task.CompletedTask;
    }

    public async IAsyncEnumerable<(string Key, DateTimeOffset? LastModified)> ListAsync([EnumeratorCancellation] CancellationToken token)
    {
        foreach (var (key, item) in _objects) yield return (key, item.Modified);
        await Task.CompletedTask;
    }
}

public sealed class InMemoryCvModelStore : ICvModelStore
{
    public ConcurrentDictionary<string, byte[]> Manifests { get; } = new();

    public Task<IReadOnlyDictionary<string, byte[]>> ManifestsAsync(CancellationToken token) =>
        Task.FromResult<IReadOnlyDictionary<string, byte[]>>(Manifests);
}

/// <summary>Stands in for cv-analyzer. Markers in the uploaded bytes select the outcome.</summary>
internal sealed class FakeAnalyzerHandler : HttpMessageHandler
{
    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        if (request.RequestUri?.AbsolutePath.EndsWith("/annotate") == true)
            return FakeAnnotator.Respond(await request.Content!.ReadFromJsonAsync<JsonElement>(cancellationToken));
        if (request.RequestUri?.AbsolutePath.EndsWith("/analyze") == true)
            return FakeInference.Respond(await request.Content!.ReadFromJsonAsync<JsonElement>(cancellationToken));
        if (request.RequestUri?.AbsolutePath.EndsWith("/preprocess") != true)
            return new HttpResponseMessage(HttpStatusCode.ServiceUnavailable);
        var body = await request.Content!.ReadAsStringAsync(cancellationToken);
        if (body.Contains("UNREADABLE"))
            return Json(HttpStatusCode.UnprocessableEntity, new { error = "pdf_unreadable" });
        var text = "[NAME]\nEmail: [EMAIL]\n\nKINH NGHIỆM\nXây dựng mô hình phân loại văn bản bằng PhoBERT, đạt F1 0.91.";
        if (body.Contains("RESIDUE")) text += "\nLiên hệ kimthoa.nguyen@example.org";
        foreach (var marker in new[] { "LLMDOWN", "ANALYZERDOWN", "BADSPAN" })
            if (body.Contains(marker)) text += "\n" + marker;
        // Offsets count code points, as in Python: the emoji is one, but two UTF-16 units in C#.
        var emoji = body.Contains("EMOJI") ? 1 : 0;
        if (emoji == 1) text = text.Replace("Email", "📧Email");
        var length = text.EnumerateRunes().Count();
        var blocked = body.Contains("BLOCKED");
        var experience = text.IndexOf("KINH", StringComparison.Ordinal) - emoji;
        var result = new
        {
            document = new
            {
                preprocessing_version = "pp-test", text,
                sections = new object[]
                {
                    new { label = "HEADER", heading = "", start = 0, body_start = 0, end = experience, language = "und" },
                    new { label = "EXPERIENCE", heading = "KINH NGHIỆM", start = experience, body_start = experience + 12, end = length, language = "vi" }
                },
                languages = new { primary = "vi", bilingual = false },
                institutions = Array.Empty<object>(),
                quality = new
                {
                    flags = blocked ? new[] { "too_short" } : Array.Empty<string>(),
                    blocking = blocked ? new[] { "too_short" } : Array.Empty<string>(),
                    auto_inference_allowed = !blocked, metrics = new { chars = text.Length }
                },
                extraction = new { format = "pdf", pages = 1, ocr_pages = 0 },
                pii_counts = new { EMAIL = 1, NAME = 1 }
            },
            vault = new
            {
                entities = new object[]
                {
                    new { type = "NAME", token = "[NAME]", start = 0, end = 6, value = "Nguyễn Thị Kim Thoa", detector = "test" },
                    new { type = "EMAIL", token = "[EMAIL]", start = 14 + emoji, end = 21 + emoji, value = "kimthoa.nguyen@example.org", detector = "test" }
                }
            }
        };
        return Json(HttpStatusCode.OK, result);
    }

    private static HttpResponseMessage Json(HttpStatusCode status, object body) =>
        new(status) { Content = JsonContent.Create(body) };
}

internal sealed class CapturingLoggerProvider(ConcurrentQueue<string> lines) : ILoggerProvider
{
    public ILogger CreateLogger(string categoryName) => new Logger(lines);
    public void Dispose() { }

    private sealed class Logger(ConcurrentQueue<string> lines) : ILogger
    {
        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;
        public bool IsEnabled(LogLevel logLevel) => true;
        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception,
            Func<TState, Exception?, string> formatter) =>
            lines.Enqueue(formatter(state, exception) + (exception == null ? "" : " " + exception));
    }
}
