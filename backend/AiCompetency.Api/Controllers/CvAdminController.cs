using System.Text.Json;
using System.Text.RegularExpressions;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using AiCompetency.Api.Services;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using OpenIddict.Validation.AspNetCore;

namespace AiCompetency.Api.Controllers;

public sealed record SaveConsentFormRequest(string Version, string Title, string BodyVi, string BodyEn, int RetentionMonths,
    JsonElement? Confirmations);
public sealed record PublishConsentFormRequest(string ApprovedBy, string? ApprovalNotes);
public sealed record CvPurposeRequest(string? Purpose);

/// <summary>
/// Staff access to de-identified CVs and consent forms. Reads of CV content need a stated purpose and
/// are audited (thesis §2.4.3). No endpoint exposes the original file, the account behind a pseudonym
/// or replaced PII values.
/// </summary>
[ApiController]
[Route("api/admin/cv")]
[Authorize(AuthenticationSchemes = OpenIddictValidationAspNetCoreDefaults.AuthenticationScheme, Roles = "Admin")]
public sealed class CvAdminController(ApplicationDbContext app, VaultDbContext vault, CvDataService data,
    CvProcessingSignal signal) : ControllerBase
{
    private CvActor Actor => CvActor.Admin(CurrentUser.GetRequiredId(User));

    private static IActionResult? CheckPurpose(string? purpose) => CvPurpose.StaffReads.Contains(purpose)
        ? null
        : new BadRequestObjectResult(new { error = "purpose_required", allowed = CvPurpose.StaffReads });

    /// <summary>Counts only; no CV content.</summary>
    [HttpGet("summary")]
    public async Task<IActionResult> Summary()
    {
        var rows = await app.CvDocuments.AsNoTracking()
            .Select(d => new { d.Status, d.Source, d.QualityFlags, d.PreprocessingVersion }).ToListAsync();
        var flags = rows.SelectMany(r => JsonSerializer.Deserialize<List<string>>(r.QualityFlags) ?? [])
            .GroupBy(f => f).ToDictionary(g => g.Key, g => g.Count());
        return Ok(new
        {
            Documents = rows.Count,
            ByStatus = rows.GroupBy(r => r.Status).ToDictionary(g => g.Key, g => g.Count()),
            BySource = rows.GroupBy(r => r.Source).ToDictionary(g => g.Key, g => g.Count()),
            ByPreprocessingVersion = rows.Where(r => r.PreprocessingVersion != null)
                .GroupBy(r => r.PreprocessingVersion!).ToDictionary(g => g.Key, g => g.Count()),
            Flags = flags,
            ActiveConsents = await vault.CvConsents.CountAsync(c => c.WithdrawnAt == null),
            Participants = await vault.CvSubjects.CountAsync(s => !s.UserId.StartsWith(CvDataService.ImportSubjectPrefix))
        });
    }

    [HttpGet("documents")]
    public async Task<IActionResult> Documents(string? purpose, string? status, string? source, int take = 200)
    {
        if (CheckPurpose(purpose) is { } invalid) return invalid;
        var query = app.CvDocuments.AsNoTracking();
        if (!string.IsNullOrEmpty(status)) query = query.Where(d => d.Status == status);
        if (!string.IsNullOrEmpty(source)) query = query.Where(d => d.Source == source);
        var documents = await query.OrderByDescending(d => d.CreatedAt).Take(Math.Clamp(take, 1, 1000)).Select(d => new
        {
            d.Id, d.PseudoId, d.Source, d.IsSynthetic, d.Status, d.Format, d.PreprocessingVersion, d.QualityFlags,
            d.AutoInferenceAllowed, d.PiiCounts, d.ErrorCode, d.Attempts, d.CreatedAt, d.ProcessedAt,
            Characters = d.Text == null ? 0 : d.Text.Length
        }).ToListAsync();
        data.Audit(Actor, "list", purpose!, detail: $"{documents.Count} documents");
        await vault.SaveChangesAsync();
        return Ok(documents.Select(d => new
        {
            d.Id, d.PseudoId, d.Source, d.IsSynthetic, d.Status, d.Format, d.PreprocessingVersion,
            QualityFlags = CvViews.Json(d.QualityFlags), d.AutoInferenceAllowed, PiiCounts = CvViews.Json(d.PiiCounts),
            d.ErrorCode, d.Attempts, d.CreatedAt, d.ProcessedAt, d.Characters
        }));
    }

    [HttpGet("documents/{id:guid}")]
    public async Task<IActionResult> Document(Guid id, string? purpose)
    {
        if (CheckPurpose(purpose) is { } invalid) return invalid;
        var document = await app.CvDocuments.AsNoTracking().SingleOrDefaultAsync(d => d.Id == id);
        if (document == null) return NotFound();
        data.Audit(Actor, "read", purpose!, document.PseudoId, document.Id);
        await vault.SaveChangesAsync();
        // The vault file is passed only for retention dates; the file name is not exposed to staff.
        var file = await vault.CvFiles.AsNoTracking().SingleOrDefaultAsync(f => f.DocumentId == id);
        return Ok(new
        {
            document.Id, document.PseudoId, document.Source, document.IsSynthetic, document.Status, document.Format,
            document.PreprocessingVersion, QualityFlags = CvViews.Json(document.QualityFlags), document.AutoInferenceAllowed,
            QualityMetrics = CvViews.Json(document.QualityMetrics), document.ErrorCode, document.Attempts, document.CreatedAt,
            document.ProcessedAt, PurgeAfter = file?.PurgeAfter, OriginalDeleted = file == null, document.Text,
            Sections = CvViews.Json(document.Sections), Languages = CvViews.Json(document.Languages),
            Institutions = CvViews.Json(document.Institutions), Extraction = CvViews.Json(document.Extraction),
            PiiCounts = CvViews.Json(document.PiiCounts)
        });
    }

    /// <summary>
    /// Imports a document from source B (public resume, licence checked), C (job posting) or D (synthetic CV)
    /// through the same preprocessing as uploads (thesis §2.4.1). Provenance is a JSON object such as
    /// { "dataset": "...", "license": "...", "generator": "...", "scenario": {...} }; it must not link to a person.
    /// </summary>
    [HttpPost("import")]
    [RequestFormLimits(MultipartBodyLengthLimit = 64 * 1024 * 1024)]
    public async Task<IActionResult> Import(IFormFile? file, [FromForm] string? source, [FromForm] string? provenance,
        [FromServices] Microsoft.Extensions.Options.IOptions<CvOptions> options, [FromServices] ILogger<CvAdminController> logger,
        CancellationToken token)
    {
        if (source is not ("B" or "C" or "D")) return BadRequest(new { error = "invalid_source", allowed = new[] { "B", "C", "D" } });
        if (file == null || file.Length == 0) return BadRequest(new { error = "file_required" });
        if (file.Length > options.Value.MaxUploadBytes)
            return StatusCode(StatusCodes.Status413PayloadTooLarge, new { error = "file_too_large", options.Value.MaxUploadBytes });
        string? provenanceJson = null;
        if (!string.IsNullOrWhiteSpace(provenance))
        {
            try
            {
                using var parsed = JsonDocument.Parse(provenance);
                if (parsed.RootElement.ValueKind != JsonValueKind.Object || provenance.Length > 4096)
                    return BadRequest(new { error = "invalid_provenance" });
                provenanceJson = parsed.RootElement.GetRawText();
            }
            catch (JsonException) { return BadRequest(new { error = "invalid_provenance" }); }
        }
        if (source != "D" && provenanceJson == null) return BadRequest(new { error = "provenance_required" });
        using var buffer = new MemoryStream();
        await file.CopyToAsync(buffer, token);
        var bytes = buffer.ToArray();
        var format = CvFileTypes.Detect(bytes);
        if (format == null) return StatusCode(StatusCodes.Status415UnsupportedMediaType, new { error = "unsupported_format" });
        var hash = CvDataService.Sha256(bytes);
        if (await vault.CvFiles.AnyAsync(f => f.Sha256 == hash, token)) return Conflict(new { error = "duplicate_file" });
        CvDocument document;
        try
        {
            document = await data.ImportAsync(CvViews.SafeFileName(file.FileName), bytes, format, source, provenanceJson, Actor, token);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            logger.LogError("CV import could not be stored: {Error}", ex.GetType().Name);
            return StatusCode(StatusCodes.Status503ServiceUnavailable, new { error = "storage_unavailable" });
        }
        signal.Notify();
        return Accepted($"/api/admin/cv/documents/{document.Id}", new { document.Id, document.Status, document.Source });
    }

    /// <summary>Preprocesses the original again, e.g. after a new preprocessing version.</summary>
    [HttpPost("documents/{id:guid}/reprocess")]
    public async Task<IActionResult> Reprocess(Guid id, CvPurposeRequest? request)
    {
        var document = await app.CvDocuments.SingleOrDefaultAsync(d => d.Id == id);
        if (document == null) return NotFound();
        if (document.Status is CvStatus.Pending or CvStatus.Processing) return Conflict(new { error = "already_queued" });
        if (!await vault.CvFiles.AnyAsync(f => f.DocumentId == id)) return Conflict(new { error = "original_deleted" });
        document.Status = CvStatus.Pending;
        document.AutoInferenceAllowed = false;
        document.Attempts = 0;
        document.ProcessingStartedAt = null;
        document.ErrorCode = null;
        await app.SaveChangesAsync();
        data.Audit(Actor, "reprocess", request?.Purpose is { } p && CvPurpose.StaffReads.Contains(p) ? p : CvPurpose.DataManagement,
            document.PseudoId, document.Id);
        await vault.SaveChangesAsync();
        signal.Notify();
        return Accepted(new { document.Id, document.Status });
    }

    /// <summary>The audit trail. Participants acting on their own data appear as "subject", without an account.</summary>
    [HttpGet("audit")]
    public async Task<IActionResult> Audit(Guid? documentId, int take = 100)
    {
        var query = vault.CvAuditLog.AsNoTracking();
        if (documentId != null) query = query.Where(a => a.DocumentId == documentId);
        var entries = await query.OrderByDescending(a => a.Id).Take(Math.Clamp(take, 1, 1000)).ToListAsync();
        var staffIds = entries.Where(e => e.ActorId != null).Select(e => e.ActorId!).Distinct().ToList();
        var names = await app.Users.Where(u => staffIds.Contains(u.Id)).ToDictionaryAsync(u => u.Id, u => u.Email ?? u.Id);
        return Ok(entries.Select(e => new
        {
            e.Id, e.OccurredAt, Actor = e.ActorId == null ? e.ActorRole : names.GetValueOrDefault(e.ActorId, e.ActorId),
            e.ActorRole, e.Action, e.Purpose, e.PseudoId, e.DocumentId, e.Detail
        }));
    }

    [HttpGet("consent-forms")]
    public async Task<IActionResult> ConsentForms() =>
        Ok((await app.CvConsentForms.AsNoTracking().OrderByDescending(f => f.IsActive).ThenByDescending(f => f.CreatedAt)
            .ToListAsync()).Select(f => CvViews.Form(f, rendered: false)));

    [HttpPost("consent-forms")]
    public async Task<IActionResult> CreateConsentForm(SaveConsentFormRequest request)
    {
        var error = Validate(request);
        if (error != null) return BadRequest(new { error });
        var version = request.Version.Trim();
        if (await app.CvConsentForms.AnyAsync(f => f.Version == version)) return Conflict(new { error = "version_exists" });
        var form = new CvConsentForm { Version = version, Status = "Draft", Confirmations = CvConsentCatalog.Confirmations };
        Apply(form, request);
        app.CvConsentForms.Add(form);
        await app.SaveChangesAsync();
        return Created($"/api/admin/cv/consent-forms/{form.Version}", CvViews.Form(form, rendered: false));
    }

    [HttpPut("consent-forms/{version}")]
    public async Task<IActionResult> UpdateConsentForm(string version, SaveConsentFormRequest request)
    {
        var form = await app.CvConsentForms.SingleOrDefaultAsync(f => f.Version == version);
        if (form == null) return NotFound();
        if (form.Status != "Draft") return Conflict(new { error = "published_forms_are_immutable" });
        var error = Validate(request with { Version = version });
        if (error != null) return BadRequest(new { error });
        Apply(form, request);
        await app.SaveChangesAsync();
        return Ok(CvViews.Form(form, rendered: false));
    }

    /// <summary>
    /// Activates an approved form. Uploads need consent to the active version, so publishing a new
    /// version asks participants to consent again before their next upload.
    /// </summary>
    [HttpPost("consent-forms/{version}/publish")]
    public async Task<IActionResult> PublishConsentForm(string version, PublishConsentFormRequest request)
    {
        if (string.IsNullOrWhiteSpace(request.ApprovedBy) || request.ApprovedBy.Trim().Length > 256)
            return BadRequest(new { error = "approver_required" });
        var form = await app.CvConsentForms.SingleOrDefaultAsync(f => f.Version == version);
        if (form == null) return NotFound();
        if (form.Status != "Draft") return Conflict(new { error = "already_published" });
        if (CvConsentCatalog.Placeholders.Any(p => form.BodyVi.Contains(p) || form.BodyEn.Contains(p) || form.Title.Contains(p)))
            return BadRequest(new { error = "placeholders_remain" });
        await using var transaction = await app.Database.BeginTransactionAsync();
        foreach (var active in await app.CvConsentForms.Where(f => f.IsActive).ToListAsync()) active.IsActive = false;
        await app.SaveChangesAsync();
        form.Status = "Published";
        form.IsActive = true;
        form.PublishedAt = DateTimeOffset.UtcNow;
        form.ApprovedBy = request.ApprovedBy.Trim();
        form.ApprovalNotes = string.IsNullOrWhiteSpace(request.ApprovalNotes) ? null : request.ApprovalNotes.Trim();
        await app.SaveChangesAsync();
        await transaction.CommitAsync();
        return Ok(CvViews.Form(form, rendered: false));
    }

    private static string? Validate(SaveConsentFormRequest request)
    {
        if (!Regex.IsMatch(request.Version?.Trim() ?? "", "^[a-z0-9][a-z0-9._-]{2,63}$")) return "invalid_version";
        if (string.IsNullOrWhiteSpace(request.Title) || request.Title.Length > 256) return "title_required";
        if (string.IsNullOrWhiteSpace(request.BodyVi) || string.IsNullOrWhiteSpace(request.BodyEn)) return "body_required";
        if (request.RetentionMonths is < 1 or > 120) return "invalid_retention";
        if (request.Confirmations is { } c && (c.ValueKind != JsonValueKind.Array || c.GetArrayLength() == 0 ||
            c.EnumerateArray().Any(i => i.ValueKind != JsonValueKind.Object || !i.TryGetProperty("code", out var code) ||
                                        code.ValueKind != JsonValueKind.String || !i.TryGetProperty("textVi", out _) ||
                                        !i.TryGetProperty("textEn", out _))))
            return "invalid_confirmations";
        return null;
    }

    private static void Apply(CvConsentForm form, SaveConsentFormRequest request)
    {
        form.Title = request.Title.Trim();
        form.BodyVi = request.BodyVi.Trim();
        form.BodyEn = request.BodyEn.Trim();
        form.RetentionMonths = request.RetentionMonths;
        if (request.Confirmations is { } confirmations) form.Confirmations = confirmations.GetRawText();
    }
}
