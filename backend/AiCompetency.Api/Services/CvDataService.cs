using System.Security.Cryptography;
using System.Text;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;

namespace AiCompetency.Api.Services;

/// <summary>
/// Operations that span the analysis schema, the PII vault and the raw-file bucket (thesis §2.4.3).
/// There is no transaction across the three stores, so every step is ordered to be safe to repeat:
/// deletion removes the original file first, and the retention sweep removes leftovers of uploads
/// that failed halfway.
/// </summary>
public sealed class CvDataService(ApplicationDbContext app, VaultDbContext vault, ICvFileStore files, IOptions<CvOptions> options)
{
    public Task<CvSubject?> FindSubjectAsync(string userId) =>
        vault.CvSubjects.SingleOrDefaultAsync(s => s.UserId == userId);

    public async Task<CvSubject> GetOrCreateSubjectAsync(string userId)
    {
        var subject = await FindSubjectAsync(userId);
        if (subject != null) return subject;
        subject = new CvSubject { PseudoId = Guid.NewGuid(), UserId = userId };
        vault.CvSubjects.Add(subject);
        try
        {
            await vault.SaveChangesAsync();
            return subject;
        }
        catch (DbUpdateException)
        {
            vault.Entry(subject).State = EntityState.Detached; // a concurrent request created it
            return await FindSubjectAsync(userId) ?? throw new InvalidOperationException("Subject creation failed.");
        }
    }

    public Task<CvConsentForm?> ActiveFormAsync() => app.CvConsentForms.SingleOrDefaultAsync(f => f.IsActive);

    public Task<CvConsent?> ActiveConsentAsync(string userId) => vault.CvConsents
        .Where(c => c.UserId == userId && c.WithdrawnAt == null)
        .OrderByDescending(c => c.AcceptedAt).FirstOrDefaultAsync();

    /// <summary>Adds an audit entry; it is written with the caller's next vault save.</summary>
    public void Audit(CvActor actor, string action, string purpose, Guid? pseudoId = null, Guid? documentId = null,
        string? detail = null) => vault.CvAuditLog.Add(new CvAuditEntry
        {
            ActorId = actor.Id,
            ActorRole = actor.Role,
            Action = action,
            Purpose = purpose,
            PseudoId = pseudoId,
            DocumentId = documentId,
            Detail = detail is { Length: > 256 } ? detail[..256] : detail
        });

    public static string Sha256(byte[] data) => Convert.ToHexString(SHA256.HashData(data)).ToLowerInvariant();
    public static string Sha256(string text) => Sha256(Encoding.UTF8.GetBytes(text));

    /// <summary>A participant's upload (source A).</summary>
    public Task<CvDocument> UploadAsync(CvSubject subject, string fileName, byte[] data, string format,
        CvConsentForm form, CancellationToken token) => StoreAsync(subject, fileName, data, format, form.RetentionMonths, "A",
        null, CvActor.Subject, "upload", $"{format}; consent {form.Version}", token);

    /// <summary>Account IDs of subjects created for imports; they belong to no participant.</summary>
    public const string ImportSubjectPrefix = "import:";

    /// <summary>
    /// Imports a public resume (B), job posting (C) or synthetic CV (D) through the same preprocessing.
    /// Each import gets its own pseudonym; near-duplicate checks in the dataset build catch repeats.
    /// </summary>
    public async Task<CvDocument> ImportAsync(string fileName, byte[] data, string format, string source, string? provenance,
        CvActor actor, CancellationToken token)
    {
        var subject = new CvSubject { PseudoId = Guid.NewGuid(), UserId = $"{ImportSubjectPrefix}{Guid.NewGuid():N}" };
        vault.CvSubjects.Add(subject);
        await vault.SaveChangesAsync(token);
        return await StoreAsync(subject, fileName, data, format, options.Value.Annotation.ImportRetentionMonths, source, provenance,
            actor, "import", $"{format}; source {source}", token);
    }

    /// <summary>Stores the original in the raw bucket, its record in the vault, and a pending analysis record.</summary>
    private async Task<CvDocument> StoreAsync(CvSubject subject, string fileName, byte[] data, string format, int retentionMonths,
        string source, string? provenance, CvActor actor, string action, string detail, CancellationToken token)
    {
        var id = Guid.NewGuid();
        var key = $"{subject.PseudoId:N}/{id:N}";
        var now = DateTimeOffset.UtcNow;
        await files.PutAsync(key, data, CvFileTypes.ContentType(format), token);
        try
        {
            vault.CvFiles.Add(new CvFile
            {
                DocumentId = id, PseudoId = subject.PseudoId, ObjectKey = key, OriginalFileName = fileName,
                ContentType = CvFileTypes.ContentType(format), SizeBytes = data.LongLength, Sha256 = Sha256(data),
                UploadedAt = now, PurgeAfter = now.AddMonths(retentionMonths)
            });
            Audit(actor, action, CvPurpose.DataCollection, subject.PseudoId, id, detail);
            await vault.SaveChangesAsync(token);
            var document = new CvDocument
            {
                Id = id, PseudoId = subject.PseudoId, Source = source, IsSynthetic = source == "D", Format = format,
                Provenance = provenance, CreatedAt = now
            };
            app.CvDocuments.Add(document);
            await app.SaveChangesAsync(token);
            return document;
        }
        catch
        {
            await DeleteDocumentAsync(id, CvActor.System, CvPurpose.DataManagement, CancellationToken.None, audit: false);
            throw;
        }
    }

    /// <summary>Deletes the original file, its replaced values, the analysis record and the comparisons with tests.</summary>
    public async Task DeleteDocumentAsync(Guid documentId, CvActor actor, string purpose, CancellationToken token,
        bool audit = true)
    {
        var file = await vault.CvFiles.AsNoTracking().SingleOrDefaultAsync(f => f.DocumentId == documentId, token);
        var pseudoId = file?.PseudoId ?? await app.CvDocuments.Where(d => d.Id == documentId)
            .Select(d => (Guid?)d.PseudoId).SingleOrDefaultAsync(token);
        if (file != null) await files.DeleteAsync(file.ObjectKey, token);
        await vault.CvPiiEntities.Where(e => e.DocumentId == documentId).ExecuteDeleteAsync(token);
        await vault.CvFiles.Where(f => f.DocumentId == documentId).ExecuteDeleteAsync(token);
        await vault.IntegrationReports.Where(r => r.CvId == documentId).ExecuteDeleteAsync(token);
        await app.CvDocuments.Where(d => d.Id == documentId).ExecuteDeleteAsync(token);
        if (!audit) return;
        Audit(actor, "delete", purpose, pseudoId, documentId);
        await vault.SaveChangesAsync(token);
    }

    /// <summary>Withdraws consent: deletes every CV of the participant and the account link.</summary>
    public async Task<int> WithdrawAsync(string userId, CancellationToken token)
    {
        var subject = await FindSubjectAsync(userId);
        var deleted = 0;
        if (subject != null)
        {
            var ids = (await app.CvDocuments.Where(d => d.PseudoId == subject.PseudoId).Select(d => d.Id).ToListAsync(token))
                .Union(await vault.CvFiles.Where(f => f.PseudoId == subject.PseudoId).Select(f => f.DocumentId).ToListAsync(token))
                .ToList();
            foreach (var id in ids)
            {
                await DeleteDocumentAsync(id, CvActor.Subject, CvPurpose.Withdrawal, token);
                deleted++;
            }
            await vault.CvSubjects.Where(s => s.PseudoId == subject.PseudoId).ExecuteDeleteAsync(token);
        }
        var now = DateTimeOffset.UtcNow;
        await vault.CvConsents.Where(c => c.UserId == userId && c.WithdrawnAt == null)
            .ExecuteUpdateAsync(c => c.SetProperty(x => x.WithdrawnAt, now), token);
        Audit(CvActor.Subject, "withdraw", CvPurpose.Withdrawal, subject?.PseudoId, null, $"{deleted} documents deleted");
        await vault.SaveChangesAsync(token);
        return deleted;
    }

    /// <summary>
    /// Deletes originals and replaced values whose retention period has ended. A subject left without
    /// files loses the account link, so its remaining de-identified text can no longer be traced to a person.
    /// </summary>
    public async Task<int> PurgeDueAsync(CancellationToken token)
    {
        var now = DateTimeOffset.UtcNow;
        var due = await vault.CvFiles.AsNoTracking().Where(f => f.PurgeAfter <= now).ToListAsync(token);
        foreach (var file in due)
        {
            await files.DeleteAsync(file.ObjectKey, token);
            await vault.CvPiiEntities.Where(e => e.DocumentId == file.DocumentId).ExecuteDeleteAsync(token);
            await vault.CvFiles.Where(f => f.DocumentId == file.DocumentId).ExecuteDeleteAsync(token);
            Audit(CvActor.System, "retention_purge", CvPurpose.Retention, file.PseudoId, file.DocumentId);
        }
        var cutoff = now.AddMinutes(-options.Value.OrphanGraceMinutes);
        var unlinked = await vault.CvSubjects
            .Where(s => s.CreatedAt < cutoff && !vault.CvFiles.Any(f => f.PseudoId == s.PseudoId))
            .Select(s => s.PseudoId).ToListAsync(token);
        foreach (var pseudoId in unlinked)
        {
            await vault.CvSubjects.Where(s => s.PseudoId == pseudoId).ExecuteDeleteAsync(token);
            Audit(CvActor.System, "unlink_subject", CvPurpose.Retention, pseudoId);
        }
        await vault.SaveChangesAsync(token);
        return due.Count;
    }

    /// <summary>Removes what a failed upload left behind: vault files without analysis records, and unrecorded objects.</summary>
    public async Task<int> SweepOrphansAsync(CancellationToken token)
    {
        var cutoff = DateTimeOffset.UtcNow.AddMinutes(-options.Value.OrphanGraceMinutes);
        var removed = 0;
        var fileIds = await vault.CvFiles.Where(f => f.UploadedAt < cutoff).Select(f => f.DocumentId).ToListAsync(token);
        var recorded = (await app.CvDocuments.Where(d => fileIds.Contains(d.Id)).Select(d => d.Id).ToListAsync(token)).ToHashSet();
        foreach (var id in fileIds.Where(id => !recorded.Contains(id)))
        {
            await DeleteDocumentAsync(id, CvActor.System, CvPurpose.DataManagement, token);
            removed++;
        }
        var keys = (await vault.CvFiles.Select(f => f.ObjectKey).ToListAsync(token)).ToHashSet(StringComparer.Ordinal);
        await foreach (var (key, modified) in files.ListAsync(token))
        {
            if (keys.Contains(key) || modified is null || modified > cutoff) continue;
            await files.DeleteAsync(key, token);
            removed++;
        }
        return removed;
    }
}
