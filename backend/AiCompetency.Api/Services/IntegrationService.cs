using System.Text.Json;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using Microsoft.EntityFrameworkCore;

namespace AiCompetency.Api.Services;

/// <summary>Pairs each participant's CV and test profiles and stores their comparison (thesis §2.12, §2.15).</summary>
public sealed class IntegrationService(ApplicationDbContext app, VaultDbContext vault, CvDataService data)
{
    private static readonly IntegrationRule Rule = IntegrationRule.V1;

    /// <summary>
    /// The current report of every participant with both profiles, or of one account. Missing reports are
    /// created; a stored report is never changed.
    /// </summary>
    public async Task<List<IntegrationReport>> CurrentAsync(string? userId, CancellationToken token)
    {
        var subjects = await vault.CvSubjects.AsNoTracking()
            .Where(s => userId == null ? !s.UserId.StartsWith(CvDataService.ImportSubjectPrefix) : s.UserId == userId).ToListAsync(token);
        var predictions = await PredictionsAsync(subjects.Select(s => s.PseudoId).ToList(), token);
        var sessions = await SessionsAsync(subjects.Select(s => s.UserId).ToList(), token);
        var pairs = subjects.Where(s => predictions.ContainsKey(s.PseudoId) && sessions.ContainsKey(s.UserId))
            .Select(s => (s.PseudoId, Prediction: predictions[s.PseudoId], Session: sessions[s.UserId])).ToList();

        var pseudoIds = pairs.Select(p => p.PseudoId).ToList();
        Task<List<IntegrationReport>> StoredAsync() => vault.IntegrationReports.AsNoTracking()
            .Where(r => pseudoIds.Contains(r.PseudoId) && r.RulesVersion == Rule.Version).ToListAsync(token);
        var stored = (await StoredAsync()).Select(r => (r.CvPredictionId, r.TestSessionId)).ToHashSet();
        var created = 0;
        foreach (var (pseudoId, prediction, session) in pairs.Where(p => !stored.Contains((p.Prediction.Id, p.Session.Id))))
        {
            var groups = JsonSerializer.Serialize(Compare(prediction, session), CvAnnotationRules.Json);
            // Selecting from cv_files writes nothing for a CV deleted meanwhile; a concurrent request may have stored the pair.
            var inserted = await vault.Database.ExecuteSqlInterpolatedAsync($"""
                INSERT INTO vault.integration_reports
                    (id, pseudo_id, cv_id, cv_prediction_id, test_session_id, rules_version, per_group, created_at)
                SELECT {Guid.NewGuid()}, f.pseudo_id, f.document_id, {prediction.Id}, {session.Id}, {Rule.Version}, {groups}::jsonb, now()
                FROM vault.cv_files f WHERE f.document_id = {prediction.CvId}
                ON CONFLICT DO NOTHING
                """, token);
            if (inserted == 0) continue;
            created++;
            // The audit log outlives a withdrawal, so it must not name the test session, which leads to the account.
            data.Audit(CvActor.System, "integrate", CvPurpose.Inference, pseudoId, prediction.CvId, Rule.Version);
        }
        if (created > 0) await vault.SaveChangesAsync(token);
        var current = pairs.Select(p => (p.Prediction.Id, p.Session.Id)).ToHashSet();
        return (await StoredAsync()).Where(r => current.Contains((r.CvPredictionId, r.TestSessionId))).ToList();
    }

    public async Task<bool> HasCvProfileAsync(string userId, CancellationToken token) =>
        await data.FindSubjectAsync(userId) is { } subject && (await PredictionsAsync([subject.PseudoId], token)).Count > 0;

    public async Task<bool> HasTestProfileAsync(string userId, CancellationToken token) =>
        (await SessionsAsync([userId], token)).Count > 0;

    public static List<IntegrationGroup> Groups(IntegrationReport report) =>
        JsonSerializer.Deserialize<List<IntegrationGroup>>(report.PerGroup, CvAnnotationRules.Json) ?? [];

    private static List<IntegrationGroup> Compare(CvPrediction prediction, ExamResult session)
    {
        var cv = CvPredictionService.Groups(prediction).ToDictionary(g => g.Group);
        var test = session.GroupScores.ToDictionary(s => s.GroupCode);
        return CompetencyCatalog.Groups.Where(g => cv.ContainsKey(g.Code)).Select(g =>
        {
            var score = test.GetValueOrDefault(g.Code);
            return Rule.Compare(g.Code, cv[g.Code].Status, cv[g.Code].Level, score?.Level, score?.Percent);
        }).ToList();
    }

    /// <summary>By pseudonym: the newest finished analysis of the newest CV that has one for its current text.</summary>
    private async Task<Dictionary<Guid, CvPrediction>> PredictionsAsync(List<Guid> pseudoIds, CancellationToken token)
    {
        var documents = await app.CvDocuments.AsNoTracking()
            .Where(d => pseudoIds.Contains(d.PseudoId) && d.Source == "A" && d.Status == CvStatus.Ready && d.Text != null)
            .Select(d => new { d.Id, d.PseudoId, d.Text, d.CreatedAt }).ToListAsync(token);
        var ids = documents.Select(d => d.Id).ToList();
        var predictions = (await app.CvPredictions.AsNoTracking()
            .Where(p => ids.Contains(p.CvId) && p.Status == CvPredictionStatus.Done).ToListAsync(token)).ToLookup(p => p.CvId);
        return documents.OrderByDescending(d => d.CreatedAt)
            .Select(d => (d.PseudoId, Prediction: predictions[d.Id].Where(p => p.TextSha256 == CvDataService.Sha256(d.Text!))
                .MaxBy(p => p.RequestedAt)))
            .Where(d => d.Prediction != null)
            .GroupBy(d => d.PseudoId).ToDictionary(g => g.Key, g => g.First().Prediction!);
    }

    /// <summary>
    /// By account: the latest completed standard form, the instrument the thesis compares with CVs. A session
    /// whose groups have not been given levels by a published mapping is left out until they are.
    /// </summary>
    private async Task<Dictionary<string, ExamResult>> SessionsAsync(List<string> userIds, CancellationToken token) =>
        (await app.ExamResults.AsNoTracking().Include(s => s.GroupScores)
            .Where(s => userIds.Contains(s.UserId) && s.Status == "Completed" && s.Exam!.IsStandard
                && s.GroupScores.Any() && s.GroupScores.All(g => g.LevelMappingVersion != null)).ToListAsync(token))
        .GroupBy(s => s.UserId).ToDictionary(g => g.Key, g => g.MaxBy(s => s.EndTime)!);
}
