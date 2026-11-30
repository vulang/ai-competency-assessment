using System.Net;
using System.Net.Http.Headers;
using System.Text.Json;

namespace AiCompetency.Api.Services;

// Response of the Python cv-analyzer service; names map through the snake_case policy.
public sealed record CvAnalyzerEntity(string Type, string Token, int Start, int End, string Value, string Detector);
public sealed record CvAnalyzerQuality(List<string> Flags, List<string> Blocking, bool AutoInferenceAllowed, JsonElement Metrics);
public sealed record CvAnalyzerDocument(string PreprocessingVersion, string Text, JsonElement Sections, JsonElement Languages,
    JsonElement Institutions, CvAnalyzerQuality Quality, JsonElement Extraction, JsonElement PiiCounts);
public sealed record CvAnalyzerVault(List<CvAnalyzerEntity> Entities);
public sealed record CvAnalyzerResult(CvAnalyzerDocument Document, CvAnalyzerVault Vault);

/// <summary>The analyzer refused the file (unsupported, unreadable or too large); retrying will not help.</summary>
public sealed class CvAnalyzerRejectedException(string code) : Exception(code)
{
    public string Code { get; } = code;
}

/// <summary>Client for the stateless cv-analyzer service (preprocessing and de-identification).</summary>
public class CvAnalyzerClient(HttpClient http)
{
    private static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = true,
    };

    public virtual async Task<CvAnalyzerResult> PreprocessAsync(byte[] data, CancellationToken token)
    {
        using var content = new MultipartFormDataContent();
        var file = new ByteArrayContent(data);
        file.Headers.ContentType = new MediaTypeHeaderValue("application/octet-stream");
        content.Add(file, "file", "upload"); // the original file name stays in the vault
        using var response = await http.PostAsync("preprocess", content, token);
        if (response.StatusCode is HttpStatusCode.UnsupportedMediaType or HttpStatusCode.UnprocessableEntity
            or HttpStatusCode.RequestEntityTooLarge)
        {
            var code = "rejected";
            try
            {
                var body = await response.Content.ReadFromJsonAsync<JsonElement>(Json, token);
                if (body.TryGetProperty("error", out var error) && error.GetString() is { Length: > 0 and <= 64 } text) code = text;
            }
            catch (JsonException) { }
            throw new CvAnalyzerRejectedException(code);
        }
        response.EnsureSuccessStatusCode();
        return await response.Content.ReadFromJsonAsync<CvAnalyzerResult>(Json, token)
            ?? throw new InvalidOperationException("The analyzer returned an empty response.");
    }
}
