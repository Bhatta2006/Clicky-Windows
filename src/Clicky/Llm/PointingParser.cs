using System.Text.RegularExpressions;

namespace Clicky.Llm;

/// <summary>
/// Extracts a trailing [POINT:x,y:label[:screenN]] (or [POINT:none]) tag from the
/// model's response and returns the remaining spoken text with the tag stripped.
/// Mirrors Hey Clicky's parsePointingCoordinates.
/// </summary>
public static partial class PointingParser
{
    // [POINT:none]  |  [POINT:123,456]  |  [POINT:123,456:save button]  |  [POINT:12,34:label:screen2]
    [GeneratedRegex(
        @"\[POINT:(?:none|(?<x>\d+)\s*,\s*(?<y>\d+)(?::(?<label>[^\]:]+?))?(?::screen(?<screen>\d+))?)\]\s*$",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)]
    private static partial Regex PointRegex();

    public static PointingResult Parse(string response)
    {
        if (string.IsNullOrEmpty(response))
            return PointingResult.SpeakOnly("");

        var m = PointRegex().Match(response);
        if (!m.Success)
            return PointingResult.SpeakOnly(StripAnyTags(response));

        var spoken = StripAnyTags(response[..m.Index]);

        if (!m.Groups["x"].Success) // [POINT:none]
            return new PointingResult(spoken, null, null, null);

        int x = int.Parse(m.Groups["x"].Value);
        int y = int.Parse(m.Groups["y"].Value);
        string? label = m.Groups["label"].Success ? m.Groups["label"].Value.Trim() : null;
        int? screen = m.Groups["screen"].Success ? int.Parse(m.Groups["screen"].Value) : null;

        return new PointingResult(spoken, (x, y), label, screen);
    }

    /// <summary>Removes any stray [TAG ...] fragments so they're never spoken.</summary>
    private static string StripAnyTags(string text)
    {
        var cleaned = TagRegex().Replace(text, " ");
        return cleaned.Replace("  ", " ").Trim();
    }

    [GeneratedRegex(@"\[[A-Za-z][^\]]*\]", RegexOptions.CultureInvariant)]
    private static partial Regex TagRegex();
}
