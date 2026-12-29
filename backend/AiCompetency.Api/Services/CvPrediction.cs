using System.Text.Json;
using AiCompetency.Api.Controllers;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;

namespace AiCompetency.Api.Services;

/// <summary>Creates, publishes and reads competency predictions.</summary>
public sealed class CvPredictionService(ApplicationDbContext app, CvModelRegistry registry, ICvAnalysisQueue queue,
    ILogger<CvPredictionService> logger)
{
    /// <summary>
    /// Adds a queued prediction with the active bundle to the context; the caller saves and then publishes
    /// it. Without one, the error code says why. An unfinished prediction for the CV is replaced.
    /// </summary>
    public async Task<(CvPrediction? Prediction, string? Error)> CreateAsync(CvDocument document, string trigger, CancellationToken token)
    {
        // Job postings (C) describe no person; blocking quality flags refuse automatic inference (thesis §2.5).
        if (document.Status != CvStatus.Ready || !document.AutoInferenceAllowed || document.Source == "C" || document.Text == null)
            return (null, "document_not_ready");
        if (await registry.ActiveAsync(token) is not { } bundle) return (null, "no_active_model");
        await app.CvPredictions
            .Where(p => p.CvId == document.Id && (p.Status == CvPredictionStatus.Queued || p.Status == CvPredictionStatus.Processing))
            .ExecuteUpdateAsync(p => p.SetProperty(x => x.Status, CvPredictionStatus.Failed)
                .SetProperty(x => x.ErrorCode, "superseded").SetProperty(x => x.CompletedAt, DateTimeOffset.UtcNow), token);
        var prediction = new CvPrediction
        {
            Id = Guid.NewGuid(), CvId = document.Id, Trigger = trigger, TextSha256 = CvDataService.Sha256(document.Text),
            ModelVersion = bundle.Version, FrameworkVersion = bundle.FrameworkVersion,
            PreprocessingVersion = document.PreprocessingVersion!
        };
        app.CvPredictions.Add(prediction);
        return (prediction, null);
    }

    /// <summary>Puts a saved prediction on the queue. When the broker is down, the sweep publishes it later.</summary>
    public async Task PublishAsync(CvPrediction prediction, CancellationToken token)
    {
        // Marked first: a worker can finish, or requeue the row for a retry, before the publish call returns.
        await MarkPublishedAsync(prediction.Id, DateTimeOffset.UtcNow, token);
        try
        {
            await queue.PublishAsync(prediction.Id, token);
        }
        catch (Exception ex) when (!token.IsCancellationRequested)
        {
            logger.LogWarning("Prediction {PredictionId} was not published: {Error}", prediction.Id, ex.GetType().Name);
            await MarkPublishedAsync(prediction.Id, null, token);
        }
    }

    private Task<int> MarkPublishedAsync(Guid id, DateTimeOffset? at, CancellationToken token) => app.CvPredictions
        .Where(p => p.Id == id && p.Status == CvPredictionStatus.Queued)
        .ExecuteUpdateAsync(p => p.SetProperty(x => x.PublishedAt, at), token);

    /// <summary>The newest prediction made on the document's current text, or null.</summary>
    public Task<CvPrediction?> CurrentAsync(CvDocument document, CancellationToken token = default)
    {
        var hash = document.Text == null ? "" : CvDataService.Sha256(document.Text);
        return app.CvPredictions.AsNoTracking().Where(p => p.CvId == document.Id && p.TextSha256 == hash)
            .OrderByDescending(p => p.RequestedAt).FirstOrDefaultAsync(token);
    }

    /// <summary>Status of the newest prediction of each document.</summary>
    public async Task<Dictionary<Guid, string>> StatusesAsync(IReadOnlyCollection<Guid> documentIds, CancellationToken token = default) =>
        (await app.CvPredictions.AsNoTracking().Where(p => documentIds.Contains(p.CvId))
            .Select(p => new { p.CvId, p.Status, p.RequestedAt }).ToListAsync(token))
        .GroupBy(p => p.CvId).ToDictionary(g => g.Key, g => g.MaxBy(p => p.RequestedAt)!.Status);

    public static List<CvAnalyzerGroup> Groups(CvPrediction prediction) => prediction.PerGroup == null
        ? []
        : JsonSerializer.Deserialize<List<CvAnalyzerGroup>>(prediction.PerGroup, CvAnnotationRules.Json) ?? [];

    /// <summary>Nearest-rank percentile, or null without values.</summary>
    public static double? Percentile(IReadOnlyCollection<double> values, double p) => values.Count == 0
        ? null
        : values.Order().ElementAt(Math.Max(0, (int)Math.Ceiling(p / 100 * values.Count) - 1));
}

/// <summary>Runs one queued prediction through cv-analyzer and stores the profile (thesis §2.15).</summary>
public sealed class CvPredictionRunner(ApplicationDbContext app, VaultDbContext vault, CvAnalyzerClient analyzer, CvDataService data,
    CvAnnotationService annotation, CvPredictionService predictions, IOptions<CvOptions> options, ILogger<CvPredictionRunner> logger)
{
    private CvAnalysisOptions Options => options.Value.Analysis;

    /// <summary>
    /// Claims and runs a prediction. Messages can arrive twice or after the CV was deleted; only a row
    /// that is still queued is run.
    /// </summary>
    public async Task RunAsync(Guid predictionId, CancellationToken token)
    {
        var prediction = await app.CvPredictions.SingleOrDefaultAsync(p => p.Id == predictionId, token);
        if (prediction?.Status != CvPredictionStatus.Queued) return;
        prediction.Status = CvPredictionStatus.Processing;
        prediction.StartedAt = DateTimeOffset.UtcNow;
        prediction.Attempts++;
        try
        {
            await app.SaveChangesAsync(token);
            await AnalyzeAsync(prediction, token);
        }
        catch (DbUpdateConcurrencyException)
        {
            logger.LogInformation("Prediction {PredictionId} was claimed, replaced or deleted meanwhile", predictionId);
        }
    }

    private async Task AnalyzeAsync(CvPrediction prediction, CancellationToken token)
    {
        var document = await app.CvDocuments.AsNoTracking().SingleOrDefaultAsync(d => d.Id == prediction.CvId, token);
        var bundle = await app.CvModelBundles.AsNoTracking().SingleAsync(b => b.Version == prediction.ModelVersion, token);
        if (document?.Text == null || document.Status != CvStatus.Ready || CvDataService.Sha256(document.Text) != prediction.TextSha256)
        {
            await FailAsync(prediction, "document_changed", token);
            return;
        }
        // The rule that guards LLM annotation of participants' CVs guards Tier 3 too: without verified PII
        // recall for this preprocessing version, the text stays local and a fallback tier answers.
        var allowLlm = annotation.MayAnnotate(document.Status, document.Source, document.PreprocessingVersion,
            await annotation.VerifiedVersionsAsync(token));
        CvAnalyzerProfile result;
        try
        {
            result = await analyzer.AnalyzeAsync(new
            {
                Bundle = new { bundle.Version, Sha256 = bundle.ManifestSha256 },
                Document = new { document.Text, Sections = CvViews.Json(document.Sections), document.PreprocessingVersion },
                AllowLlm = allowLlm
            }, token);
        }
        catch (CvAnalyzerRejectedException rejected)
        {
            await FailAsync(prediction, rejected.Code, token);
            return;
        }
        catch (Exception ex) when ((ex is HttpRequestException or TaskCanceledException) && !token.IsCancellationRequested)
        {
            var code = ex is HttpRequestException { Message: { Length: <= 64 } message } && !message.Contains(' ')
                ? message : "analyzer_unavailable";
            logger.LogWarning("Prediction {PredictionId} failed: {Error}", prediction.Id, code);
            if (prediction.Attempts >= Options.MaxAttempts)
            {
                await FailAsync(prediction, code, token);
                return;
            }
            prediction.Status = CvPredictionStatus.Queued; // StartedAt delays the retry
            prediction.PublishedAt = null;
            prediction.ErrorCode = code;
            await app.SaveChangesAsync(token);
            return;
        }
        var fallbackReason = result.Fallback ? result.Attempts.FirstOrDefault(a => a.Error != null)?.Error ?? "unknown" : null;
        // Sending text to an LLM endpoint is a disclosure of de-identified data: the host is recorded.
        data.Audit(CvActor.System, "analyze", CvPurpose.Inference, document.PseudoId, document.Id,
            $"{bundle.Version}; {result.TierUsed}{(fallbackReason == null ? "" : $" ({fallbackReason})")}; "
            + (result.Llm.Sent ? $"sent to {result.Llm.EndpointHost}" : "local"));
        await vault.SaveChangesAsync(token);
        if (Validate(result, bundle, await FrameworkAsync(bundle.FrameworkVersion, token), document.Text) is { } problem)
        {
            await FailAsync(prediction, problem, token);
            return;
        }
        prediction.Status = CvPredictionStatus.Done;
        prediction.ErrorCode = null;
        prediction.DictionaryVersion = result.DictionaryVersion;
        prediction.TierUsed = result.TierUsed;
        prediction.Fallback = result.Fallback;
        prediction.FallbackReason = fallbackReason;
        prediction.TierAttempts = JsonSerializer.Serialize(result.Attempts, CvAnnotationRules.Json);
        prediction.PerGroup = JsonSerializer.Serialize(result.Groups, CvAnnotationRules.Json);
        prediction.NeedsReview = result.Groups.Any(g => g.Status == CvGroupStatus.NeedsReview);
        prediction.LatencyMs = result.LatencyMs;
        prediction.LlmModel = result.Llm.Sent ? result.Llm.Model : null;
        prediction.LlmCost = result.Llm.CostUsd;
        prediction.CompletedAt = DateTimeOffset.UtcNow;
        await app.SaveChangesAsync(token);
    }

    private async Task<Dictionary<string, HashSet<string>>> FrameworkAsync(string version, CancellationToken token)
    {
        var indicators = await app.CvFrameworkVersions.AsNoTracking().Where(f => f.Version == version)
            .SelectMany(f => f.Groups).SelectMany(g => g.Indicators).Select(i => new { i.GroupCode, i.Code }).ToListAsync(token);
        return indicators.GroupBy(i => i.GroupCode).ToDictionary(g => g.Key, g => g.Select(i => i.Code).ToHashSet(StringComparer.Ordinal));
    }

    /// <summary>Defence in depth: the requested bundle answered, with one coherent result per framework group.</summary>
    public static string? Validate(CvAnalyzerProfile result, CvModelBundle bundle, Dictionary<string, HashSet<string>> framework, string text)
    {
        const string invalid = "invalid_analyzer_output";
        if (result.BundleVersion != bundle.Version || result.BundleSha256 != bundle.ManifestSha256 ||
            result.TierUsed is not ("tier0" or "tier1" or "tier3" or "branch_e") || result.LatencyMs < 0) return invalid;
        if (result.Groups.Count != framework.Count || !result.Groups.Select(g => g.Group).ToHashSet().SetEquals(framework.Keys)) return invalid;
        var length = CvOffsets.Length(text);
        foreach (var group in result.Groups)
        {
            var known = framework[group.Group];
            var status = group.Status switch
            {
                CvGroupStatus.NeedsReview => group.AbstainReasons.Count > 0,
                CvGroupStatus.NoEvidence => group.Level == 0,
                CvGroupStatus.Scored => group.Level > 0 && group.Evidence.Count > 0,
                _ => false
            };
            if (!status || group.Level is < 0 or > 3 || group.Confidence is < 0 or > 1 || !group.MissingIndicators.All(known.Contains) ||
                group.Evidence.Any(e => e.Start < 0 || e.End > length || e.End <= e.Start || (e.Indicator != null && !known.Contains(e.Indicator))))
                return invalid;
        }
        return null;
    }

    private async Task FailAsync(CvPrediction prediction, string code, CancellationToken token)
    {
        prediction.Status = CvPredictionStatus.Failed;
        prediction.ErrorCode = code.Length > 64 ? code[..64] : code;
        prediction.CompletedAt = DateTimeOffset.UtcNow;
        await app.SaveChangesAsync(token);
    }

    /// <summary>
    /// Publishes queued rows that have no message on the queue (broker outage, retry due, lost message) and
    /// requeues rows left in Processing by a stopped worker.
    /// </summary>
    public async Task SweepAsync(CancellationToken token)
    {
        var now = DateTimeOffset.UtcNow;
        var stale = now.AddMinutes(-Options.StaleProcessingMinutes);
        foreach (var stuck in await app.CvPredictions
                     .Where(p => p.Status == CvPredictionStatus.Processing && p.StartedAt < stale).ToListAsync(token))
        {
            var exhausted = stuck.Attempts >= Options.MaxAttempts;
            stuck.Status = exhausted ? CvPredictionStatus.Failed : CvPredictionStatus.Queued;
            stuck.ErrorCode = "analysis_timeout";
            stuck.CompletedAt = exhausted ? now : null;
            stuck.PublishedAt = null;
        }
        try { await app.SaveChangesAsync(token); }
        catch (DbUpdateConcurrencyException) { return; }

        var retryBefore = now.AddSeconds(-Options.RetryDelaySeconds);
        var lostBefore = now.AddMinutes(-Options.RepublishMinutes);
        foreach (var due in await app.CvPredictions.AsNoTracking()
                     .Where(p => p.Status == CvPredictionStatus.Queued &&
                                 ((p.PublishedAt == null && (p.StartedAt == null || p.StartedAt < retryBefore)) || p.PublishedAt < lostBefore))
                     .OrderBy(p => p.RequestedAt).Take(100).ToListAsync(token))
            await predictions.PublishAsync(due, token);
    }
}

/// <summary>Outcome of one group: abstention is a result of its own, never a low level (thesis §2.11).</summary>
public static class CvGroupStatus
{
    public const string Scored = "SCORED";
    public const string NoEvidence = "NO_EVIDENCE";
    public const string NeedsReview = "NEEDS_REVIEW";
}

/// <summary>Consumes the analysis queue and sweeps for rows without a message.</summary>
public sealed class CvAnalysisWorker(ICvAnalysisQueue queue, IServiceScopeFactory scopes, IOptions<CvOptions> options,
    ILogger<CvAnalysisWorker> logger) : BackgroundService
{
    protected override Task ExecuteAsync(CancellationToken stoppingToken) => Task.WhenAll(
        Task.Run(() => RepeatAsync("consumer", token => queue.ConsumeAsync(HandleAsync, token), stoppingToken), stoppingToken),
        Task.Run(() => RepeatAsync("sweep", token => WithRunnerAsync(r => r.SweepAsync(token)), stoppingToken), stoppingToken));

    private async Task RepeatAsync(string name, Func<CancellationToken, Task> work, CancellationToken token)
    {
        while (!token.IsCancellationRequested)
        {
            try
            {
                await work(token);
            }
            catch (OperationCanceledException) when (token.IsCancellationRequested) { return; }
            catch (Exception ex) { logger.LogWarning("CV analysis {Loop} stopped: {Error}", name, ex.GetType().Name); }
            try { await Task.Delay(TimeSpan.FromSeconds(options.Value.Analysis.SweepSeconds), token); }
            catch (OperationCanceledException) { return; }
        }
    }

    private async Task HandleAsync(Guid predictionId, CancellationToken token)
    {
        try
        {
            await WithRunnerAsync(r => r.RunAsync(predictionId, token));
        }
        catch (Exception ex) when (!token.IsCancellationRequested)
        {
            logger.LogError("Prediction {PredictionId} could not be run: {Error}", predictionId, ex.GetType().Name);
        }
    }

    private async Task WithRunnerAsync(Func<CvPredictionRunner, Task> action)
    {
        await using var scope = scopes.CreateAsyncScope();
        await action(scope.ServiceProvider.GetRequiredService<CvPredictionRunner>());
    }
}
