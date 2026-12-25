using System.Text.Json;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using AiCompetency.Api.Services;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using OpenIddict.Validation.AspNetCore;

namespace AiCompetency.Api.Controllers;

public sealed record CvFeedbackRequest(string Group, int Level, string? Note);

/// <summary>
/// The model registry and the predictions made with it (thesis §2.15). As for CV content, reading
/// predictions needs a stated purpose and is audited.
/// </summary>
[ApiController]
[Route("api/admin/cv")]
[Authorize(AuthenticationSchemes = OpenIddictValidationAspNetCoreDefaults.AuthenticationScheme, Roles = "Admin")]
public sealed class CvPredictionAdminController(ApplicationDbContext app, VaultDbContext vault, CvDataService data,
    CvModelRegistry registry, CvPredictionService predictions, ILogger<CvPredictionAdminController> logger) : ControllerBase
{
    private string UserId => CurrentUser.GetRequiredId(User);
    private CvActor Actor => CvActor.Admin(UserId);

    private static IActionResult? CheckPurpose(string? purpose) => CvPurpose.StaffReads.Contains(purpose)
        ? null
        : new BadRequestObjectResult(new { error = "purpose_required", allowed = CvPurpose.StaffReads });

    [HttpGet("models")]
    public async Task<IActionResult> Models(CancellationToken token)
    {
        var bundles = await app.CvModelBundles.AsNoTracking().OrderByDescending(b => b.RegisteredAt).ToListAsync(token);
        var used = await app.CvPredictions.GroupBy(p => p.ModelVersion).Select(g => new { g.Key, Count = g.Count() })
            .ToDictionaryAsync(g => g.Key, g => g.Count, token);
        return Ok(bundles.Select(b => new
        {
            b.Version, b.ManifestSha256, b.FrameworkVersion, b.PreprocessingVersion, b.DictionaryVersion, b.IsActive, b.RegisteredAt,
            b.ActivatedAt, Predictions = used.GetValueOrDefault(b.Version), Manifest = CvViews.Json(b.Manifest)
        }));
    }

    /// <summary>Registers bundles that were published to the model bucket.</summary>
    [HttpPost("models/sync")]
    public async Task<IActionResult> SyncModels(CancellationToken token)
    {
        CvModelSyncResult result;
        try
        {
            result = await registry.SyncAsync(token);
        }
        catch (Exception ex) when (ex is not (OperationCanceledException or DbUpdateException))
        {
            logger.LogError("Model bucket could not be read: {Error}", ex.GetType().Name);
            return StatusCode(StatusCodes.Status503ServiceUnavailable, new { error = "model_store_unavailable" });
        }
        data.Audit(Actor, "model_sync", CvPurpose.DataManagement, detail: $"registered: {string.Join(", ", result.Registered)}");
        await vault.SaveChangesAsync(token);
        return Ok(result);
    }

    /// <summary>Makes a version active for new analyses; activating an earlier version is a rollback.</summary>
    [HttpPost("models/{version}/activate")]
    public async Task<IActionResult> ActivateModel(string version, CancellationToken token)
    {
        var previous = await registry.ActiveAsync(token);
        var error = await registry.ActivateAsync(version, token);
        if (error == "unknown_version") return NotFound(new { error });
        if (error != null) return Conflict(new { error });
        data.Audit(Actor, "model_activate", CvPurpose.DataManagement, detail: $"{previous?.Version ?? "none"} -> {version}");
        await vault.SaveChangesAsync(token);
        return Ok(new { Version = version, Previous = previous?.Version });
    }

    /// <summary>Queues an analysis with the active bundle, also for a CV that was analysed before.</summary>
    [HttpPost("documents/{id:guid}/analyze")]
    public async Task<IActionResult> Analyze(Guid id, CancellationToken token)
    {
        var document = await app.CvDocuments.SingleOrDefaultAsync(d => d.Id == id, token);
        if (document == null) return NotFound();
        var (prediction, error) = await predictions.CreateAsync(document, CvPredictionTrigger.Admin, token);
        if (prediction == null) return Conflict(new { error });
        await app.SaveChangesAsync(token);
        data.Audit(Actor, "request_analysis", CvPurpose.DataManagement, document.PseudoId, document.Id, prediction.ModelVersion);
        await vault.SaveChangesAsync(token);
        await predictions.PublishAsync(prediction, token);
        return Accepted($"/api/admin/cv/predictions/{prediction.Id}", new { prediction.Id, prediction.Status });
    }

    /// <summary>Operating figures (thesis §3.11): CVs that could not be read, latency percentiles, fallback, abstention and LLM cost.</summary>
    [HttpGet("predictions/summary")]
    public async Task<IActionResult> Summary(CancellationToken token)
    {
        var rows = await app.CvPredictions.AsNoTracking().Select(p => new
        {
            p.Status, p.TierUsed, p.FallbackReason, p.Fallback, p.NeedsReview, p.LatencyMs, p.LlmCost, p.RequestedAt, p.CompletedAt
        }).ToListAsync(token);
        var processed = await app.CvDocuments.AsNoTracking().Where(d => d.Status != CvStatus.Pending && d.Status != CvStatus.Processing)
            .GroupBy(d => new { d.Status, d.ErrorCode }).Select(g => new { g.Key.Status, g.Key.ErrorCode, Count = g.Count() }).ToListAsync(token);
        var (cvs, failed) = (processed.Sum(d => d.Count), processed.Where(d => d.Status == CvStatus.Failed).ToList());
        var done = rows.Where(r => r.Status == CvPredictionStatus.Done).ToList();
        var latency = done.Select(r => (double)r.LatencyMs!.Value).ToList();
        var total = done.Select(r => (r.CompletedAt!.Value - r.RequestedAt).TotalMilliseconds).ToList();
        return Ok(new
        {
            Preprocessing = new
            {
                Processed = cvs, Failed = failed.Sum(d => d.Count), FailureRate = cvs == 0 ? (double?)null : (double)failed.Sum(d => d.Count) / cvs,
                Errors = failed.GroupBy(d => d.ErrorCode ?? "unknown").ToDictionary(g => g.Key, g => g.Sum(d => d.Count))
            },
            Total = rows.Count,
            ByStatus = rows.GroupBy(r => r.Status).ToDictionary(g => g.Key, g => g.Count()),
            ByTier = done.GroupBy(r => r.TierUsed!).ToDictionary(g => g.Key, g => g.Count()),
            FallbackReasons = done.Where(r => r.Fallback).GroupBy(r => r.FallbackReason!).ToDictionary(g => g.Key, g => g.Count()),
            FallbackRate = done.Count == 0 ? (double?)null : (double)done.Count(r => r.Fallback) / done.Count,
            NeedsReviewRate = done.Count == 0 ? (double?)null : (double)done.Count(r => r.NeedsReview) / done.Count,
            AnalysisMs = new { P50 = CvPredictionService.Percentile(latency, 50), P95 = CvPredictionService.Percentile(latency, 95) },
            RequestToResultMs = new { P50 = CvPredictionService.Percentile(total, 50), P95 = CvPredictionService.Percentile(total, 95) },
            LlmCostUsd = rows.Sum(r => r.LlmCost ?? 0)
        });
    }

    [HttpGet("predictions")]
    public async Task<IActionResult> Predictions(string? purpose, string? status, string? tier, bool? needsReview, CancellationToken token,
        int take = 200)
    {
        if (CheckPurpose(purpose) is { } invalid) return invalid;
        var query = app.CvPredictions.AsNoTracking();
        if (!string.IsNullOrEmpty(status)) query = query.Where(p => p.Status == status);
        if (!string.IsNullOrEmpty(tier)) query = query.Where(p => p.TierUsed == tier);
        if (needsReview != null) query = query.Where(p => p.Status == CvPredictionStatus.Done && p.NeedsReview == needsReview);
        var rows = await query.OrderByDescending(p => p.RequestedAt).Take(Math.Clamp(take, 1, 1000))
            .Join(app.CvDocuments, p => p.CvId, d => d.Id, (p, d) => new
            {
                p.Id, p.CvId, d.PseudoId, d.Source, p.Status, p.Trigger, p.ModelVersion, p.TierUsed, p.Fallback, p.FallbackReason,
                p.NeedsReview, p.LatencyMs, p.LlmCost, p.ErrorCode, p.RequestedAt, p.CompletedAt,
                Feedback = app.CvPredictionFeedback.Count(f => f.PredictionId == p.Id)
            }).OrderByDescending(p => p.RequestedAt).ToListAsync(token);
        data.Audit(Actor, "list_predictions", purpose!, detail: $"{rows.Count} predictions");
        await vault.SaveChangesAsync(token);
        return Ok(rows);
    }

    [HttpGet("predictions/{id:guid}")]
    public async Task<IActionResult> Prediction(Guid id, string? purpose, CancellationToken token)
    {
        if (CheckPurpose(purpose) is { } invalid) return invalid;
        var prediction = await app.CvPredictions.AsNoTracking().SingleOrDefaultAsync(p => p.Id == id, token);
        if (prediction == null) return NotFound();
        var document = await app.CvDocuments.AsNoTracking().SingleAsync(d => d.Id == prediction.CvId, token);
        var feedback = await app.CvPredictionFeedback.AsNoTracking().Where(f => f.PredictionId == id).ToListAsync(token);
        data.Audit(Actor, "read_prediction", purpose!, document.PseudoId, document.Id);
        await vault.SaveChangesAsync(token);
        var textCurrent = document.Text != null && CvDataService.Sha256(document.Text) == prediction.TextSha256;
        return Ok(new
        {
            prediction.Id, prediction.CvId, document.PseudoId, document.Source, prediction.Status, prediction.Trigger, prediction.ModelVersion,
            prediction.DictionaryVersion, prediction.PreprocessingVersion, prediction.FrameworkVersion, prediction.TierUsed,
            prediction.Fallback, prediction.FallbackReason, TierAttempts = TierAttempts(prediction), prediction.NeedsReview,
            prediction.LatencyMs, prediction.LlmModel, prediction.LlmCost, prediction.Attempts, prediction.ErrorCode,
            prediction.RequestedAt, prediction.StartedAt, prediction.CompletedAt,
            Text = textCurrent ? document.Text : null, Sections = textCurrent ? CvViews.Json(document.Sections) : null,
            Groups = CvProfileViews.Groups(prediction, await CvProfileViews.FrameworkAsync(app, prediction.FrameworkVersion, token), forStaff: true),
            Feedback = feedback.Select(f => new { Group = f.GroupCode, f.Level, f.Note, f.UpdatedAt })
        });
    }

    private static List<CvAnalyzerTierAttempt>? TierAttempts(CvPrediction prediction) => prediction.TierAttempts == null
        ? null : JsonSerializer.Deserialize<List<CvAnalyzerTierAttempt>>(prediction.TierAttempts, CvAnnotationRules.Json);

    /// <summary>Records a corrected level for one group, for later active learning. The prediction is unchanged.</summary>
    [HttpPut("predictions/{id:guid}/feedback")]
    public async Task<IActionResult> Feedback(Guid id, CvFeedbackRequest request, CancellationToken token)
    {
        var prediction = await app.CvPredictions.AsNoTracking().SingleOrDefaultAsync(p => p.Id == id, token);
        if (prediction == null) return NotFound();
        if (prediction.Status != CvPredictionStatus.Done) return Conflict(new { error = "prediction_not_done" });
        if (request.Level is < 0 or > 3 || request.Note is { Length: > 1000 } ||
            CvPredictionService.Groups(prediction).All(g => g.Group != request.Group)) return BadRequest(new { error = "invalid_feedback" });
        var feedback = await app.CvPredictionFeedback.SingleOrDefaultAsync(f => f.PredictionId == id && f.GroupCode == request.Group, token);
        if (feedback == null)
        {
            feedback = new CvPredictionFeedback { PredictionId = id, GroupCode = request.Group };
            app.CvPredictionFeedback.Add(feedback);
        }
        feedback.Level = request.Level;
        feedback.Note = string.IsNullOrWhiteSpace(request.Note) ? null : request.Note.Trim();
        feedback.ReviewerId = UserId;
        feedback.UpdatedAt = DateTimeOffset.UtcNow;
        await app.SaveChangesAsync(token);
        data.Audit(Actor, "prediction_feedback", CvPurpose.QualityReview, documentId: prediction.CvId, detail: $"{request.Group} {request.Level}");
        await vault.SaveChangesAsync(token);
        return Ok(new { Group = feedback.GroupCode, feedback.Level, feedback.Note, feedback.UpdatedAt });
    }
}

/// <summary>The seven groups of a prediction with framework names and indicator texts.</summary>
internal static class CvProfileViews
{
    public static async Task<CvFrameworkVersion> FrameworkAsync(ApplicationDbContext app, string version, CancellationToken token) =>
        await app.CvFrameworkVersions.AsNoTracking().Include(v => v.Groups).ThenInclude(g => g.Indicators)
            .SingleAsync(v => v.Version == version, token);

    /// <summary>
    /// A group that abstained has no level for the participant, so that an uncertain guess is not read as
    /// a result. Staff also see the withheld level, the confidence and the reasons.
    /// </summary>
    public static List<object> Groups(CvPrediction prediction, CvFrameworkVersion framework, bool forStaff)
    {
        var results = CvPredictionService.Groups(prediction).ToDictionary(g => g.Group);
        return framework.Groups.OrderBy(g => g.Order).Where(g => results.ContainsKey(g.Code)).Select(group =>
        {
            var result = results[group.Code];
            var indicators = group.Indicators.ToDictionary(i => i.Code);
            object? Indicator(string? code) => code != null && indicators.TryGetValue(code, out var i)
                ? new { i.Code, i.Level, i.TextVi, i.TextEn } : null;
            return (object)new
            {
                group.Code, group.NameVi, group.NameEn, result.Status,
                Level = result.Status == CvGroupStatus.NeedsReview ? (int?)null : result.Level,
                Evidence = result.Evidence.Select(e => new { e.Start, e.End, e.Section, e.Source, Indicator = Indicator(e.Indicator) }),
                MissingIndicators = result.MissingIndicators.Select(Indicator),
                Details = forStaff
                    ? new { PredictedLevel = result.Level, result.Confidence, result.AbstainReasons, result.ThresholdProbabilities }
                    : null
            };
        }).ToList();
    }
}
