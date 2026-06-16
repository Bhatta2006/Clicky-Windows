using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Clicky.Core;

namespace Clicky.Llm;

/// <summary>
/// Streaming Gemini vision client. Calls generativelanguage.googleapis.com
/// :streamGenerateContent?alt=sse directly with the API key, or routes through a
/// Cloudflare Worker (<c>WORKER_BASE_URL</c>/chat) when configured.
/// </summary>
public sealed class GeminiClient : ILlmClient
{
    private static readonly HttpClient Http = new()
    {
        Timeout = TimeSpan.FromSeconds(60),
    };

    private readonly string _apiKey;
    private readonly string _workerBaseUrl;

    public string Model { get; set; }

    public GeminiClient()
    {
        _apiKey = AppConfig.GeminiApiKey;
        _workerBaseUrl = AppConfig.WorkerBaseUrl;
        Model = AppConfig.GeminiModel;
    }

    public async Task<string> StreamChatAsync(
        string userText,
        IReadOnlyList<LlmImage> images,
        IReadOnlyList<ChatMessage> history,
        string systemPrompt,
        Action<string> onDelta,
        CancellationToken ct)
    {
        var url = BuildUrl();
        var body = BuildRequestBody(userText, images, history, systemPrompt);

        using var req = new HttpRequestMessage(HttpMethod.Post, url)
        {
            Content = new StringContent(body.ToJsonString(), Encoding.UTF8, "application/json"),
        };
        req.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("text/event-stream"));

        using var resp = await Http.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, ct);
        if (!resp.IsSuccessStatusCode)
        {
            var err = await resp.Content.ReadAsStringAsync(ct);
            throw new HttpRequestException($"Gemini {(int)resp.StatusCode}: {Truncate(err, 300)}");
        }

        await using var stream = await resp.Content.ReadAsStreamAsync(ct);
        using var reader = new StreamReader(stream, Encoding.UTF8);

        var full = new StringBuilder();
        string? line;
        while ((line = await reader.ReadLineAsync(ct)) is not null)
        {
            if (line.Length == 0) continue;
            if (!line.StartsWith("data:", StringComparison.Ordinal)) continue;

            var json = line[5..].Trim();
            if (json is "[DONE]" or "") continue;

            string? delta = ExtractText(json);
            if (!string.IsNullOrEmpty(delta))
            {
                full.Append(delta);
                onDelta(delta);
            }
        }

        return full.ToString();
    }

    // ── Request building ─────────────────────────────────────────────────────
    private string BuildUrl() =>
        string.IsNullOrEmpty(_workerBaseUrl)
            ? $"https://generativelanguage.googleapis.com/v1beta/models/{Model}:streamGenerateContent?alt=sse&key={_apiKey}"
            : $"{_workerBaseUrl.TrimEnd('/')}/chat";

    private static JsonObject BuildRequestBody(
        string userText,
        IReadOnlyList<LlmImage> images,
        IReadOnlyList<ChatMessage> history,
        string systemPrompt)
    {
        var contents = new JsonArray();

        foreach (var msg in history)
        {
            contents.Add(new JsonObject
            {
                ["role"] = msg.Role == "assistant" ? "model" : "user",
                ["parts"] = new JsonArray(new JsonObject { ["text"] = msg.Content }),
            });
        }

        var parts = new JsonArray();
        foreach (var img in images)
        {
            parts.Add(new JsonObject
            {
                ["inline_data"] = new JsonObject
                {
                    ["mime_type"] = img.Mime,
                    ["data"] = Convert.ToBase64String(img.Bytes),
                },
            });
            parts.Add(new JsonObject { ["text"] = img.Label });
        }
        parts.Add(new JsonObject { ["text"] = userText });

        contents.Add(new JsonObject { ["role"] = "user", ["parts"] = parts });

        return new JsonObject
        {
            ["system_instruction"] = new JsonObject
            {
                ["parts"] = new JsonArray(new JsonObject { ["text"] = systemPrompt }),
            },
            ["contents"] = contents,
            ["generationConfig"] = new JsonObject
            {
                ["maxOutputTokens"] = 1024,
                ["temperature"] = 0.7,
            },
        };
    }

    // ── Response parsing ─────────────────────────────────────────────────────
    private static string? ExtractText(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            if (!doc.RootElement.TryGetProperty("candidates", out var cands) ||
                cands.ValueKind != JsonValueKind.Array || cands.GetArrayLength() == 0)
                return null;

            var sb = new StringBuilder();
            foreach (var part in cands[0].GetProperty("content").GetProperty("parts").EnumerateArray())
            {
                if (part.TryGetProperty("text", out var t))
                    sb.Append(t.GetString());
            }
            return sb.Length == 0 ? null : sb.ToString();
        }
        catch (Exception ex)
        {
            Log.Warn($"Gemini chunk parse skipped: {ex.Message}");
            return null;
        }
    }

    private static string Truncate(string s, int max) => s.Length <= max ? s : s[..max] + "…";
}
