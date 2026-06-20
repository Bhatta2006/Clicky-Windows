using System.Collections.Concurrent;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using NAudio.Wave;
using Clicky.Core;

namespace Clicky.Audio.Tts;

/// <summary>
/// Neural TTS via Sarvam (bulbul). Two-stage pipeline for low latency: a synth
/// worker turns queued sentences into audio while a playback worker plays them
/// gaplessly, so speech starts as soon as the first sentence is ready.
/// </summary>
public sealed class SarvamTts : ITextToSpeech, IDisposable
{
    private static readonly HttpClient Http = new(new SocketsHttpHandler
    {
        PooledConnectionLifetime = TimeSpan.FromMinutes(10),
        EnableMultipleHttp2Connections = true,
        AutomaticDecompression = DecompressionMethods.All,
    })
    { Timeout = TimeSpan.FromSeconds(30), DefaultRequestVersion = HttpVersion.Version20 };

    private readonly string _apiKey = AppConfig.SarvamApiKey;
    private readonly string _model = AppConfig.SarvamModel;
    private readonly string _speaker = AppConfig.SarvamSpeaker;
    private readonly string _lang = AppConfig.SarvamLanguage;
    private readonly string _url = AppConfig.SarvamBaseUrl.TrimEnd('/') + "/text-to-speech";

    private readonly BlockingCollection<string> _sentences = new();
    private readonly BlockingCollection<byte[]> _audio = new();
    private readonly Thread _synthThread;
    private readonly Thread _playThread;
    private readonly object _gate = new();

    private WaveOutEvent? _currentOut;
    private int _pending;
    private volatile bool _disposed;
    private long _generation;   // bumped on Stop() to drop stale work

    public event Action? Idle;
    public bool IsBusy => Volatile.Read(ref _pending) > 0;

    public SarvamTts()
    {
        _synthThread = new Thread(SynthLoop) { IsBackground = true, Name = "SarvamSynth" };
        _playThread = new Thread(PlayLoop) { IsBackground = true, Name = "SarvamPlay" };
        _synthThread.Start();
        _playThread.Start();
    }

    public void Enqueue(string text)
    {
        var t = text?.Trim();
        if (string.IsNullOrEmpty(t) || _disposed) return;
        Interlocked.Increment(ref _pending);
        _sentences.Add(t);
    }

    public void Stop()
    {
        Interlocked.Increment(ref _generation);
        while (_sentences.TryTake(out _)) { }
        while (_audio.TryTake(out _)) { }
        lock (_gate) { try { _currentOut?.Stop(); } catch { } }
        Interlocked.Exchange(ref _pending, 0);
    }

    // ── synth worker ────────────────────────────────────────────────────────────
    private void SynthLoop()
    {
        foreach (var sentence in _sentences.GetConsumingEnumerable())
        {
            long gen = Interlocked.Read(ref _generation);
            try
            {
                var wav = SynthesizeAsync(sentence).GetAwaiter().GetResult();
                if (gen != Interlocked.Read(ref _generation)) { Decrement(); continue; } // stale
                if (wav is { Length: > 0 }) _audio.Add(wav);
                else Decrement();
            }
            catch (Exception ex)
            {
                Log.Error("Sarvam synth failed", ex);
                Decrement();
            }
        }
    }

    private async Task<byte[]?> SynthesizeAsync(string text)
    {
        var body = new JsonObject
        {
            ["inputs"] = new JsonArray(text),
            ["target_language_code"] = _lang,
            ["speaker"] = _speaker,
            ["model"] = _model,
            ["speech_sample_rate"] = 22050,
            ["enable_preprocessing"] = true,
        };

        using var req = new HttpRequestMessage(HttpMethod.Post, _url)
        {
            Content = new StringContent(body.ToJsonString(), Encoding.UTF8, "application/json"),
        };
        req.Headers.TryAddWithoutValidation("api-subscription-key", _apiKey);

        using var resp = await Http.SendAsync(req);
        var payload = await resp.Content.ReadAsStringAsync();
        if (!resp.IsSuccessStatusCode)
        {
            Log.Warn($"Sarvam TTS {(int)resp.StatusCode}: {Truncate(payload, 200)}");
            return null;
        }

        using var doc = JsonDocument.Parse(payload);
        if (!doc.RootElement.TryGetProperty("audios", out var audios) || audios.GetArrayLength() == 0)
            return null;
        return Convert.FromBase64String(audios[0].GetString() ?? "");
    }

    // ── playback worker ───────────────────────────────────────────────────────────
    private void PlayLoop()
    {
        foreach (var wav in _audio.GetConsumingEnumerable())
        {
            try { PlayWav(wav); }
            catch (Exception ex) { Log.Error("Sarvam playback failed", ex); }
            finally { Decrement(); }
        }
    }

    private void PlayWav(byte[] wav)
    {
        using var ms     = new MemoryStream(wav);
        using var reader = new WaveFileReader(ms);

        // DesiredLatency = 100ms: smaller buffers mean audio starts faster and
        // PlaybackStopped fires closer to the true end of audio output.
        // The default 300ms causes both a start delay and a 200ms end clip.
        using var outDev = new WaveOutEvent { DesiredLatency = 100 };
        var done = new ManualResetEventSlim(false);
        outDev.PlaybackStopped += (_, _) => done.Set();
        outDev.Init(reader);

        lock (_gate) { _currentOut = outDev; }
        outDev.Play();
        done.Wait();

        // PlaybackStopped fires when the managed buffer is consumed, but the
        // audio hardware still holds ~DesiredLatency ms of samples in its own
        // output buffer.  Disposing immediately kills that tail.  Sleep long
        // enough for the hardware to drain before we release the device.
        Thread.Sleep(120);

        lock (_gate) { if (ReferenceEquals(_currentOut, outDev)) _currentOut = null; }
    }

    private void Decrement()
    {
        if (Interlocked.Decrement(ref _pending) <= 0)
        {
            Volatile.Write(ref _pending, 0);
            try { Idle?.Invoke(); } catch (Exception ex) { Log.Error("TTS Idle handler", ex); }
        }
    }

    private static string Truncate(string s, int n) => s.Length <= n ? s : s[..n] + "…";

    public void Dispose()
    {
        _disposed = true;
        Stop();
        _sentences.CompleteAdding();
        _audio.CompleteAdding();
    }
}
