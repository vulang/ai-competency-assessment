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

public sealed record CvConsentRequest(string Version, List<string>? Confirmations);

/// <summary>
/// A participant's own CVs: consent, upload, status, the de-identified result, the seven-group profile,
/// deletion and withdrawal (thesis §2.4.3, §2.15).
/// </summary>
[ApiController]
[Route("api/cv")]
[Authorize(AuthenticationSchemes = OpenIddictValidationAspNetCoreDefaults.AuthenticationScheme)]
public sealed class CvController(ApplicationDbContext app, VaultDbContext vault, CvDataService data,
    CvPredictionService predictions, CvProcessingSignal signal, IOptions<CvOptions> options, ILogger<CvController> logger) : ControllerBase
{
    private string UserId => CurrentUser.GetRequiredId(User);

    [HttpGet("consent")]
    public async Task<IActionResult> GetConsent()
    {
        var form = await data.ActiveFormAsync();
        var consent = await data.ActiveConsentAsync(UserId);
        return Ok(new
        {
            Form = form == null ? null : CvViews.Form(form, rendered: true),
            Consent = consent == null ? null : new { consent.FormVersion, consent.AcceptedAt },
            ConsentCurrent = form != null && consent?.FormVersion == form.Version,
            options.Value.MaxUploadBytes
        });
    }

    [HttpPost("consent")]
    public async Task<IActionResult> GiveConsent(CvConsentRequest request)
    {
        var form = await data.ActiveFormAsync();
        if (form == null) return Conflict(new { error = "consent_unavailable" });
        if (request.Version != form.Version) return Conflict(new { error = "consent_version_changed" });
        var required = CvViews.ConfirmationCodes(form);
        var given = (request.Confirmations ?? []).ToHashSet(StringComparer.Ordinal);
        if (!required.SetEquals(given)) return BadRequest(new { error = "confirmations_incomplete", required });
        var existing = await vault.CvConsents.FirstOrDefaultAsync(c =>
            c.UserId == UserId && c.FormVersion == form.Version && c.WithdrawnAt == null);
        if (existing != null) return Ok(new { existing.FormVersion, existing.AcceptedAt });
        var consent = new CvConsent
        {
            UserId = UserId,
            FormVersion = form.Version,
            TextSha256 = CvDataService.Sha256(CvViews.ShownText(form)),
            Confirmations = JsonSerializer.Serialize(required.Order(StringComparer.Ordinal)),
            RetentionMonths = form.RetentionMonths
        };
        vault.CvConsents.Add(consent);
        data.Audit(CvActor.Subject, "consent", CvPurpose.Consent, detail: form.Version);
        await vault.SaveChangesAsync();
        return Created("/api/cv/consent", new { consent.FormVersion, consent.AcceptedAt });
    }

    /// <summary>Withdraws consent and deletes every CV, its original and analysis data.</summary>
    [HttpPost("consent/withdraw")]
    public async Task<IActionResult> Withdraw(CancellationToken token) =>
        Ok(new { DeletedDocuments = await data.WithdrawAsync(UserId, token) });

    [HttpPost]
    [RequestFormLimits(MultipartBodyLengthLimit = 64 * 1024 * 1024)]
    public async Task<IActionResult> Upload(IFormFile? file, CancellationToken token)
    {
        var limits = options.Value;
        if (file == null || file.Length == 0) return BadRequest(new { error = "file_required" });
        if (file.Length > limits.MaxUploadBytes)
            return StatusCode(StatusCodes.Status413PayloadTooLarge, new { error = "file_too_large", limits.MaxUploadBytes });
        var form = await data.ActiveFormAsync();
        if (form == null) return Conflict(new { error = "consent_unavailable" });
        var consent = await data.ActiveConsentAsync(UserId);
        if (consent?.FormVersion != form.Version) return Conflict(new { error = "consent_required" });

        using var buffer = new MemoryStream();
        await file.CopyToAsync(buffer, token);
        var bytes = buffer.ToArray();
        var format = CvFileTypes.Detect(bytes);
        if (format == null) return StatusCode(StatusCodes.Status415UnsupportedMediaType, new { error = "unsupported_format" });

        var subject = await data.GetOrCreateSubjectAsync(UserId);
        if (await app.CvDocuments.CountAsync(d => d.PseudoId == subject.PseudoId, token) >= limits.MaxDocumentsPerSubject)
            return Conflict(new { error = "too_many_documents", limits.MaxDocumentsPerSubject });
        var hash = CvDataService.Sha256(bytes);
        if (await vault.CvFiles.AnyAsync(f => f.PseudoId == subject.PseudoId && f.Sha256 == hash, token))
            return Conflict(new { error = "duplicate_file" });
        CvDocument document;
        try
        {
            document = await data.UploadAsync(subject, CvViews.SafeFileName(file.FileName), bytes, format, form, token);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            logger.LogError("CV upload could not be stored: {Error}", ex.GetType().Name);
            return StatusCode(StatusCodes.Status503ServiceUnavailable, new { error = "storage_unavailable" });
        }
        signal.Notify();
        return Accepted($"/api/cv/{document.Id}/status", new { document.Id, document.Status });
    }

    [HttpGet]
    public async Task<IActionResult> List()
    {
        var subject = await data.FindSubjectAsync(UserId);
        if (subject == null) return Ok(Array.Empty<object>());
        var documents = await app.CvDocuments.AsNoTracking().Where(d => d.PseudoId == subject.PseudoId)
            .OrderByDescending(d => d.CreatedAt).ToListAsync();
        var files = await vault.CvFiles.AsNoTracking().Where(f => f.PseudoId == subject.PseudoId)
            .ToDictionaryAsync(f => f.DocumentId);
        if (documents.Count > 0)
        {
            data.Audit(CvActor.Subject, "list", CvPurpose.SelfAccess, subject.PseudoId, detail: $"{documents.Count} documents");
            await vault.SaveChangesAsync();
        }
        var analyses = await predictions.StatusesAsync(documents.Select(d => d.Id).ToList());
        return Ok(documents.Select(d => CvViews.Summary(d, files.GetValueOrDefault(d.Id), analyses.GetValueOrDefault(d.Id))));
    }

    /// <summary>Processing state only (no CV content), for polling.</summary>
    [HttpGet("{id:guid}/status")]
    public async Task<IActionResult> Status(Guid id)
    {
        var document = await OwnDocumentAsync(id);
        if (document == null) return NotFound();
        return Ok(new
        {
            document.Id, document.Status, QualityFlags = CvViews.Json(document.QualityFlags), document.AutoInferenceAllowed,
            document.PreprocessingVersion, document.ErrorCode, document.ProcessedAt,
            AnalysisStatus = (await predictions.StatusesAsync([id])).GetValueOrDefault(id)
        });
    }

    /// <summary>
    /// The seven-group profile of the current text. Level 0 means insufficient evidence in the CV, and a
    /// group in NEEDS_REVIEW has no level.
    /// </summary>
    [HttpGet("{id:guid}/profile")]
    public async Task<IActionResult> Profile(Guid id, CancellationToken token)
    {
        var document = await OwnDocumentAsync(id);
        if (document == null) return NotFound();
        var prediction = await predictions.CurrentAsync(document, token);
        if (prediction == null) return NotFound(new { error = "not_analysed" });
        data.Audit(CvActor.Subject, "read_profile", CvPurpose.SelfAccess, document.PseudoId, document.Id);
        await vault.SaveChangesAsync(token);
        return Ok(new
        {
            prediction.Status, prediction.ErrorCode, prediction.ModelVersion, prediction.FrameworkVersion, prediction.TierUsed,
            prediction.Fallback, prediction.CompletedAt,
            Groups = CvProfileViews.Groups(prediction, await CvProfileViews.FrameworkAsync(app, prediction.FrameworkVersion, token), forStaff: false)
        });
    }

    /// <summary>Requests an analysis for a CV without one, e.g. uploaded before a model was active, or after a failure.</summary>
    [HttpPost("{id:guid}/analyze")]
    public async Task<IActionResult> Analyze(Guid id, CancellationToken token)
    {
        var document = await OwnDocumentAsync(id);
        if (document == null) return NotFound();
        if ((await predictions.CurrentAsync(document, token))?.Status is { } status && status != CvPredictionStatus.Failed)
            return Conflict(new { error = "already_analysed" });
        var (prediction, error) = await predictions.CreateAsync(document, CvPredictionTrigger.Candidate, token);
        if (prediction == null) return Conflict(new { error });
        await app.SaveChangesAsync(token);
        data.Audit(CvActor.Subject, "request_analysis", CvPurpose.SelfAccess, document.PseudoId, document.Id, prediction.ModelVersion);
        await vault.SaveChangesAsync(token);
        await predictions.PublishAsync(prediction, token);
        return Accepted($"/api/cv/{id}/profile", new { prediction.Status });
    }

    /// <summary>The de-identified result, so the participant can check what is kept for research.</summary>
    [HttpGet("{id:guid}")]
    public async Task<IActionResult> Get(Guid id)
    {
        var document = await OwnDocumentAsync(id);
        if (document == null) return NotFound();
        var file = await vault.CvFiles.AsNoTracking().SingleOrDefaultAsync(f => f.DocumentId == id);
        data.Audit(CvActor.Subject, "read", CvPurpose.SelfAccess, document.PseudoId, document.Id);
        await vault.SaveChangesAsync();
        return Ok(CvViews.Detail(document, file));
    }

    [HttpDelete("{id:guid}")]
    public async Task<IActionResult> Delete(Guid id, CancellationToken token)
    {
        var document = await OwnDocumentAsync(id);
        if (document == null) return NotFound();
        await data.DeleteDocumentAsync(id, CvActor.Subject, CvPurpose.Withdrawal, token);
        return NoContent();
    }

    private async Task<CvDocument?> OwnDocumentAsync(Guid id)
    {
        var subject = await data.FindSubjectAsync(UserId);
        return subject == null
            ? null
            : await app.CvDocuments.AsNoTracking().SingleOrDefaultAsync(d => d.Id == id && d.PseudoId == subject.PseudoId);
    }
}

/// <summary>Response shapes shared by the candidate and admin CV endpoints.</summary>
internal static class CvViews
{
    public static JsonElement? Json(string? raw) => string.IsNullOrEmpty(raw) ? null : JsonDocument.Parse(raw).RootElement.Clone();

    public static HashSet<string> ConfirmationCodes(CvConsentForm form) => JsonDocument.Parse(form.Confirmations).RootElement
        .EnumerateArray().Select(c => c.GetProperty("code").GetString()!).ToHashSet(StringComparer.Ordinal);

    /// <summary>The exact text a participant agrees to; its hash is stored with the consent.</summary>
    public static string ShownText(CvConsentForm form) => string.Join("\n\n", form.Title,
        CvConsentCatalog.Render(form.BodyVi, form.RetentionMonths), CvConsentCatalog.Render(form.BodyEn, form.RetentionMonths),
        form.Confirmations);

    /// <summary>Participants see the rendered text; staff edit the template with its {retention_months} token.</summary>
    public static object Form(CvConsentForm form, bool rendered) => new
    {
        form.Version, form.Status, form.IsActive, form.Title,
        BodyVi = rendered ? CvConsentCatalog.Render(form.BodyVi, form.RetentionMonths) : form.BodyVi,
        BodyEn = rendered ? CvConsentCatalog.Render(form.BodyEn, form.RetentionMonths) : form.BodyEn,
        form.RetentionMonths, Confirmations = Json(form.Confirmations), form.ApprovedBy, form.ApprovalNotes, form.PublishedAt
    };

    public static object Summary(CvDocument d, CvFile? file, string? analysisStatus) => new
    {
        d.Id, FileName = file?.OriginalFileName, d.Format, d.Status, QualityFlags = Json(d.QualityFlags), d.AutoInferenceAllowed,
        d.PreprocessingVersion, d.ErrorCode, d.CreatedAt, d.ProcessedAt, PurgeAfter = file?.PurgeAfter, OriginalDeleted = file == null,
        AnalysisStatus = analysisStatus
    };

    public static object Detail(CvDocument d, CvFile? file) => new
    {
        d.Id, FileName = file?.OriginalFileName, d.Format, d.Status, QualityFlags = Json(d.QualityFlags), d.AutoInferenceAllowed,
        d.PreprocessingVersion, d.ErrorCode, d.CreatedAt, d.ProcessedAt, PurgeAfter = file?.PurgeAfter, OriginalDeleted = file == null,
        d.Text, Sections = Json(d.Sections), Languages = Json(d.Languages), Institutions = Json(d.Institutions),
        Extraction = Json(d.Extraction), PiiCounts = Json(d.PiiCounts), QualityMetrics = Json(d.QualityMetrics)
    };

    public static string SafeFileName(string? name)
    {
        var cleaned = new string(Path.GetFileName(name ?? "").Where(c => !char.IsControl(c)).ToArray()).Trim();
        if (cleaned.Length == 0) cleaned = "cv";
        return cleaned.Length > 255 ? cleaned[..255] : cleaned;
    }
}
