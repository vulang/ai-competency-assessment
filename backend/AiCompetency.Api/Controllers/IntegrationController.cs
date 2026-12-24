using System.Text;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using AiCompetency.Api.Services;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using OpenIddict.Validation.AspNetCore;

namespace AiCompetency.Api.Controllers;

/// <summary>The CV and test profiles side by side, for the participant and for cohort analysis (thesis §2.12, §3.9).</summary>
[ApiController]
[Route("api")]
[Authorize(AuthenticationSchemes = OpenIddictValidationAspNetCoreDefaults.AuthenticationScheme)]
public sealed class IntegrationController(ApplicationDbContext app, VaultDbContext vault, CvDataService data,
    IntegrationService integration) : ControllerBase
{
    private string UserId => CurrentUser.GetRequiredId(User);

    /// <summary>
    /// The participant's integrated report. Without both profiles, Report is null and the flags say which one
    /// is missing. There is no overall score.
    /// </summary>
    [HttpGet("integration/report")]
    public async Task<IActionResult> Report(CancellationToken token)
    {
        var report = (await integration.CurrentAsync(UserId, token)).SingleOrDefault();
        if (report == null)
            return Ok(new
            {
                HasCvProfile = await integration.HasCvProfileAsync(UserId, token),
                HasTestProfile = await integration.HasTestProfileAsync(UserId, token),
                Report = (object?)null
            });
        var prediction = await app.CvPredictions.AsNoTracking().SingleOrDefaultAsync(p => p.Id == report.CvPredictionId, token);
        if (prediction == null) return NotFound();
        var session = await app.ExamResults.AsNoTracking().Include(s => s.Exam).SingleAsync(s => s.Id == report.TestSessionId, token);
        var framework = await CvProfileViews.FrameworkAsync(app, prediction.FrameworkVersion, token);
        data.Audit(CvActor.Subject, "read_integration", CvPurpose.SelfAccess, report.PseudoId, report.CvId);
        await vault.SaveChangesAsync(token);
        return Ok(new
        {
            HasCvProfile = true,
            HasTestProfile = true,
            Report = new
            {
                report.RulesVersion, report.CreatedAt, report.CvId, CvAnalysedAt = prediction.CompletedAt, prediction.ModelVersion,
                TestSessionId = session.Id, TestTitle = session.Exam!.Title, TestCompletedAt = session.EndTime,
                Groups = Groups(report, prediction, framework)
            }
        });
    }

    /// <summary>Agreement by group over all participants with both profiles, each counted once.</summary>
    [Authorize(Roles = "Admin")]
    [HttpGet("admin/integration/summary")]
    public async Task<IActionResult> Summary(CancellationToken token)
    {
        var reports = await integration.CurrentAsync(null, token);
        var groups = reports.SelectMany(IntegrationService.Groups).ToList();
        return Ok(new
        {
            RulesVersion = IntegrationRule.V1.Version, IntegrationRule.V1.MaxConsistentDifference, Participants = reports.Count,
            Total = IntegrationStatistics.Compute(null, groups), Groups = IntegrationStatistics.ByGroup(groups)
        });
    }

    /// <summary>Table 3.9 as CSV.</summary>
    [Authorize(Roles = "Admin")]
    [HttpGet("admin/integration/export")]
    public async Task<IActionResult> Export(CancellationToken token)
    {
        var groups = (await integration.CurrentAsync(null, token)).SelectMany(IntegrationService.Groups).ToList();
        var csv = IntegrationStatistics.Csv([.. IntegrationStatistics.ByGroup(groups), IntegrationStatistics.Compute(null, groups)]);
        return File(Encoding.UTF8.GetPreamble().Concat(Encoding.UTF8.GetBytes(csv)).ToArray(), "text/csv", "cv-test-agreement.csv");
    }

    /// <summary>
    /// Reports by pseudonym, for choosing typical cases. The test session is left out, because it leads to the
    /// account that the pseudonym hides.
    /// </summary>
    [Authorize(Roles = "Admin")]
    [HttpGet("admin/integration/cases")]
    public async Task<IActionResult> Cases(string? purpose, CancellationToken token)
    {
        if (!CvPurpose.StaffReads.Contains(purpose)) return BadRequest(new { error = "purpose_required", allowed = CvPurpose.StaffReads });
        var reports = await integration.CurrentAsync(null, token);
        data.Audit(CvActor.Admin(UserId), "list_integration", purpose!, detail: $"{reports.Count} reports");
        await vault.SaveChangesAsync(token);
        return Ok(reports.OrderBy(r => r.PseudoId).Select(r => new
        {
            r.PseudoId, r.CvPredictionId, r.RulesVersion, Groups = IntegrationService.Groups(r)
        }));
    }

    /// <summary>Adds names, and the indicators the CV does not show where the advice is to learn them or to describe them.</summary>
    private static IEnumerable<object> Groups(IntegrationReport report, CvPrediction prediction, CvFrameworkVersion framework)
    {
        var missing = CvPredictionService.Groups(prediction).ToDictionary(g => g.Group, g => g.MissingIndicators);
        var names = framework.Groups.ToDictionary(g => g.Code);
        return IntegrationService.Groups(report).Select(g =>
        {
            var group = names[g.Group];
            var codes = g.Recommendation is IntegrationRecommendation.Learn or IntegrationRecommendation.UpdateCv ? missing[g.Group] : [];
            return new
            {
                group.Code, group.NameVi, group.NameEn, g.CvStatus, g.CvLevel, g.TestLevel, g.TestPercent, g.State, g.Recommendation,
                Indicators = group.Indicators.Where(i => codes.Contains(i.Code)).OrderBy(i => i.Code)
                    .Select(i => new { i.Code, i.Level, i.TextVi, i.TextEn })
            };
        });
    }
}
