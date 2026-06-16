namespace Clicky.Audio.Tts;

/// <summary>
/// Turns a stream of LLM text deltas into spoken sentences. Strips [TAG] content
/// so action/pointing tags are never read aloud, and flushes on sentence
/// boundaries so speech starts while the model is still generating.
/// Mirrors the chunker in the Python port.
/// </summary>
public sealed class TtsChunker
{
    private readonly ITextToSpeech _tts;
    private string _buffer = "";
    private bool _inTag;

    public TtsChunker(ITextToSpeech tts) => _tts = tts;

    /// <summary>Feed the next streamed text fragment.</summary>
    public void Push(string delta)
    {
        foreach (char c in delta)
        {
            if (c == '[') { _inTag = true; continue; }
            if (c == ']' && _inTag) { _inTag = false; continue; }
            if (_inTag) continue;

            _buffer += c;

            if ((c == ' ' || c == '\n') && _buffer.Length >= 2)
            {
                char prev = _buffer[^2];
                int words = CountWords(_buffer);
                if ((prev is '.' or '?' or '!') && words >= 8) Flush();
                else if (words >= 20) Flush();
            }
        }
    }

    /// <summary>Speak whatever remains in the buffer.</summary>
    public void Flush()
    {
        var text = _buffer.Trim();
        _buffer = "";
        if (text.Length > 0) _tts.Enqueue(text);
    }

    private static int CountWords(string s)
    {
        int n = 0; bool inWord = false;
        foreach (char c in s)
        {
            if (char.IsWhiteSpace(c)) inWord = false;
            else if (!inWord) { inWord = true; n++; }
        }
        return n;
    }
}
