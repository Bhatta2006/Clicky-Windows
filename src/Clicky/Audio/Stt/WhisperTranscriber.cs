using System.IO;
using System.Net.Http;
using System.Text;
using Whisper.net;
using Clicky.Core;

namespace Clicky.Audio.Stt;

/// <summary>
/// Local speech-to-text via Whisper.net (whisper.cpp). The ggml model is
/// downloaded once into the configured model dir and cached. Runs fully offline
/// after the first download — no audio leaves the machine.
/// </summary>
public sealed class WhisperTranscriber : ITranscriber, IDisposable
{
    private readonly string _modelName;       // e.g. "base.en"
    private readonly string _modelDir;
    private readonly SemaphoreSlim _initLock = new(1, 1);

    private WhisperFactory? _factory;
    private bool _ready;

    public WhisperTranscriber()
    {
        _modelName = AppConfig.WhisperModel;
        _modelDir = AppConfig.WhisperModelDir;
    }

    private string ModelPath => Path.Combine(_modelDir, $"ggml-{_modelName}.bin");
    private string ModelUrl =>
        $"https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{_modelName}.bin";

    public async Task WarmupAsync(CancellationToken ct = default)
    {
        if (_ready) return;
        await _initLock.WaitAsync(ct);
        try
        {
            if (_ready) return;

            Directory.CreateDirectory(_modelDir);
            if (!File.Exists(ModelPath))
            {
                Log.Info($"Downloading Whisper model {_modelName} (first run, this may take a bit)…");
                await DownloadModelAsync(ct);
                Log.Info("Whisper model downloaded.");
            }

            _factory = WhisperFactory.FromPath(ModelPath);
            _ready = true;
            Log.Info($"Whisper ready ({_modelName}).");
        }
        finally
        {
            _initLock.Release();
        }
    }

    public async Task<string> TranscribeAsync(byte[] pcm16, CancellationToken ct = default)
    {
        if (pcm16.Length == 0) return "";
        await WarmupAsync(ct);
        if (_factory is null) return "";

        var wav = Wav.FromPcm16(pcm16);
        using var wavStream = new MemoryStream(wav);

        using var processor = _factory.CreateBuilder()
            .WithLanguage("en")
            .Build();

        var sb = new StringBuilder();
        await foreach (var segment in processor.ProcessAsync(wavStream, ct))
            sb.Append(segment.Text);

        return sb.ToString().Trim();
    }

    private async Task DownloadModelAsync(CancellationToken ct)
    {
        using var http = new HttpClient { Timeout = TimeSpan.FromMinutes(10) };
        using var resp = await http.GetAsync(ModelUrl, HttpCompletionOption.ResponseHeadersRead, ct);
        resp.EnsureSuccessStatusCode();

        var tmp = ModelPath + ".part";
        await using (var src = await resp.Content.ReadAsStreamAsync(ct))
        await using (var dst = File.Create(tmp))
            await src.CopyToAsync(dst, ct);

        if (File.Exists(ModelPath)) File.Delete(ModelPath);
        File.Move(tmp, ModelPath);
    }

    public void Dispose()
    {
        _factory?.Dispose();
        _initLock.Dispose();
    }
}
