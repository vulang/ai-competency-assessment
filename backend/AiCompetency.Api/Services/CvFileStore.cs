using System.IO.Compression;
using System.Runtime.CompilerServices;
using Microsoft.Extensions.Options;
using Minio;
using Minio.DataModel.Args;
using Minio.Exceptions;

namespace AiCompetency.Api.Services;

/// <summary>Storage for original CV files (PII). Keys are random IDs and never contain file names.</summary>
public interface ICvFileStore
{
    Task PutAsync(string key, byte[] data, string contentType, CancellationToken token);
    Task<byte[]?> GetAsync(string key, CancellationToken token);
    /// <summary>Idempotent: deleting a missing object succeeds.</summary>
    Task DeleteAsync(string key, CancellationToken token);
    IAsyncEnumerable<(string Key, DateTimeOffset? LastModified)> ListAsync(CancellationToken token);
}

public sealed class MinioCvFileStore(IOptions<CvOptions> options) : ICvFileStore
{
    private readonly CvStorageOptions _options = options.Value.Storage;
    private readonly SemaphoreSlim _bucketLock = new(1, 1);
    private IMinioClient? _client;
    private bool _bucketReady;

    private async Task<IMinioClient> ClientAsync(CancellationToken token)
    {
        _client ??= new MinioClient().WithEndpoint(_options.Endpoint)
            .WithCredentials(_options.AccessKey, _options.SecretKey).WithSSL(_options.UseSsl).Build();
        if (_bucketReady) return _client;
        await _bucketLock.WaitAsync(token);
        try
        {
            if (!_bucketReady)
            {
                var exists = await _client.BucketExistsAsync(new BucketExistsArgs().WithBucket(_options.Bucket), token);
                if (!exists) await _client.MakeBucketAsync(new MakeBucketArgs().WithBucket(_options.Bucket), token);
                _bucketReady = true;
            }
        }
        finally { _bucketLock.Release(); }
        return _client;
    }

    public async Task PutAsync(string key, byte[] data, string contentType, CancellationToken token)
    {
        var client = await ClientAsync(token);
        using var stream = new MemoryStream(data, writable: false);
        await client.PutObjectAsync(new PutObjectArgs().WithBucket(_options.Bucket).WithObject(key)
            .WithStreamData(stream).WithObjectSize(data.LongLength).WithContentType(contentType), token);
    }

    public async Task<byte[]?> GetAsync(string key, CancellationToken token)
    {
        var client = await ClientAsync(token);
        using var buffer = new MemoryStream();
        try
        {
            await client.GetObjectAsync(new GetObjectArgs().WithBucket(_options.Bucket).WithObject(key)
                .WithCallbackStream((stream, ct) => stream.CopyToAsync(buffer, ct)), token);
        }
        catch (ObjectNotFoundException) { return null; }
        return buffer.ToArray();
    }

    public async Task DeleteAsync(string key, CancellationToken token)
    {
        var client = await ClientAsync(token);
        await client.RemoveObjectAsync(new RemoveObjectArgs().WithBucket(_options.Bucket).WithObject(key), token);
    }

    public async IAsyncEnumerable<(string Key, DateTimeOffset? LastModified)> ListAsync(
        [EnumeratorCancellation] CancellationToken token)
    {
        var client = await ClientAsync(token);
        await foreach (var item in client.ListObjectsEnumAsync(
                           new ListObjectsArgs().WithBucket(_options.Bucket).WithRecursive(true), token))
            yield return (item.Key, item.LastModifiedDateTime is { } t ? new DateTimeOffset(t, TimeSpan.Zero) : null);
    }
}

public static class CvFileTypes
{
    public const string Pdf = "pdf";
    public const string Docx = "docx";

    /// <summary>Detects PDF or DOCX from the bytes; the client's file name and MIME type are not trusted.</summary>
    public static string? Detect(byte[] data)
    {
        var head = data.AsSpan(0, Math.Min(1024, data.Length));
        if (head.IndexOf("%PDF-"u8) >= 0) return Pdf;
        if (!head.StartsWith("PK\u0003\u0004"u8)) return null;
        try
        {
            using var archive = new ZipArchive(new MemoryStream(data, writable: false), ZipArchiveMode.Read);
            var names = archive.Entries.Select(e => e.FullName).ToHashSet(StringComparer.Ordinal);
            return names.Contains("word/document.xml") && names.Contains("[Content_Types].xml") ? Docx : null;
        }
        catch (InvalidDataException) { return null; }
    }

    public static string ContentType(string format) => format == Pdf
        ? "application/pdf"
        : "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
}
