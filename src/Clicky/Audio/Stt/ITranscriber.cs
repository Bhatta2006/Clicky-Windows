namespace Clicky.Audio.Stt;

/// <summary>Speech-to-text over PCM16 (16 kHz mono) audio.</summary>
public interface ITranscriber
{
    /// <summary>Ensure the model is ready (downloads on first run). Safe to call repeatedly.</summary>
    Task WarmupAsync(CancellationToken ct = default);

    /// <summary>Transcribe PCM16 audio to text. Returns "" if nothing intelligible.</summary>
    Task<string> TranscribeAsync(byte[] pcm16, CancellationToken ct = default);
}
