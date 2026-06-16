using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text.Json;
using Clicky.Core;

namespace Clicky.Audio.Stt;

/// <summary>
/// Speech-to-text via Groq's OpenAI-compatible audio endpoint
/// (whisper-large-v3-turbo) — very low latency. Audio is uploaded as a WAV.
/// </summary>
public sealed class GroqTranscriber : ITranscriber
{
    private static readonly HttpClient Http = new(new SocketsHttpHandler
    {
        PooledConnectionLifetime = TimeSpan.FromMinutes(10),
        EnableMultipleHttp2Connections = true,
        AutomaticDecompression = DecompressionMethods.All,
    })
    { Timeout = TimeSpan.FromSeconds(30), DefaultRequestVersion = HttpVersion.Version20 };

    private readonly string _apiKey = AppConfig.GroqApiKey;
    private readonly string _model = AppConfig.GroqSttModel;
    private readonly string _baseUrl = AppConfig.GroqBaseUrl.TrimEnd('/');

    public Task WarmupAsync(CancellationToken ct = default) => Task.CompletedTask;

    public async Task<string> TranscribeAsync(byte[] pcm16, CancellationToken ct = default)
    {
        if (pcm16.Length == 0) return "";

        var wav = Wav.FromPcm16(pcm16);
        using var form = new MultipartFormDataContent();
        var file = new ByteArrayContent(wav);
        file.Headers.ContentType = new MediaTypeHeaderValue("audio/wav");
        form.Add(file, "file", "audio.wav");
        form.Add(new StringContent(_model), "model");
        form.Add(new StringContent("json"), "response_format");
        form.Add(new StringContent("en"), "language");
        form.Add(new StringContent("0"), "temperature");

        using var req = new HttpRequestMessage(HttpMethod.Post, $"{_baseUrl}/audio/transcriptions") { Content = form };
        req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", _apiKey);

        using var resp = await Http.SendAsync(req, ct);
        var payload = await resp.Content.ReadAsStringAsync(ct);
        if (!resp.IsSuccessStatusCode)
        {
            Log.Warn($"Groq STT {(int)resp.StatusCode}: {payload}");
            return "";
        }

        using var doc = JsonDocument.Parse(payload);
        return doc.RootElement.TryGetProperty("text", out var t) ? (t.GetString() ?? "").Trim() : "";
    }
}
