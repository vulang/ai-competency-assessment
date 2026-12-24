using System.Text.Json;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using AiCompetency.Api.Services;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;
using OpenIddict.Validation.AspNetCore;

namespace AiCompetency.Api.Controllers;

public sealed record AnnotationRunRequest(List<string>? Sources, List<Guid>? DocumentIds, bool Rerun = false);
public sealed record AdjudicationSpanRequest(int Start, int End, string? Indicator);
public sealed record AdjudicationRequest(int Level, List<AdjudicationSpanRequest>? Spans, string? Reason, string? Note);
public sealed record ReviewRequestsRequest(List<Guid> DocumentIds, string? Reason);
public sealed record PiiTypeResult(int Total, int Removed, double Recall);
public sealed record PiiVerificationRequest(string PreprocessingVersion, int Documents, Dictionary<string, PiiTypeResult> ByType, string? Notes);

/// <summary>
/// CV annotation (Phase 4): run the two LLM annotators, adjudicate disagreements, review test-set CVs,
/// record PII verification on real CVs, and export the dataset. Reads of CV content need a purpose and
/// are audited like the other staff CV endpoints (thesis §2.4.3).
/// </summary>
[ApiController]
[Route("api/admin/annotation")]
[Authorize(AuthenticationSchemes = Scheme, Roles = "Admin,Annotator")]
public sealed class CvAnnotationAdminController(ApplicationDbContext app, VaultDbContext vault, CvDataService data,
    CvAnnotationService annotation, CvAnnotationSignal signal, IOptions<CvOptions> options) : ControllerBase
{
    private const string Scheme = OpenIddictValidationAspNetCoreDefaults.AuthenticationScheme;
    private static readonly string[] GatedPiiTypes = ["EMAIL", "PHONE", "NAME"];

    private CvActor Actor => User.IsInRole("Admin")
        ? CvActor.Admin(CurrentUser.GetRequiredId(User))
        : CvActor.Annotator(CurrentUser.GetRequiredId(User));

    private static IActionResult? CheckPurpose(string? purpose) => CvPurpose.StaffReads.Contains(purpose)
        ? null
        : new BadRequestObjectResult(new { error = "purpose_required", allowed = CvPurpose.StaffReads });

    private async Task<CvFrameworkVersion?> FrameworkAsync() => await annotation.ActiveFrameworkAsync(HttpContext.RequestAborted);

    private IQueryable<CvDocument> Labelled(string? source) => app.CvDocuments.Where(d =>
        CvAnnotationService.LabelledSources.Contains(d.Source) && (source == null || d.Source == source) &&
        (d.Status == CvStatus.Ready || d.Status == CvStatus.NeedsReview));

    /// <summary>Counts only; no CV content.</summary>
    [HttpGet("summary")]
    public async Task<IActionResult> Summary()
    {
        var framework = await FrameworkAsync();
        if (framework == null) return Conflict(new { error = "no_active_framework" });
        var states = await annotation.StatesAsync(Labelled(null), framework, withText: false, HttpContext.RequestAborted);
        var tasks = await app.CvAnnotationTasks.AsNoTracking().Select(t => new { t.Annotator, t.Status, t.ErrorCode }).ToListAsync();
        var verified = await annotation.VerifiedVersionsAsync();
        var annotated = states.Where(s => s.A != null && s.B != null).ToList();
        var groups = annotated.SelectMany(s => s.Groups).ToList();
        return Ok(new
        {
            Framework = framework.Version, CvAnnotationRules.GuidelineVersion,
            Documents = states.Count,
            ByState = states.GroupBy(s => s.State).ToDictionary(g => g.Key, g => g.Count()),
            BySourceAndState = states.GroupBy(s => s.Document.Source)
                .ToDictionary(g => g.Key, g => g.GroupBy(s => s.State).ToDictionary(x => x.Key, x => x.Count())),
            NeedsReviewQuality = states.Count(s => s.Document.Status == CvStatus.NeedsReview),
            AwaitingPiiVerification = states.Count(s => s.Document.Status == CvStatus.Ready &&
                !annotation.MayAnnotate(s.Document.Status, s.Document.Source, s.Document.PreprocessingVersion, verified)),
            Tasks = tasks.GroupBy(t => t.Status).ToDictionary(g => g.Key, g => g.Count()),
            TaskErrors = tasks.Where(t => t.ErrorCode != null).GroupBy(t => t.ErrorCode!).ToDictionary(g => g.Key, g => g.Count()),
            // Quick view of the annotators' agreement; the IAA report (research/iaa.py) has the full statistics.
            Groups = groups.Count,
            Resolutions = groups.GroupBy(g => g.NeedsAdjudication ?? g.Resolution).ToDictionary(g => g.Key, g => g.Count()),
            Models = annotated.SelectMany(s => new[] { s.A!, s.B! }).GroupBy(a => (a.AnnotatorId, a.Model, a.PromptVersion))
                .Select(g => new { g.Key.AnnotatorId, g.Key.Model, g.Key.PromptVersion, Documents = g.Count() }),
            PiiVerification = new
            {
                Required = options.Value.Annotation.RequirePiiVerification,
                options.Value.Annotation.MinVerifiedDocuments, options.Value.Annotation.MinRecall,
                VerifiedVersions = verified.Order()
            }
        });
    }

    /// <summary>Queues the two annotators for Ready CVs of the given sources (default A) or the given documents.</summary>
    [HttpPost("runs")]
    [Authorize(AuthenticationSchemes = Scheme, Roles = "Admin")]
    public async Task<IActionResult> Run(AnnotationRunRequest request)
    {
        var framework = await FrameworkAsync();
        if (framework == null) return Conflict(new { error = "no_active_framework" });
        var sources = request.Sources is { Count: > 0 } ? request.Sources : ["A"];
        if (sources.Any(s => !CvAnnotationService.LabelledSources.Contains(s)))
            return BadRequest(new { error = "invalid_source", allowed = CvAnnotationService.LabelledSources });
        var actor = Actor;
        var (queued, annotated, awaiting, ineligible) = await annotation.RequestAsync(request.DocumentIds, sources, request.Rerun,
            actor.Id!, framework, HttpContext.RequestAborted);
        data.Audit(actor, "annotation_requested", CvPurpose.Annotation,
            detail: $"{queued} documents; sources {string.Join(",", sources)}; rerun {request.Rerun}");
        await vault.SaveChangesAsync();
        if (queued > 0) signal.Notify();
        return Accepted(new { Queued = queued, AlreadyAnnotated = annotated, AwaitingPiiVerification = awaiting, NotEligible = ineligible });
    }

    [HttpGet("documents")]
    public async Task<IActionResult> Documents(string? purpose, string? state, string? source, int take = 200)
    {
        if (CheckPurpose(purpose) is { } invalid) return invalid;
        var framework = await FrameworkAsync();
        if (framework == null) return Conflict(new { error = "no_active_framework" });
        var states = await annotation.StatesAsync(Labelled(source), framework, withText: false, HttpContext.RequestAborted);
        var tasks = (await app.CvAnnotationTasks.AsNoTracking().ToListAsync()).ToLookup(t => t.DocumentId);
        var rows = states.Where(s => state == null || s.State == state)
            .OrderBy(s => s.State == CvAnnotationRules.StateNeedsReview ? 0 : s.State == CvAnnotationRules.StateNeedsAdjudication ? 1 : 2)
            .ThenBy(s => s.Document.CreatedAt).Take(Math.Clamp(take, 1, 1000)).ToList();
        data.Audit(Actor, "list_annotations", purpose!, detail: $"{rows.Count} documents");
        await vault.SaveChangesAsync();
        return Ok(rows.Select(s => new
        {
            s.Document.Id, s.Document.PseudoId, s.Document.Source, s.Document.IsSynthetic, s.Document.Status,
            s.Document.PreprocessingVersion, s.State, s.ReviewRequested, s.HumanReviewed,
            Pending = s.Groups.Where(g => g.Pending).Select(g => new { g.Group, Reason = g.NeedsAdjudication }),
            Adjudicated = s.Groups.Count(g => g.Resolution == CvAnnotationRules.Adjudicated),
            Tasks = tasks[s.Document.Id].Select(t => new { t.Annotator, t.Status, t.ErrorCode, t.Attempts })
        }));
    }

    /// <summary>Text, both annotators' labels, adjudications and the resolved labels of one CV.</summary>
    [HttpGet("documents/{id:guid}")]
    public async Task<IActionResult> Document(Guid id, string? purpose)
    {
        if (CheckPurpose(purpose) is { } invalid) return invalid;
        var framework = await FrameworkAsync();
        if (framework == null) return Conflict(new { error = "no_active_framework" });
        var state = (await annotation.StatesAsync(app.CvDocuments.Where(d => d.Id == id), framework, withText: true,
            HttpContext.RequestAborted)).SingleOrDefault();
        if (state == null) return NotFound();
        data.Audit(Actor, "read", purpose!, state.Document.PseudoId, id);
        await vault.SaveChangesAsync();
        object? View(CvAnnotation? a) => a == null ? null : new
        {
            a.AnnotatorId, a.Model, a.PromptVersion, a.Temperature, a.CreatedAt, Labels = CvViews.Json(a.Labels)
        };
        return Ok(new
        {
            state.Document.Id, state.Document.PseudoId, state.Document.Source, state.Document.IsSynthetic, state.Document.Status,
            state.Document.PreprocessingVersion, FrameworkVersion = framework.Version, CvAnnotationRules.GuidelineVersion,
            state.Document.Text, Sections = CvViews.Json(state.Document.Sections),
            QualityFlags = CvViews.Json(state.Document.QualityFlags), state.State, state.ReviewRequested, state.HumanReviewed,
            Groups = framework.Groups.OrderBy(g => g.Order).Select(g => new
            {
                g.Code, g.NameVi, g.NameEn,
                Indicators = g.Indicators.OrderBy(i => i.Level).ThenBy(i => i.Code).Select(i => new { i.Code, i.Level, i.TextVi, i.TextEn }),
                Resolution = state.Groups.Single(r => r.Group == g.Code),
                Adjudication = state.Adjudications.Where(a => a.GroupCode == g.Code).Select(a => new
                {
                    a.Level, Spans = CvViews.Json(a.Spans), a.Reason, a.Note, a.UpdatedAt
                }).SingleOrDefault()
            }),
            Annotations = new { A = View(state.A), B = View(state.B) }
        });
    }

    /// <summary>A person's label for one group. A level 1–3 needs a span citing an indicator at its level, and none above it.</summary>
    [HttpPut("documents/{id:guid}/groups/{group}")]
    public async Task<IActionResult> Adjudicate(Guid id, string group, AdjudicationRequest request)
    {
        var framework = await FrameworkAsync();
        if (framework == null) return Conflict(new { error = "no_active_framework" });
        var frameworkGroup = framework.Groups.SingleOrDefault(g => g.Code == group);
        if (frameworkGroup == null) return NotFound(new { error = "unknown_group" });
        var document = await app.CvDocuments.AsNoTracking().SingleOrDefaultAsync(d => d.Id == id);
        if (document == null) return NotFound();
        if (document.Text == null || document.PreprocessingVersion == null || !CvAnnotationService.LabelledSources.Contains(document.Source))
            return Conflict(new { error = "document_not_labelled" });
        var reason = request.Reason ?? CvAdjudicationReason.Disagreement;
        if (!CvAdjudicationReason.All.Contains(reason)) return BadRequest(new { error = "invalid_reason" });
        var sections = JsonSerializer.Deserialize<List<JsonElement>>(document.Sections ?? "[]") ?? [];
        var spans = (request.Spans ?? []).Select(s => new CvSpan(s.Start, s.End, SectionAt(sections, s.Start), s.Indicator))
            .DistinctBy(s => (s.Start, s.End, s.Indicator)).OrderBy(s => s.Start).ToList();
        var error = CvAnnotationRules.ValidateAdjudication(request.Level, spans, CvOffsets.Length(document.Text),
            frameworkGroup.Indicators.Select(i => i.Code).ToHashSet());
        if (error != null) return BadRequest(new { error });

        var actor = Actor;
        var existing = await app.CvAdjudications.SingleOrDefaultAsync(a => a.DocumentId == id && a.GroupCode == group &&
            a.FrameworkVersion == framework.Version && a.PreprocessingVersion == document.PreprocessingVersion);
        if (existing == null)
        {
            existing = new CvAdjudication
            {
                DocumentId = id, GroupCode = group, FrameworkVersion = framework.Version,
                PreprocessingVersion = document.PreprocessingVersion
            };
            app.CvAdjudications.Add(existing);
        }
        existing.Level = request.Level;
        existing.Spans = JsonSerializer.Serialize(spans, CvAnnotationRules.Json);
        existing.Reason = reason;
        existing.Note = string.IsNullOrWhiteSpace(request.Note) ? null : request.Note.Trim();
        existing.AdjudicatorId = actor.Id!;
        existing.GuidelineVersion = CvAnnotationRules.GuidelineVersion;
        existing.UpdatedAt = DateTimeOffset.UtcNow;
        await app.SaveChangesAsync();
        data.Audit(actor, "adjudicate", CvPurpose.Annotation, document.PseudoId, id, $"{group}={request.Level}; {reason}");
        await vault.SaveChangesAsync();
        return Ok(new { Group = group, existing.Level, Spans = spans, existing.Reason, existing.UpdatedAt });
    }

    /// <summary>Withdraws a person's label, so the annotators' labels decide the group again.</summary>
    [HttpDelete("documents/{id:guid}/groups/{group}")]
    public async Task<IActionResult> RemoveAdjudication(Guid id, string group)
    {
        var document = await app.CvDocuments.AsNoTracking().SingleOrDefaultAsync(d => d.Id == id);
        if (document == null) return NotFound();
        var removed = await app.CvAdjudications.Where(a => a.DocumentId == id && a.GroupCode == group &&
            a.PreprocessingVersion == document.PreprocessingVersion).ExecuteDeleteAsync();
        if (removed == 0) return NotFound();
        data.Audit(Actor, "adjudication_removed", CvPurpose.Annotation, document.PseudoId, id, group);
        await vault.SaveChangesAsync();
        return NoContent();
    }

    /// <summary>Marks documents whose seven groups must all be confirmed by a person, e.g. the test split.</summary>
    [HttpPost("review-requests")]
    [Authorize(AuthenticationSchemes = Scheme, Roles = "Admin")]
    public async Task<IActionResult> RequestReview(ReviewRequestsRequest request)
    {
        var reason = string.IsNullOrWhiteSpace(request.Reason) ? "test_split" : request.Reason.Trim();
        if (reason.Length > 32) return BadRequest(new { error = "invalid_reason" });
        var ids = request.DocumentIds.Distinct().ToList();
        var known = await Labelled(null).Where(d => ids.Contains(d.Id)).Select(d => d.Id).ToListAsync();
        var existing = (await app.CvReviewRequests.Where(r => known.Contains(r.DocumentId)).Select(r => r.DocumentId).ToListAsync()).ToHashSet();
        var actor = Actor;
        foreach (var id in known.Where(id => !existing.Contains(id)))
            app.CvReviewRequests.Add(new CvReviewRequest { DocumentId = id, Reason = reason, RequestedBy = actor.Id });
        await app.SaveChangesAsync();
        data.Audit(actor, "review_requested", CvPurpose.Annotation, detail: $"{known.Count - existing.Count} documents; {reason}");
        await vault.SaveChangesAsync();
        return Ok(new { Added = known.Count - existing.Count, AlreadyRequested = existing.Count, Unknown = ids.Count - known.Count });
    }

    [HttpGet("pii-verifications")]
    public async Task<IActionResult> PiiVerifications() =>
        Ok((await app.CvPiiVerifications.AsNoTracking().OrderByDescending(v => v.RecordedAt).ToListAsync()).Select(v => new
        {
            v.PreprocessingVersion, v.Documents, ByType = CvViews.Json(v.ByType), v.Passed, v.Notes, v.RecordedAt
        }));

    /// <summary>
    /// Records PII recall measured by research/evaluate.py on hand-labelled real CVs. It passes with at
    /// least MinVerifiedDocuments CVs and recall ≥ MinRecall for e-mail, phone and name. Only these
    /// aggregates are accepted: the report's leak list contains personal data.
    /// </summary>
    [HttpPost("pii-verifications")]
    [Authorize(AuthenticationSchemes = Scheme, Roles = "Admin")]
    public async Task<IActionResult> RecordPiiVerification(PiiVerificationRequest request)
    {
        var settings = options.Value.Annotation;
        var version = request.PreprocessingVersion?.Trim() ?? "";
        if (version.Length is 0 or > 32) return BadRequest(new { error = "invalid_version" });
        if (request.Documents < 1 || request.ByType == null || request.ByType.Count == 0 ||
            request.ByType.Any(t => !VaultDbContext.EntityTypes.Contains(t.Key) || t.Value.Total < 0 || t.Value.Removed < 0 ||
                                    t.Value.Removed > t.Value.Total || t.Value.Recall is < 0 or > 1))
            return BadRequest(new { error = "invalid_results" });
        var failing = GatedPiiTypes.Where(t => !request.ByType.TryGetValue(t, out var r) || r.Total == 0 || r.Recall < settings.MinRecall).ToList();
        var passed = request.Documents >= settings.MinVerifiedDocuments && failing.Count == 0;
        var actor = Actor;
        var verification = new CvPiiVerification
        {
            PreprocessingVersion = version, Documents = request.Documents,
            ByType = JsonSerializer.Serialize(request.ByType, CvAnnotationRules.Json), Passed = passed,
            Notes = string.IsNullOrWhiteSpace(request.Notes) ? null : request.Notes.Trim(), RecordedBy = actor.Id!
        };
        app.CvPiiVerifications.Add(verification);
        await app.SaveChangesAsync();
        data.Audit(actor, "pii_verification", CvPurpose.QualityReview, detail: $"{version}; {request.Documents} CVs; passed {passed}");
        await vault.SaveChangesAsync();
        return Ok(new
        {
            verification.PreprocessingVersion, verification.Documents, verification.Passed,
            Failing = failing, TooFewDocuments = request.Documents < settings.MinVerifiedDocuments
        });
    }

    /// <summary>
    /// The dataset as JSON lines (snake_case): de-identified text, both annotators, adjudications and gold
    /// labels. Research scripts build the splits, agreement and EDA reports from this file.
    /// </summary>
    [HttpGet("export")]
    [Authorize(AuthenticationSchemes = Scheme, Roles = "Admin")]
    public async Task<IActionResult> Export(string? purpose, string? sources)
    {
        if (CheckPurpose(purpose) is { } invalid) return invalid;
        var framework = await FrameworkAsync();
        if (framework == null) return Conflict(new { error = "no_active_framework" });
        var wanted = (sources ?? "ABCD").Replace(",", "").ToUpperInvariant().Distinct().Select(c => c.ToString()).ToList();
        if (wanted.Count == 0 || wanted.Any(s => !"ABCD".Contains(s))) return BadRequest(new { error = "invalid_source" });
        var states = await annotation.StatesAsync(app.CvDocuments.Where(d => wanted.Contains(d.Source)).OrderBy(d => d.CreatedAt),
            framework, withText: true, HttpContext.RequestAborted);
        data.Audit(Actor, "export", purpose!, detail: $"{states.Count} documents; sources {string.Join(",", wanted)}");
        await vault.SaveChangesAsync();
        var lines = states.Select(s => JsonSerializer.Serialize(CvAnnotationService.ExportRecord(s, framework), CvAnnotationRules.Json));
        var body = System.Text.Encoding.UTF8.GetBytes(string.Join("\n", lines) + (states.Count > 0 ? "\n" : ""));
        return File(body, "application/x-ndjson", $"cv-dataset-{framework.Version}-{DateTimeOffset.UtcNow:yyyyMMddHHmmss}.jsonl");
    }

    private static string SectionAt(List<JsonElement> sections, int position)
    {
        foreach (var section in sections)
            if (section.GetProperty("start").GetInt32() <= position && position < section.GetProperty("end").GetInt32())
                return section.GetProperty("label").GetString() ?? "HEADER";
        return sections.Count > 0 ? sections[^1].GetProperty("label").GetString() ?? "HEADER" : "HEADER";
    }
}
