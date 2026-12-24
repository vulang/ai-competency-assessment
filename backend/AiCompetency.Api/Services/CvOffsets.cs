namespace AiCompetency.Api.Services;

/// <summary>
/// Text offsets of cv-analyzer count Unicode code points, as Python does, while C# strings are indexed in
/// UTF-16 units. The two differ after an emoji. Offsets are stored and exchanged as code points.
/// </summary>
public static class CvOffsets
{
    public static int Length(string text) => text.EnumerateRunes().Count();

    /// <summary>The text between two code point offsets, or null when they are not a range within the text.</summary>
    public static string? Slice(string text, int start, int end) => start < 0 || end <= start || end > Length(text)
        ? null
        : string.Concat(text.EnumerateRunes().Skip(start).Take(end - start));
}
