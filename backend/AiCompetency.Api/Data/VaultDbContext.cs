using AiCompetency.Api.Models;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Design;

namespace AiCompetency.Api.Data;

/// <summary>
/// The PII vault: a separate schema with its own context and migrations, so analysis code built on
/// <see cref="ApplicationDbContext"/> has no mapping to identifying data (thesis §2.4.3).
/// </summary>
public class VaultDbContext(DbContextOptions<VaultDbContext> options) : DbContext(options)
{
    public const string Schema = "vault";
    public static readonly string[] EntityTypes = ["EMAIL", "URL", "PHONE", "ID_NUMBER", "DOB", "ADDRESS", "NAME", "DEMOGRAPHIC"];

    public DbSet<CvSubject> CvSubjects => Set<CvSubject>();
    public DbSet<CvConsent> CvConsents => Set<CvConsent>();
    public DbSet<CvFile> CvFiles => Set<CvFile>();
    public DbSet<CvPiiEntity> CvPiiEntities => Set<CvPiiEntity>();
    public DbSet<CvAuditEntry> CvAuditLog => Set<CvAuditEntry>();
    public DbSet<IntegrationReport> IntegrationReports => Set<IntegrationReport>();

    public static void Configure(DbContextOptionsBuilder options, string? connectionString) =>
        options.UseNpgsql(connectionString, npgsql => npgsql.MigrationsHistoryTable("__EFMigrationsHistory", Schema));

    protected override void OnModelCreating(ModelBuilder builder)
    {
        builder.HasDefaultSchema(Schema);
        builder.Entity<CvSubject>().HasIndex(s => s.UserId).IsUnique();
        // History is kept: a participant may withdraw and consent to the same version again.
        builder.Entity<CvConsent>().HasIndex(c => new { c.UserId, c.FormVersion }).IsUnique().HasFilter("withdrawn_at IS NULL");
        builder.Entity<CvFile>().HasIndex(f => f.PseudoId);
        builder.Entity<CvFile>().HasIndex(f => f.PurgeAfter);
        builder.Entity<CvFile>().HasIndex(f => f.ObjectKey).IsUnique();
        builder.Entity<CvFile>().HasOne<CvSubject>().WithMany().HasForeignKey(f => f.PseudoId).OnDelete(DeleteBehavior.Restrict);
        builder.Entity<CvFile>().ToTable("cv_files", t => t.HasCheckConstraint("ck_cv_files_size", "size_bytes > 0"));
        builder.Entity<CvPiiEntity>().HasIndex(e => e.DocumentId);
        builder.Entity<CvPiiEntity>().HasOne<CvFile>().WithMany().HasForeignKey(e => e.DocumentId).OnDelete(DeleteBehavior.Cascade);
        builder.Entity<CvPiiEntity>().ToTable("cv_pii_entities", t =>
        {
            t.HasCheckConstraint("ck_cv_pii_entities_type", $"entity_type IN ({string.Join(",", EntityTypes.Select(e => $"'{e}'"))})");
            t.HasCheckConstraint("ck_cv_pii_entities_offsets", "start_offset >= 0 AND end_offset > start_offset");
        });
        builder.Entity<CvAuditEntry>().HasIndex(a => a.DocumentId);
        builder.Entity<CvAuditEntry>().HasIndex(a => a.OccurredAt);
        builder.Entity<CvAuditEntry>().ToTable("cv_audit_log", t =>
            t.HasCheckConstraint("ck_cv_audit_log_actor", "actor_role IN ('subject','admin','annotator','system')"));
        builder.Entity<IntegrationReport>().HasIndex(r => new { r.CvPredictionId, r.TestSessionId, r.RulesVersion }).IsUnique();
        builder.Entity<IntegrationReport>().HasIndex(r => r.CvId);
        builder.Entity<IntegrationReport>().HasOne<CvSubject>().WithMany().HasForeignKey(r => r.PseudoId).OnDelete(DeleteBehavior.Cascade);
    }
}

public sealed class VaultDbContextFactory : IDesignTimeDbContextFactory<VaultDbContext>
{
    public VaultDbContext CreateDbContext(string[] args)
    {
        var options = new DbContextOptionsBuilder<VaultDbContext>();
        VaultDbContext.Configure(options, "Host=localhost;Database=ai_competency;Username=postgres");
        return new VaultDbContext(options.Options);
    }
}
