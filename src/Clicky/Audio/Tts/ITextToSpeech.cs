namespace Clicky.Audio.Tts;

/// <summary>
/// Gapless, queued text-to-speech. Sentences are enqueued as they stream from the
/// LLM and spoken in order. Implementations are swappable (SAPI now; Edge-TTS /
/// Sarvam / ElevenLabs later) behind this interface.
/// </summary>
public interface ITextToSpeech
{
    /// <summary>Queue a sentence/phrase to be spoken after anything already queued.</summary>
    void Enqueue(string text);

    /// <summary>Cancel all queued and in-progress speech immediately.</summary>
    void Stop();

    bool IsBusy { get; }

    /// <summary>Raised when the queue fully drains (nothing left speaking).</summary>
    event Action? Idle;
}
