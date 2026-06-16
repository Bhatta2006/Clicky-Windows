using System.Speech.Synthesis;
using Clicky.Core;

namespace Clicky.Audio.Tts;

/// <summary>
/// Offline TTS via the built-in Windows SAPI voices (System.Speech). Always
/// available, no network, no keys. Lower fidelity than neural voices — Phase 5
/// can add an Edge-TTS / Sarvam implementation behind <see cref="ITextToSpeech"/>.
/// </summary>
public sealed class SapiTts : ITextToSpeech, IDisposable
{
    private readonly SpeechSynthesizer _synth;
    private int _pending;

    public event Action? Idle;
    public bool IsBusy => Volatile.Read(ref _pending) > 0;

    public SapiTts()
    {
        _synth = new SpeechSynthesizer();
        _synth.SetOutputToDefaultAudioDevice();
        _synth.Rate = 1;   // slightly brisk, matches a snappy companion
        TrySelectFriendlyVoice();
        _synth.SpeakCompleted += OnSpeakCompleted;
    }

    public void Enqueue(string text)
    {
        var trimmed = text?.Trim();
        if (string.IsNullOrEmpty(trimmed)) return;

        Interlocked.Increment(ref _pending);
        try
        {
            _synth.SpeakAsync(trimmed);
        }
        catch (Exception ex)
        {
            Log.Error("TTS enqueue failed", ex);
            if (Interlocked.Decrement(ref _pending) == 0) RaiseIdle();
        }
    }

    public void Stop()
    {
        try { _synth.SpeakAsyncCancelAll(); }
        catch (Exception ex) { Log.Error("TTS stop failed", ex); }
        Interlocked.Exchange(ref _pending, 0);
    }

    private void OnSpeakCompleted(object? sender, SpeakCompletedEventArgs e)
    {
        if (Interlocked.Decrement(ref _pending) <= 0)
        {
            Volatile.Write(ref _pending, 0);
            RaiseIdle();
        }
    }

    private void RaiseIdle()
    {
        try { Idle?.Invoke(); } catch (Exception ex) { Log.Error("TTS Idle handler failed", ex); }
    }

    private void TrySelectFriendlyVoice()
    {
        try
        {
            foreach (var v in _synth.GetInstalledVoices())
            {
                var info = v.VoiceInfo;
                if (v.Enabled && info.Culture.TwoLetterISOLanguageName == "en" &&
                    info.Gender == VoiceGender.Female)
                {
                    _synth.SelectVoice(info.Name);
                    return;
                }
            }
        }
        catch (Exception ex) { Log.Warn($"Voice selection skipped: {ex.Message}"); }
    }

    public void Dispose()
    {
        try
        {
            _synth.SpeakCompleted -= OnSpeakCompleted;
            _synth.SpeakAsyncCancelAll();
            _synth.Dispose();
        }
        catch { }
    }
}
