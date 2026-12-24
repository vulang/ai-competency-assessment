using System.Text.Json;
using System.Text.RegularExpressions;
using AiCompetency.Api.Data;
using AiCompetency.Api.Models;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;
using Minio;
using Minio.DataModel.Args;

namespace AiCompetency.Api.Services;

/// <summary>Reads published model bundles: one folder per version, with a bundle.json manifest.</summary>
public interface ICvModelStore
{
    /// <summary>The manifest bytes of every published version.</summary>
    Task<IReadOnlyDictionary<string, byte[]>> ManifestsAsync(CancellationToken token);
}

public sealed class MinioCvModelStore(IOptions<CvOptions> options) : ICvModelStore
{
    private const string Suffix = "/bundle.json";
    private readonly CvStorageOptions _options = options.Value.Storage;

    public async Task<IReadOnlyDictionary<string, byte[]>> ManifestsAsync(CancellationToken token)
    {
        using var client = new MinioClient().WithEndpoint(_options.Endpoint)
            .WithCredentials(_options.AccessKey, _options.SecretKey).WithSSL(_options.UseSsl).Build();
        var manifests = new Dictionary<string, byte[]>(StringComparer.Ordinal);
        if (!await client.BucketExistsAsync(new BucketExistsArgs().WithBucket(_options.ModelsBucket), token)) return manifests;
        var keys = new List<string>();
        await foreach (var item in client.ListObjectsEnumAsync(
                           new ListObjectsArgs().WithBucket(_options.ModelsBucket).WithRecursive(true), token))
            if (item.Key.EndsWith(Suffix, StringComparison.Ordinal) && item.Key.Count(c => c == '/') == 1) keys.Add(item.Key);
        foreach (var key in keys)
        {
            using var buffer = new MemoryStream();
            await client.GetObjectAsync(new GetObjectArgs().WithBucket(_options.ModelsBucket).WithObject(key)
                .WithCallbackStream((stream, ct) => stream.CopyToAsync(buffer, ct)), token);
            manifests[key[..^Suffix.Length]] = buffer.ToArray();
        }
        return manifests;
    }
}

/// <summary>What a scan of the model bucket found.</summary>
public sealed record CvModelSyncResult(List<string> Registered, List<string> Changed, List<string> Invalid);

/// <summary>
/// The registry of model bundles: at most one is active, and every version stays available for rollback.
/// </summary>
public sealed partial class CvModelRegistry(ApplicationDbContext app, ICvModelStore store)
{
    [GeneratedRegex("^[a-z0-9][a-z0-9._-]{0,63}$")]
    private static partial Regex VersionPattern();

    public Task<CvModelBundle?> ActiveAsync(CancellationToken token) =>
        app.CvModelBundles.AsNoTracking().SingleOrDefaultAsync(b => b.IsActive, token);

    /// <summary>
    /// Registers new versions from the bucket. A registered version whose manifest changed is reported
    /// and keeps its recorded hash, so the changed bundle cannot be used.
    /// </summary>
    public async Task<CvModelSyncResult> SyncAsync(CancellationToken token)
    {
        var result = new CvModelSyncResult([], [], []);
        var known = await app.CvModelBundles.ToDictionaryAsync(b => b.Version, token);
        foreach (var (version, bytes) in (await store.ManifestsAsync(token)).OrderBy(m => m.Key, StringComparer.Ordinal))
        {
            var sha256 = CvDataService.Sha256(bytes);
            if (known.TryGetValue(version, out var existing))
            {
                if (existing.ManifestSha256 != sha256) result.Changed.Add(version);
                continue;
            }
            if (Parse(version, bytes, sha256) is not { } bundle)
            {
                result.Invalid.Add(version);
                continue;
            }
            app.CvModelBundles.Add(bundle);
            result.Registered.Add(version);
        }
        await app.SaveChangesAsync(token);
        return result;
    }

    private static CvModelBundle? Parse(string version, byte[] bytes, string sha256)
    {
        if (!VersionPattern().IsMatch(version)) return null;
        try
        {
            using var manifest = JsonDocument.Parse(bytes);
            var root = manifest.RootElement;
            string Text(string name, int length) => root.GetProperty(name).GetString() is { Length: > 0 } value && value.Length <= length
                ? value : throw new KeyNotFoundException(name);
            if (Text("bundle_version", 64) != version) return null;
            return new CvModelBundle
            {
                Version = version, ManifestSha256 = sha256, Manifest = root.GetRawText(),
                FrameworkVersion = Text("framework_version", 64), PreprocessingVersion = Text("preprocessing_version", 32),
                DictionaryVersion = Text("dictionary_version", 64)
            };
        }
        catch (Exception ex) when (ex is JsonException or KeyNotFoundException or InvalidOperationException) { return null; }
    }

    /// <summary>Makes a version active; activating an earlier one is a rollback. Returns an error code or null.</summary>
    public async Task<string?> ActivateAsync(string version, CancellationToken token)
    {
        var bundle = await app.CvModelBundles.SingleOrDefaultAsync(b => b.Version == version, token);
        if (bundle == null) return "unknown_version";
        if (bundle.IsActive) return "already_active";
        if (!await app.CvFrameworkVersions.AnyAsync(f => f.Version == bundle.FrameworkVersion && f.Status == "Published", token))
            return "framework_not_published";
        await using var transaction = await app.Database.BeginTransactionAsync(token);
        await app.CvModelBundles.Where(b => b.IsActive).ExecuteUpdateAsync(b => b.SetProperty(x => x.IsActive, false), token);
        bundle.IsActive = true;
        bundle.ActivatedAt = DateTimeOffset.UtcNow;
        await app.SaveChangesAsync(token);
        await transaction.CommitAsync(token);
        return null;
    }
}
