using System.Text;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using AiCompetency.Api.Services;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using OpenIddict.Validation.AspNetCore;

namespace AiCompetency.Api.Controllers;

public sealed record UsabilityRequest(int[]? Answers, string? Comment, string? Language);

/// <summary>The usability survey (System Usability Scale) and its results (thesis §2.13, §3.11).</summary>
[ApiController]
[Route("api")]
[Authorize(AuthenticationSchemes = OpenIddictValidationAspNetCoreDefaults.AuthenticationScheme)]
public sealed class UsabilityController(ApplicationDbContext app, IntegrationService integration) : ControllerBase
{
    private string UserId => CurrentUser.GetRequiredId(User);

    /// <summary>The participant's own answers, and whether they have used the system enough to answer.</summary>
    [HttpGet("usability")]
    public async Task<IActionResult> Mine(CancellationToken token)
    {
        var (usedCv, usedTest) = await UsedAsync(token);
        var response = await app.UsabilityResponses.AsNoTracking().SingleOrDefaultAsync(r => r.UserId == UserId, token);
        return Ok(new
        {
            Eligible = usedCv || usedTest,
            Response = response == null ? null : new { response.Answers, response.Comment, response.Language, response.SubmittedAt }
        });
    }

    /// <summary>Saves the answers, replacing earlier ones. Needs an analysed CV or a completed test.</summary>
    [HttpPut("usability")]
    public async Task<IActionResult> Save(UsabilityRequest request, CancellationToken token)
    {
        if (!UsabilityScale.IsValid(request.Answers) || request.Language is not ("vi" or "en") || request.Comment is { Length: > 2000 })
            return BadRequest(new { error = "invalid_response" });
        var (usedCv, usedTest) = await UsedAsync(token);
        if (!usedCv && !usedTest) return Conflict(new { error = "nothing_used" });
        var response = await app.UsabilityResponses.SingleOrDefaultAsync(r => r.UserId == UserId, token);
        if (response == null)
        {
            response = new UsabilityResponse { UserId = UserId };
            app.UsabilityResponses.Add(response);
        }
        response.InstrumentVersion = UsabilityScale.Version;
        response.Language = request.Language;
        response.Answers = request.Answers!;
        response.Comment = string.IsNullOrWhiteSpace(request.Comment) ? null : request.Comment.Trim();
        (response.UsedCv, response.UsedTest) = (usedCv, usedTest);
        response.SubmittedAt = DateTimeOffset.UtcNow;
        await app.SaveChangesAsync(token);
        return NoContent();
    }

    [HttpDelete("usability")]
    public async Task<IActionResult> Delete(CancellationToken token)
    {
        await app.UsabilityResponses.Where(r => r.UserId == UserId).ExecuteDeleteAsync(token);
        return NoContent();
    }

    /// <summary>Scores over all responses, and the comments in random order without their authors.</summary>
    [Authorize(Roles = "Admin")]
    [HttpGet("admin/usability/summary")]
    public async Task<IActionResult> Summary(CancellationToken token)
    {
        var responses = await app.UsabilityResponses.AsNoTracking().ToListAsync(token);
        var comments = responses.Where(r => r.Comment != null).Select(r => r.Comment!).ToArray();
        Random.Shared.Shuffle(comments);
        return Ok(new
        {
            InstrumentVersion = UsabilityScale.Version, Scores = UsabilityScale.Summarise(responses),
            UsedCv = responses.Count(r => r.UsedCv), UsedTest = responses.Count(r => r.UsedTest), Comments = comments
        });
    }

    /// <summary>The answers and scores as CSV, in random order, without accounts or comments.</summary>
    [Authorize(Roles = "Admin")]
    [HttpGet("admin/usability/export")]
    public async Task<IActionResult> Export(CancellationToken token)
    {
        var responses = await app.UsabilityResponses.AsNoTracking().ToArrayAsync(token);
        Random.Shared.Shuffle(responses);
        return File(Encoding.UTF8.GetBytes(UsabilityScale.Csv(responses)), "text/csv", "usability-responses.csv");
    }

    private async Task<(bool Cv, bool Test)> UsedAsync(CancellationToken token) =>
        (await integration.HasCvProfileAsync(UserId, token),
            await app.ExamResults.AnyAsync(s => s.UserId == UserId && s.Status == "Completed", token));
}
