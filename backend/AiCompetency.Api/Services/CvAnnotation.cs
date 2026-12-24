using System.Text.Json;
using AiCompetency.Api.Controllers;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;

namespace AiCompetency.Api.Services;

/// <summary>Wakes the annotation worker after a run is requested.</summary>
public sealed class CvAnnotationSignal : CvWorkSignal;

/// <summary>A document with its current annotations, adjudications and the resulting gold labels.</summary>
public sealed record CvAnnotationState(CvDocument Document, CvAnnotation? A, CvAnnotation? B, List<CvAdjudication> Adjudications,
    bool ReviewRequested, List<CvGroupResolution> Groups, string State)
{
    public bool HumanReviewed => Groups.All(g => g.Resolution == CvAnnotationRules.Adjudicated);
}

/// <summary>
/// Annotation state across documents. Annotations and adjudications count only for the document's
/// current preprocessing version and the active framework, so reprocessing a CV or publishing a new
/// framework puts it back in the queue instead of mixing labels made on different text or rubrics.
/// </summary>
public sealed class CvAnnotationService(ApplicationDbContext app, IOptions<CvOptions> options)
{
    /// <summary>C (job postings) is never labelled (thesis §2.4.1).</summary>
    public static readonly string[] LabelledSources = ["A", "B", "D"];
    private CvAnnotationOptions Options => options.Value.Annotation;

    public Task<CvFrameworkVersion?> ActiveFrameworkAsync(CancellationToken token = default) => app.CvFrameworkVersions
        .AsNoTracking().AsSplitQuery()
        .Include(v => v.Groups).ThenInclude(g => g.Indicators)
        .Include(v => v.Groups).ThenInclude(g => g.RubricRules)
        .SingleOrDefaultAsync(v => v.IsActive, token);

    /// <summary>The framework as cv-analyzer expects it (snake_case through the client's naming policy).</summary>
    public static object FrameworkPayload(CvFrameworkVersion framework) => new
    {
        framework.Version,
        Groups = framework.Groups.OrderBy(g => g.Order).Select(g => new
        {
            g.Code, g.NameVi, g.NameEn,
            Indicators = g.Indicators.OrderBy(i => i.Level).ThenBy(i => i.Code)
                .Select(i => new { i.Code, i.Level, i.TextVi, i.TextEn }),
            Rubric = g.RubricRules.OrderBy(r => r.Level)
                .Select(r => new { r.Level, r.AcceptedEvidence, r.InsufficientEvidence, r.Example })
        })
    };

    public static List<string> GroupCodes(CvFrameworkVersion framework) =>
        framework.Groups.OrderBy(g => g.Order).Select(g => g.Code).ToList();

    /// <summary>Whether a document may be sent to an LLM annotator now.</summary>
    public bool MayAnnotate(string status, string source, string? preprocessingVersion, ISet<string> verifiedVersions) =>
        status == CvStatus.Ready && LabelledSources.Contains(source) &&
        (source != "A" || !Options.RequirePiiVerification ||
         (preprocessingVersion != null && verifiedVersions.Contains(preprocessingVersion)));

    public async Task<HashSet<string>> VerifiedVersionsAsync(CancellationToken token = default) =>
        (await app.CvPiiVerifications.Where(v => v.Passed).Select(v => v.PreprocessingVersion).Distinct().ToListAsync(token))
        .ToHashSet(StringComparer.Ordinal);

    /// <summary>Queues annotators for Ready documents; with rerun=false, documents already annotated are skipped.</summary>
    public async Task<(int Queued, int AlreadyAnnotated, int AwaitingPiiVerification, int NotEligible)> RequestAsync(
        IReadOnlyCollection<Guid>? documentIds, IReadOnlyCollection<string> sources, bool rerun, string actorId,
        CvFrameworkVersion framework, CancellationToken token)
    {
        var query = app.CvDocuments.AsNoTracking();
        query = documentIds is { Count: > 0 }
            ? query.Where(d => documentIds.Contains(d.Id))
            : query.Where(d => sources.Contains(d.Source));
        var documents = await query.Select(d => new { d.Id, d.Source, d.Status, d.PreprocessingVersion }).ToListAsync(token);
        var verified = await VerifiedVersionsAsync(token);
        var ids = documents.Select(d => d.Id).ToList();
        var current = (await app.CvAnnotations.AsNoTracking()
                .Where(a => ids.Contains(a.DocumentId) && a.FrameworkVersion == framework.Version &&
                            a.GuidelineVersion == CvAnnotationRules.GuidelineVersion)
                .Select(a => new { a.DocumentId, a.AnnotatorId, a.PreprocessingVersion }).ToListAsync(token))
            .Select(a => (a.DocumentId, a.AnnotatorId, a.PreprocessingVersion)).ToHashSet();
        var tasks = await app.CvAnnotationTasks.Where(t => ids.Contains(t.DocumentId)).ToListAsync(token);
        int queued = 0, annotated = 0, awaiting = 0, ineligible = 0;
        var now = DateTimeOffset.UtcNow;
        foreach (var document in documents)
        {
            if (document.Status != CvStatus.Ready || !LabelledSources.Contains(document.Source))
            {
                ineligible++;
                continue;
            }
            if (!MayAnnotate(document.Status, document.Source, document.PreprocessingVersion, verified))
            {
                awaiting++;
                continue;
            }
            var any = false;
            foreach (var annotator in CvAnnotationRules.Annotators)
            {
                var done = current.Contains((document.Id, CvAnnotationRules.AnnotatorId(annotator), document.PreprocessingVersion!));
                var task = tasks.SingleOrDefault(t => t.DocumentId == document.Id && t.Annotator == annotator);
                if ((done && !rerun) || task?.Status is CvAnnotationTaskStatus.Pending or CvAnnotationTaskStatus.Processing) continue;
                if (task == null)
                {
                    task = new CvAnnotationTask { DocumentId = document.Id, Annotator = annotator };
                    app.CvAnnotationTasks.Add(task);
                }
                task.Status = CvAnnotationTaskStatus.Pending;
                task.Attempts = 0;
                task.ErrorCode = null;
                task.StartedAt = null;
                task.CompletedAt = null;
                task.RequestedAt = now;
                task.RequestedBy = actorId;
                any = true;
            }
            if (any) queued++;
            else annotated++;
        }
        await app.SaveChangesAsync(token);
        return (queued, annotated, awaiting, ineligible);
    }

    /// <summary>Annotation state of the given documents; Text is loaded only when asked for.</summary>
    public async Task<List<CvAnnotationState>> StatesAsync(IQueryable<CvDocument> documents, CvFrameworkVersion framework,
        bool withText, CancellationToken token)
    {
        var rows = withText
            ? await documents.AsNoTracking().ToListAsync(token)
            : await documents.AsNoTracking().Select(d => new CvDocument
            {
                Id = d.Id, PseudoId = d.PseudoId, Source = d.Source, IsSynthetic = d.IsSynthetic, Status = d.Status,
                Format = d.Format, PreprocessingVersion = d.PreprocessingVersion, CreatedAt = d.CreatedAt
            }).ToListAsync(token);
        var ids = rows.Select(d => d.Id).ToList();
        var annotations = (await app.CvAnnotations.AsNoTracking()
                .Where(a => ids.Contains(a.DocumentId) && a.FrameworkVersion == framework.Version &&
                            a.GuidelineVersion == CvAnnotationRules.GuidelineVersion)
                .ToListAsync(token))
            .ToLookup(a => a.DocumentId);
        var adjudications = (await app.CvAdjudications.AsNoTracking()
                .Where(a => ids.Contains(a.DocumentId) && a.FrameworkVersion == framework.Version).ToListAsync(token))
            .ToLookup(a => a.DocumentId);
        var reviews = (await app.CvReviewRequests.Where(r => ids.Contains(r.DocumentId)).Select(r => r.DocumentId)
            .ToListAsync(token)).ToHashSet();
        var groups = GroupCodes(framework);
        return rows.Select(d =>
        {
            CvAnnotation? Latest(string annotator) => annotations[d.Id]
                .Where(a => a.AnnotatorId == CvAnnotationRules.AnnotatorId(annotator) && a.PreprocessingVersion == d.PreprocessingVersion)
                .MaxBy(a => a.CreatedAt);
            var a = Latest("A");
            var b = Latest("B");
            var adjudicated = adjudications[d.Id].Where(x => x.PreprocessingVersion == d.PreprocessingVersion).ToList();
            var resolved = CvAnnotationRules.ResolveAll(groups, a == null ? null : CvAnnotationRules.ParseLabels(a.Labels),
                b == null ? null : CvAnnotationRules.ParseLabels(b.Labels), adjudicated);
            var review = reviews.Contains(d.Id);
            return new CvAnnotationState(d, a, b, adjudicated, review, resolved,
                CvAnnotationRules.State(resolved, a != null && b != null, review));
        }).ToList();
    }

    /// <summary>One line of the research export (snake_case JSON): text, both annotators, adjudications and gold.</summary>
    public static object ExportRecord(CvAnnotationState s, CvFrameworkVersion framework) => new
    {
        s.Document.Id, s.Document.PseudoId, s.Document.Source, s.Document.IsSynthetic, s.Document.Format, s.Document.Status,
        s.Document.PreprocessingVersion, FrameworkVersion = framework.Version, CvAnnotationRules.GuidelineVersion,
        s.Document.Text, Sections = CvViews.Json(s.Document.Sections), Languages = CvViews.Json(s.Document.Languages),
        Institutions = CvViews.Json(s.Document.Institutions), QualityFlags = CvViews.Json(s.Document.QualityFlags),
        Provenance = CvViews.Json(s.Document.Provenance),
        Annotations = new[] { s.A, s.B }.Where(a => a != null).Select(a => new
        {
            a!.AnnotatorId, a.AnnotatorKind, a.Model, a.PromptVersion, a.Temperature, a.Seed, a.CreatedAt,
            Labels = CvViews.Json(a.Labels)
        }),
        Adjudications = s.Adjudications.OrderBy(a => a.GroupCode).Select(a => new
        {
            Group = a.GroupCode, a.Level, Spans = CvViews.Json(a.Spans), a.Reason, a.Note, a.GuidelineVersion, a.AdjudicatorId, a.UpdatedAt
        }),
        s.ReviewRequested, s.State, s.HumanReviewed,
        Gold = s.State == CvAnnotationRules.StateUnannotated ? null : s.Groups.ToDictionary(g => g.Group, g => (object)new
        {
            g.Level, g.Spans, g.Resolution, g.NeedsAdjudication
        })
    };
}

/// <summary>
/// Runs queued annotation tasks through cv-analyzer and stores each annotator's labels. Like CV
/// processing, the task rows are the queue; a task stuck in Processing is retried after a timeout.
/// </summary>
public sealed class CvAnnotator(ApplicationDbContext app, VaultDbContext vault, CvAnalyzerClient analyzer, CvDataService data,
    CvAnnotationService annotation, IOptions<CvOptions> options, ILogger<CvAnnotator> logger)
{
    private CvAnnotationOptions Options => options.Value.Annotation;

    public async Task<bool> ProcessNextAsync(CancellationToken token)
    {
        var now = DateTimeOffset.UtcNow;
        var stale = now.AddMinutes(-Options.StaleProcessingMinutes);
        foreach (var stuck in await app.CvAnnotationTasks
                     .Where(t => t.Status == CvAnnotationTaskStatus.Processing && t.StartedAt < stale).ToListAsync(token))
        {
            stuck.Status = stuck.Attempts >= Options.MaxAttempts ? CvAnnotationTaskStatus.Failed : CvAnnotationTaskStatus.Pending;
            stuck.ErrorCode = stuck.Status == CvAnnotationTaskStatus.Failed ? "annotation_timeout" : null;
        }
        try { await app.SaveChangesAsync(token); }
        catch (DbUpdateConcurrencyException) { return true; }

        var retryBefore = now.AddSeconds(-Options.RetryDelaySeconds);
        var task = await app.CvAnnotationTasks
            .Where(t => t.Status == CvAnnotationTaskStatus.Pending && (t.StartedAt == null || t.StartedAt < retryBefore))
            .OrderBy(t => t.RequestedAt).ThenBy(t => t.Id).FirstOrDefaultAsync(token);
        if (task == null) return false;
        task.Status = CvAnnotationTaskStatus.Processing;
        task.StartedAt = now;
        task.Attempts++;
        try { await app.SaveChangesAsync(token); }
        catch (DbUpdateConcurrencyException) { return true; }
        await RunAsync(task, token);
        return true;
    }

    private async Task RunAsync(CvAnnotationTask task, CancellationToken token)
    {
        var document = await app.CvDocuments.AsNoTracking().SingleOrDefaultAsync(d => d.Id == task.DocumentId, token);
        var framework = await annotation.ActiveFrameworkAsync(token);
        if (document == null || framework == null)
        {
            await FinishAsync(task, "document_not_ready", token);
            return;
        }
        if (!annotation.MayAnnotate(document.Status, document.Source, document.PreprocessingVersion,
                await annotation.VerifiedVersionsAsync(token)))
        {
            await FinishAsync(task, document.Status == CvStatus.Ready && document.Source == "A"
                ? "pii_verification_required" : "document_not_ready", token);
            return;
        }
        CvAnalyzerAnnotation result;
        try
        {
            result = await analyzer.AnnotateAsync(new
            {
                task.Annotator, CvAnnotationRules.GuidelineVersion,
                Framework = CvAnnotationService.FrameworkPayload(framework),
                Document = new { document.Text, Sections = CvViews.Json(document.Sections) }
            }, token);
        }
        catch (CvAnalyzerRejectedException rejected)
        {
            await FinishAsync(task, rejected.Code, token);
            return;
        }
        catch (Exception ex) when ((ex is HttpRequestException or TaskCanceledException) && !token.IsCancellationRequested)
        {
            var code = ex is HttpRequestException { Message: { Length: <= 64 } message } && !message.Contains(' ')
                ? message : "analyzer_unavailable";
            logger.LogWarning("Annotation of document {DocumentId} by {Annotator} failed: {Error}", document.Id, task.Annotator, code);
            if (task.Attempts >= Options.MaxAttempts)
            {
                await FinishAsync(task, code, token);
                return;
            }
            task.Status = CvAnnotationTaskStatus.Pending; // StartedAt delays the retry
            task.ErrorCode = code;
            await app.SaveChangesAsync(token);
            return;
        }
        var problem = Validate(result, framework, CvOffsets.Length(document.Text ?? ""));
        if (problem != null)
        {
            await FinishAsync(task, problem, token);
            return;
        }
        app.CvAnnotations.Add(new CvAnnotation
        {
            Id = Guid.NewGuid(), DocumentId = document.Id, AnnotatorId = CvAnnotationRules.AnnotatorId(task.Annotator),
            Model = Truncate(result.Model, 128), PromptVersion = Truncate(result.PromptVersion, 32), Temperature = result.Temperature,
            Seed = result.Seed, EndpointHost = result.EndpointHost is { } host ? Truncate(host, 256) : null,
            GuidelineVersion = CvAnnotationRules.GuidelineVersion, FrameworkVersion = framework.Version,
            PreprocessingVersion = document.PreprocessingVersion!,
            Labels = JsonSerializer.Serialize(result.Labels, CvAnnotationRules.Json),
            Usage = result.Usage.ValueKind == JsonValueKind.Object ? result.Usage.GetRawText() : null,
            ReplySha256 = result.ReplySha256 is { Length: 64 } sha ? sha : null
        });
        // Sending text to an LLM endpoint is a disclosure of de-identified data: the host is recorded.
        data.Audit(CvActor.System, "annotate", CvPurpose.Annotation, document.PseudoId, document.Id,
            $"llm:{task.Annotator}; {result.Model}; {result.PromptVersion}; {result.EndpointHost}");
        await vault.SaveChangesAsync(token);
        await FinishAsync(task, null, token);
    }

    /// <summary>Defence in depth: one label per framework group, levels 0–3 or unset, spans inside the text.</summary>
    public static string? Validate(CvAnalyzerAnnotation result, CvFrameworkVersion framework, int textLength)
    {
        var groups = framework.Groups.ToDictionary(g => g.Code, g => g.Indicators.Select(i => i.Code).ToHashSet());
        if (result.Labels.Count != groups.Count || result.Labels.Select(l => l.Group).Distinct().Count() != groups.Count)
            return "invalid_analyzer_output";
        foreach (var label in result.Labels)
        {
            if (!groups.TryGetValue(label.Group, out var indicators) || label.Level is < 0 or > 3) return "invalid_analyzer_output";
            if (label.Spans.Any(s => s.Start < 0 || s.End > textLength || s.End <= s.Start ||
                                     (s.Indicator != null && !indicators.Contains(s.Indicator))))
                return "invalid_analyzer_output";
        }
        return null;
    }

    private async Task FinishAsync(CvAnnotationTask task, string? error, CancellationToken token)
    {
        task.Status = error == null ? CvAnnotationTaskStatus.Done : CvAnnotationTaskStatus.Failed;
        task.ErrorCode = error is { Length: > 64 } ? error[..64] : error;
        task.CompletedAt = DateTimeOffset.UtcNow;
        await app.SaveChangesAsync(token);
    }

    private static string Truncate(string value, int length) => value.Length > length ? value[..length] : value;
}

public sealed class CvAnnotationWorker(CvAnnotationSignal signal, IServiceScopeFactory scopes, IOptions<CvOptions> options,
    ILogger<CvAnnotationWorker> logger) : BackgroundService
{
    // Each loop runs on the thread pool, so host start-up never waits for, or shares a context with, a loop.
    protected override Task ExecuteAsync(CancellationToken stoppingToken) =>
        Task.WhenAll(Enumerable.Range(0, Math.Max(1, options.Value.Annotation.Concurrency))
            .Select(_ => Task.Run(() => LoopAsync(stoppingToken), stoppingToken)));

    private async Task LoopAsync(CancellationToken stoppingToken)
    {
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                while (!stoppingToken.IsCancellationRequested)
                {
                    await using var scope = scopes.CreateAsyncScope();
                    if (!await scope.ServiceProvider.GetRequiredService<CvAnnotator>().ProcessNextAsync(stoppingToken)) break;
                }
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested) { break; }
            catch (Exception ex) { logger.LogError("CV annotation failed: {Error}", ex.GetType().Name); }
            await signal.WaitAsync(TimeSpan.FromSeconds(options.Value.PollSeconds), stoppingToken);
        }
    }
}
