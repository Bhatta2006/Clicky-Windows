using System.IO;
using NAudio.Wave;
using Clicky.Core;

namespace Clicky.Audio;

/// <summary>
/// Microphone capture at 16 kHz mono PCM16 (the format local Whisper wants).
/// Records into an in-memory buffer between Start/Stop and reports a smoothed
/// RMS power level for the listening waveform.
/// </summary>
public sealed class AudioCapture : IDisposable
{
    public const int SampleRate = 16000;
    public const int Channels = 1;
    public const int BitsPerSample = 16;

    /// <summary>Smoothed 0..1 input level, raised on a background thread.</summary>
    public event Action<float>? PowerLevel;

    private readonly object _lock = new();
    private WaveInEvent? _waveIn;
    private MemoryStream? _buffer;
    private float _smoothedLevel;
    private volatile bool _recording;

    public bool IsRecording => _recording;

    public void StartRecording()
    {
        lock (_lock)
        {
            if (_recording) return;

            _buffer = new MemoryStream();
            _smoothedLevel = 0f;

            _waveIn = new WaveInEvent
            {
                WaveFormat = new WaveFormat(SampleRate, BitsPerSample, Channels),
                BufferMilliseconds = 50,
            };
            _waveIn.DataAvailable += OnData;
            _waveIn.RecordingStopped += OnStopped;

            try
            {
                _waveIn.StartRecording();
                _recording = true;
                Log.Info("Mic recording started.");
            }
            catch (Exception ex)
            {
                Log.Error("Failed to start mic", ex);
                Cleanup();
            }
        }
    }

    /// <summary>Stops recording and returns the captured PCM16 bytes (may be empty).</summary>
    public byte[] StopRecording()
    {
        WaveInEvent? toStop;
        lock (_lock)
        {
            if (!_recording) return Array.Empty<byte>();
            _recording = false;
            toStop = _waveIn;
        }

        try { toStop?.StopRecording(); }
        catch (Exception ex) { Log.Error("StopRecording failed", ex); }

        // Give the final DataAvailable callback a moment to flush.
        Thread.Sleep(60);

        lock (_lock)
        {
            var bytes = _buffer?.ToArray() ?? Array.Empty<byte>();
            Cleanup();
            Log.Info($"Mic recording stopped ({bytes.Length} bytes).");
            return bytes;
        }
    }

    private void OnData(object? sender, WaveInEventArgs e)
    {
        lock (_lock)
        {
            _buffer?.Write(e.Buffer, 0, e.BytesRecorded);
        }
        RaiseLevel(e.Buffer, e.BytesRecorded);
    }

    private void OnStopped(object? sender, StoppedEventArgs e)
    {
        if (e.Exception is not null) Log.Error("Recording stopped with error", e.Exception);
    }

    private void RaiseLevel(byte[] buffer, int count)
    {
        // RMS over the 16-bit samples → 0..1, smoothed for a calm waveform.
        long sumSquares = 0;
        int samples = count / 2;
        if (samples == 0) return;

        for (int i = 0; i + 1 < count; i += 2)
        {
            short s = (short)(buffer[i] | (buffer[i + 1] << 8));
            sumSquares += (long)s * s;
        }

        double rms = Math.Sqrt(sumSquares / (double)samples) / 32768.0;
        float level = (float)Math.Min(rms * 10.2, 1.0);
        _smoothedLevel = Math.Max(level, _smoothedLevel * 0.72f);

        try { PowerLevel?.Invoke(_smoothedLevel); }
        catch { /* listener errors must not kill the audio thread */ }
    }

    private void Cleanup()
    {
        if (_waveIn is not null)
        {
            _waveIn.DataAvailable -= OnData;
            _waveIn.RecordingStopped -= OnStopped;
            try { _waveIn.Dispose(); } catch { }
            _waveIn = null;
        }
        _buffer?.Dispose();
        _buffer = null;
    }

    public void Dispose()
    {
        lock (_lock) { _recording = false; Cleanup(); }
    }
}
