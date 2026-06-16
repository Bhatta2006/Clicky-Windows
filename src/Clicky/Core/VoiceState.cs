namespace Clicky.Core;

/// <summary>
/// The companion's voice pipeline state, mirroring Hey Clicky's state machine.
///   Idle       — triangle cursor follows the mouse
///   Listening  — mic open, waveform reacts to audio
///   Processing — STT finalizing / LLM thinking (spinner)
///   Responding — TTS speaking (and any point/draw/action playing out)
/// </summary>
public enum VoiceState
{
    Idle,
    Listening,
    Processing,
    Responding,
}
