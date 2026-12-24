using System.Text.Json;
using System.Threading.Channels;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;

namespace AiCompetency.Api.Services;

/// <summary>Wakes a background worker after new work is queued; workers also poll, so a lost signal only delays.</summary>
public abstract class CvWorkSignal
{
    private readonly Channel<bool> _channel = Channel.CreateBounded<bool>(
        new BoundedChannelOptions(1) { FullMode = BoundedChannelFullMode.DropWrite });

    public void Notify() => _channel.Writer.TryWrite(true);

    public async Task WaitAsync(TimeSpan timeout, CancellationToken token)
    {
        using var wait = CancellationTokenSource.CreateLinkedTokenSource(token);
        wait.CancelAfter(timeout);
        try { await _channel.Reader.ReadAsync(wait.Token); }
        catch (OperationCanceledException) when (!token.IsCancellationRequested) { }
    }
}

/// <summary>Wakes the processing worker after an upload.</summary>
public sealed class CvProcessingSignal : CvWorkSignal;

/// <summary>
/// Sends pending uploads to the cv-analyzer and stores the result: replaced values in the vault, the
/// de-identified document in the analysis schema. Pending rows in the database are the queue, so work
/// survives restarts; a document stuck in Processing is retried after a timeout.
/// </summary>
public sealed class CvProcessor(ApplicationDbContext app, VaultDbContext vault, ICvFileStore files,
    CvAnalyzerClient analyzer, CvDataService data, CvPredictionService predictions, IOptions<CvOptions> options,
    ILogger<CvProcessor> logger)
{
    private CvOptions Options => options.Value;

    /// <summary>Processes one pending document; false when none is waiting.</summary>
    public async Task<bool> ProcessNextAsync(CancellationToken token)
    {
        var now = DateTimeOffset.UtcNow;
        var stale = now.AddMinutes(-Options.StaleProcessingMinutes);
        foreach (var stuck in await app.CvDocuments
                     .Where(d => d.Status == CvStatus.Processing && d.ProcessingStartedAt < stale).ToListAsync(token))
        {
            stuck.Status = stuck.Attempts >= Options.MaxAttempts ? CvStatus.Failed : CvStatus.Pending;
            stuck.ErrorCode = stuck.Status == CvStatus.Failed ? "processing_timeout" : null;
        }
        try { await app.SaveChangesAsync(token); }
        catch (DbUpdateConcurrencyException) { return true; }

        var retryBefore = now.AddSeconds(-Options.RetryDelaySeconds);
        var document = await app.CvDocuments
            .Where(d => d.Status == CvStatus.Pending && (d.ProcessingStartedAt == null || d.ProcessingStartedAt < retryBefore))
            .OrderBy(d => d.CreatedAt).FirstOrDefaultAsync(token);
        if (document == null) return false;
        document.Status = CvStatus.Processing;
        document.ProcessingStartedAt = now;
        document.Attempts++;
        try { await app.SaveChangesAsync(token); }
        catch (DbUpdateConcurrencyException) { return true; } // claimed or deleted meanwhile
        await ProcessAsync(document, token);
        return true;
    }

    private async Task ProcessAsync(CvDocument document, CancellationToken token)
    {
        var file = await vault.CvFiles.AsNoTracking().SingleOrDefaultAsync(f => f.DocumentId == document.Id, token);
        var bytes = file == null ? null : await files.GetAsync(file.ObjectKey, token);
        if (bytes == null)
        {
            await FailAsync(document, "original_missing", token);
            return;
        }
        CvAnalyzerResult result;
        try
        {
            result = await analyzer.PreprocessAsync(bytes, token);
        }
        catch (CvAnalyzerRejectedException rejected)
        {
            await FailAsync(document, rejected.Code, token);
            return;
        }
        catch (Exception ex) when ((ex is HttpRequestException or TaskCanceledException) && !token.IsCancellationRequested)
        {
            // Exception messages are not logged: they may echo request content.
            logger.LogWarning("CV analyzer unavailable for document {DocumentId}: {Error}", document.Id, ex.GetType().Name);
            if (document.Attempts >= Options.MaxAttempts)
            {
                await FailAsync(document, "analyzer_unavailable", token);
                return;
            }
            document.Status = CvStatus.Pending; // ProcessingStartedAt delays the retry
            await app.SaveChangesAsync(token);
            return;
        }
        var problem = Validate(result);
        if (problem != null)
        {
            await FailAsync(document, problem, token);
            return;
        }

        await vault.CvPiiEntities.Where(e => e.DocumentId == document.Id).ExecuteDeleteAsync(token);
        vault.CvPiiEntities.AddRange(result.Vault.Entities.Select(e => new CvPiiEntity
        {
            DocumentId = document.Id, EntityType = e.Type, Token = e.Token, StartOffset = e.Start, EndOffset = e.End,
            Value = e.Value, Detector = e.Detector
        }));
        var output = result.Document;
        var status = output.Quality.AutoInferenceAllowed ? CvStatus.Ready : CvStatus.NeedsReview;
        data.Audit(CvActor.System, "preprocess", CvPurpose.Preprocessing, document.PseudoId, document.Id,
            $"{output.PreprocessingVersion}; {status}");
        await vault.SaveChangesAsync(token);

        document.PreprocessingVersion = output.PreprocessingVersion;
        document.Text = output.Text;
        document.Sections = output.Sections.GetRawText();
        document.QualityFlags = JsonSerializer.Serialize(output.Quality.Flags);
        document.AutoInferenceAllowed = output.Quality.AutoInferenceAllowed;
        document.QualityMetrics = output.Quality.Metrics.GetRawText();
        document.Languages = output.Languages.GetRawText();
        document.Institutions = output.Institutions.GetRawText();
        document.Extraction = output.Extraction.GetRawText();
        document.PiiCounts = output.PiiCounts.GetRawText();
        document.ErrorCode = null;
        document.Status = status;
        document.ProcessedAt = DateTimeOffset.UtcNow;
        // Only participants' uploads are analysed automatically; staff request it for imported CVs.
        var (prediction, _) = document.Source == "A"
            ? await predictions.CreateAsync(document, CvPredictionTrigger.Upload, token)
            : (null, null);
        await app.SaveChangesAsync(token);
        if (prediction != null) await predictions.PublishAsync(prediction, token);
    }

    /// <summary>
    /// Defence in depth before anything reaches the analysis schema: every token must sit where the
    /// analyzer says, and no replaced value may still occur in the de-identified text.
    /// </summary>
    public static string? Validate(CvAnalyzerResult result)
    {
        var text = result.Document.Text ?? "";
        if (string.IsNullOrEmpty(result.Document.PreprocessingVersion)) return "invalid_analyzer_output";
        foreach (var entity in result.Vault.Entities)
        {
            if (!VaultDbContext.EntityTypes.Contains(entity.Type) || CvOffsets.Slice(text, entity.Start, entity.End) != entity.Token)
                return "invalid_analyzer_output";
            // Place names in an address legitimately recur (a city in a school's name); identifiers must not.
            var value = entity.Value.Trim();
            var identifying = entity.Type is "EMAIL" or "PHONE" or "URL" or "ID_NUMBER"
                || (entity.Type == "NAME" && value.Contains(' '));
            if (identifying && value.Length >= 6 && text.Contains(value, StringComparison.OrdinalIgnoreCase)) return "pii_residue";
        }
        return null;
    }

    private async Task FailAsync(CvDocument document, string code, CancellationToken token)
    {
        document.Status = CvStatus.Failed;
        document.ErrorCode = code.Length > 64 ? code[..64] : code;
        document.ProcessedAt = DateTimeOffset.UtcNow;
        data.Audit(CvActor.System, "preprocess_failed", CvPurpose.Preprocessing, document.PseudoId, document.Id, document.ErrorCode);
        await vault.SaveChangesAsync(token);
        await app.SaveChangesAsync(token);
    }
}

public sealed class CvProcessingWorker(CvProcessingSignal signal, IServiceScopeFactory scopes, IOptions<CvOptions> options,
    ILogger<CvProcessingWorker> logger) : BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                while (!stoppingToken.IsCancellationRequested)
                {
                    await using var scope = scopes.CreateAsyncScope();
                    if (!await scope.ServiceProvider.GetRequiredService<CvProcessor>().ProcessNextAsync(stoppingToken)) break;
                }
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested) { break; }
            catch (Exception ex) { logger.LogError("CV processing failed: {Error}", ex.GetType().Name); }
            await signal.WaitAsync(TimeSpan.FromSeconds(options.Value.PollSeconds), stoppingToken);
        }
    }
}

/// <summary>Applies the retention period and cleans up failed uploads.</summary>
public sealed class CvRetentionWorker(IServiceScopeFactory scopes, IOptions<CvOptions> options,
    ILogger<CvRetentionWorker> logger) : BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromMinutes(options.Value.RetentionSweepMinutes));
        do
        {
            try
            {
                await using var scope = scopes.CreateAsyncScope();
                var data = scope.ServiceProvider.GetRequiredService<CvDataService>();
                var purged = await data.PurgeDueAsync(stoppingToken);
                var swept = await data.SweepOrphansAsync(stoppingToken);
                if (purged + swept > 0)
                    logger.LogInformation("CV retention: purged {Purged} originals, removed {Swept} orphans", purged, swept);
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested) { break; }
            catch (Exception ex) { logger.LogError("CV retention sweep failed: {Error}", ex.GetType().Name); }
        } while (await timer.WaitForNextTickAsync(stoppingToken));
    }
}
