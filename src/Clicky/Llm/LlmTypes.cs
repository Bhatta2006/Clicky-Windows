namespace Clicky.Llm;

/// <summary>One turn of conversation history (text only).</summary>
public sealed record ChatMessage(string Role, string Content); // Role: "user" | "assistant"

/// <summary>An image attached to the current user turn, with a human label.</summary>
public sealed record LlmImage(byte[] Bytes, string Mime, string Label);

/// <summary>
/// Parsed model response: the text to speak, plus an optional pointing target
/// parsed out of a trailing [POINT:...] tag.
/// </summary>
public sealed record PointingResult(
    string SpokenText,
    (int X, int Y)? Coordinate,
    string? Label,
    int? ScreenNumber)
{
    public static PointingResult SpeakOnly(string text) =>
        new(text.Trim(), null, null, null);
}
