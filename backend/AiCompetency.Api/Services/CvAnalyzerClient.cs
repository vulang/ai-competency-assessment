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

public sealed record CvAnalyzerAnnotation(string Annotator, string Model, string PromptVersion, double Temperature, int? Seed,
    string? EndpointHost, string GuidelineVersion, string FrameworkVersion, List<CvGroupLabel> Labels, int Attempts,
    JsonElement Usage, string? ReplySha256);

public sealed record CvAnalyzerEvidence(int Start, int End, string Section, string? Indicator, string Source);
public sealed record CvAnalyzerGroup(string Group, int Level, string Status, List<string> AbstainReasons, double Confidence,
    List<double>? ThresholdProbabilities, List<CvAnalyzerEvidence> Evidence, List<string> MissingIndicators);
public sealed record CvAnalyzerTierAttempt(string Tier, string? Error, int LatencyMs);
public sealed record CvAnalyzerLlm(bool Sent, string? Model, string? EndpointHost, decimal? CostUsd);
public sealed record CvAnalyzerProfile(string BundleVersion, string BundleSha256, string FrameworkVersion, string PreprocessingVersion,
    string DictionaryVersion, string TierUsed, bool Fallback, List<CvAnalyzerTierAttempt> Attempts, CvAnalyzerLlm Llm,
    List<CvAnalyzerGroup> Groups, int LatencyMs);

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

    /// <summary>
    /// Runs one LLM annotator on de-identified text. Refusals that a retry cannot fix (identifiers in the
    /// text, annotator not configured) throw <see cref="CvAnalyzerRejectedException"/>; LLM outages throw
    /// <see cref="HttpRequestException"/> carrying the analyzer's error code.
    /// </summary>
    public virtual async Task<CvAnalyzerAnnotation> AnnotateAsync(object request, CancellationToken token)
    {
        using var response = await http.PostAsJsonAsync("annotate", request, Json, token);
        if (response.IsSuccessStatusCode)
            return await response.Content.ReadFromJsonAsync<CvAnalyzerAnnotation>(Json, token)
                ?? throw new InvalidOperationException("The analyzer returned an empty response.");
        var code = await ErrorCodeAsync(response, token);
        if (response.StatusCode is HttpStatusCode.UnprocessableEntity or HttpStatusCode.ServiceUnavailable && code != null)
            throw new CvAnalyzerRejectedException(code);
        throw new HttpRequestException(code ?? "analyzer_error", null, response.StatusCode);
    }

    /// <summary>
    /// Infers the seven-group profile of de-identified text. A refusal for this CV throws
    /// <see cref="CvAnalyzerRejectedException"/>; outages, such as a bundle that cannot be loaded, throw
    /// <see cref="HttpRequestException"/> carrying the analyzer's error code.
    /// </summary>
    public virtual async Task<CvAnalyzerProfile> AnalyzeAsync(object request, CancellationToken token)
    {
        using var response = await http.PostAsJsonAsync("analyze", request, Json, token);
        if (response.IsSuccessStatusCode)
            return await response.Content.ReadFromJsonAsync<CvAnalyzerProfile>(Json, token)
                ?? throw new InvalidOperationException("The analyzer returned an empty response.");
        var code = await ErrorCodeAsync(response, token);
        if (response.StatusCode == HttpStatusCode.UnprocessableEntity) throw new CvAnalyzerRejectedException(code ?? "rejected");
        throw new HttpRequestException(code ?? "analyzer_error", null, response.StatusCode);
    }

    private static async Task<string?> ErrorCodeAsync(HttpResponseMessage response, CancellationToken token)
    {
        try
        {
            var body = await response.Content.ReadFromJsonAsync<JsonElement>(Json, token);
            if (body.TryGetProperty("error", out var error) && error.GetString() is { Length: > 0 and <= 64 } text) return text;
        }
        catch (JsonException) { }
        return null;
    }
}
