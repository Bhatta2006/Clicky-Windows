namespace Clicky.Llm;

/// <summary>
/// A streaming, vision-capable chat client. The current user turn carries the
/// transcribed utterance plus one or more screenshots; prior turns are text-only.
/// </summary>
public interface ILlmClient
{
    string Model { get; set; }

    /// <summary>
    /// Streams a response. <paramref name="onDelta"/> is called with each new text
    /// fragment as it arrives. Returns the full accumulated response text.
    /// </summary>
    Task<string> StreamChatAsync(
        string userText,
        IReadOnlyList<LlmImage> images,
        IReadOnlyList<ChatMessage> history,
        string systemPrompt,
        Action<string> onDelta,
        CancellationToken ct);
}
