using System.IO.Compression;
using System.Text;
using System.Text.Json;
using AiCompetency.Api.Data;
using AiCompetency.Api.Services;
using Xunit;

namespace AiCompetency.Api.Tests;

public class CvUnitTests
{
    [Fact]
    public void FileTypeComesFromTheBytesNotTheName()
    {
        Assert.Equal("pdf", CvFileTypes.Detect(Encoding.ASCII.GetBytes("%PDF-1.7\n...")));
        Assert.Equal("pdf", CvFileTypes.Detect(Encoding.ASCII.GetBytes(new string(' ', 100) + "%PDF-1.4")));
        Assert.Equal("docx", CvFileTypes.Detect(Zip("[Content_Types].xml", "word/document.xml")));
        Assert.Null(CvFileTypes.Detect(Zip("[Content_Types].xml", "xl/workbook.xml")));
        Assert.Null(CvFileTypes.Detect(Encoding.ASCII.GetBytes("PK\u0003\u0004 truncated")));
        Assert.Null(CvFileTypes.Detect(Encoding.UTF8.GetBytes("Nguyễn Văn An, CV")));
    }

    [Fact]
    public void AnalyzerOutputMustPlaceTokensAndLeaveNoIdentifierBehind()
    {
        const string text = "[NAME] sống tại [ADDRESS]\nHỌC VẤN\nĐại học Bách khoa Hà Nội";
        var name = new CvAnalyzerEntity("NAME", "[NAME]", 0, 6, "Lê Thu Hà", "test");
        var address = new CvAnalyzerEntity("ADDRESS", "[ADDRESS]", 16, 25, "Hà Nội", "test");
        Assert.Null(CvProcessor.Validate(Result(text, name, address))); // a city may recur in a school name
        Assert.Equal("invalid_analyzer_output", CvProcessor.Validate(Result(text, name with { Start = 1, End = 7 })));
        Assert.Equal("invalid_analyzer_output", CvProcessor.Validate(Result(text, name with { Type = "SSN" })));
        Assert.Equal("pii_residue", CvProcessor.Validate(Result(text + "\nLiên hệ lê thu hà", name)));
        var email = new CvAnalyzerEntity("EMAIL", "[EMAIL]", 0, 7, "ha.le@example.org", "test");
        Assert.Equal("pii_residue", CvProcessor.Validate(Result("[EMAIL] HA.LE@EXAMPLE.ORG", email)));
    }

    [Fact]
    public void AppendixCShowsTheSeededConsentForm()
    {
        var root = AppContext.BaseDirectory;
        while (!File.Exists(Path.Combine(root, "ai-competency-assessment.sln"))) root = Path.GetDirectoryName(root)!;
        var appendix = File.ReadAllText(Path.Combine(root, "docs", "appendix-c-draft.md"));
        var draft = CvConsentCatalog.Draft;
        Assert.Contains($"`{draft.Version}`", appendix);
        Assert.Contains(CvConsentCatalog.Render(draft.BodyVi, draft.RetentionMonths), appendix);
        Assert.Contains(CvConsentCatalog.Render(draft.BodyEn, draft.RetentionMonths), appendix);
        foreach (var confirmation in JsonDocument.Parse(draft.Confirmations).RootElement.EnumerateArray())
            Assert.Contains(confirmation.GetProperty("textVi").GetString()!, appendix);
    }

    private static CvAnalyzerResult Result(string text, params CvAnalyzerEntity[] entities)
    {
        var empty = JsonDocument.Parse("{}").RootElement;
        var quality = new CvAnalyzerQuality([], [], true, empty);
        return new CvAnalyzerResult(new CvAnalyzerDocument("pp-v1", text, empty, empty, empty, quality, empty, empty),
            new CvAnalyzerVault([.. entities]));
    }

    private static byte[] Zip(params string[] names)
    {
        using var buffer = new MemoryStream();
        using (var archive = new ZipArchive(buffer, ZipArchiveMode.Create, leaveOpen: true))
            foreach (var name in names)
                archive.CreateEntry(name);
        return buffer.ToArray();
    }
}
