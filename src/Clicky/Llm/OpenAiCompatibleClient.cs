using System.IO;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Clicky.Core;

namespace Clicky.Llm;

/// <summary>
/// Streaming client for any OpenAI-compatible /chat/completions endpoint
/// (OpenRouter, Groq, OpenAI, or a custom provider). Vision-capable via
/// image_url data URLs. Tuned for low latency: one pooled HTTP/2 client,
/// response-headers-read streaming, token deltas surfaced as they arrive.
/// </summary>
public sealed class OpenAiCompatibleClient : ILlmClient
{
    private static readonly HttpClient Http = BuildHttp();

    private readonly string _baseUrl;
    private readonly string _apiKey;
    private readonly string _provider;

    public string Model { get; set; }

    public OpenAiCompatibleClient(string baseUrl, string apiKey, string model, string provider)
    {
        _baseUrl = baseUrl.TrimEnd('/');
        _apiKey = apiKey;
        _provider = provider;
        Model = model;
    }

    private static HttpClient BuildHttp()
    {
        var handler = new SocketsHttpHandler
        {
            PooledConnectionLifetime = TimeSpan.FromMinutes(10),
            PooledConnectionIdleTimeout = TimeSpan.FromMinutes(2),
            EnableMultipleHttp2Connections = true,
            AutomaticDecompression = DecompressionMethods.All,
        };
        return new HttpClient(handler)
        {
            Timeout = TimeSpan.FromSeconds(60),
            DefaultRequestVersion = HttpVersion.Version20,
            DefaultVersionPolicy = HttpVersionPolicy.RequestVersionOrLower,
        };
    }

    public async Task<string> StreamChatAsync(
        string userText, IReadOnlyList<LlmImage> images, IReadOnlyList<ChatMessage> history,
        string systemPrompt, Action<string> onDelta, CancellationToken ct)
    {
        var body = BuildBody(userText, images, history, systemPrompt);
        Log.Info($"LLM request → {_provider} '{Model}' @ {_baseUrl} (images: {images.Count})");

        using var resp = await SendWithReasoningFallbackAsync(body, ct);
        if (!resp.IsSuccessStatusCode)
        {
            var err = await resp.Content.ReadAsStringAsync(ct);
            throw new HttpRequestException($"{_provider} {(int)resp.StatusCode}: {Truncate(err, 300)}");
        }

        await using var stream = await resp.Content.ReadAsStreamAsync(ct);
        using var reader = new StreamReader(stream, Encoding.UTF8);

        var full = new StringBuilder();
        string? line;
        while ((line = await reader.ReadLineAsync(ct)) is not null)
        {
            if (!line.StartsWith("data:", StringComparison.Ordinal)) continue;
            var json = line[5..].Trim();
            if (json is "[DONE]" or "") { if (json == "[DONE]") break; continue; }

            var delta = ExtractDeltaText(json);
            if (!string.IsNullOrEmpty(delta)) { full.Append(delta); onDelta(delta); }
        }
        return full.ToString();
    }

    // POST the request body. Returns the response with headers read (body still streaming).
    private async Task<HttpResponseMessage> SendOnceAsync(JsonObject body, CancellationToken ct)
    {
        using var req = new HttpRequestMessage(HttpMethod.Post, $"{_baseUrl}/chat/completions")
        {
            Content = new StringContent(body.ToJsonString(), Encoding.UTF8, "application/json"),
        };
        req.Headers.TryAddWithoutValidation("Authorization", $"Bearer {_apiKey}");
        if (_provider == "openrouter")
        {
            req.Headers.TryAddWithoutValidation("HTTP-Referer", "https://github.com/clicky-windows");
            req.Headers.TryAddWithoutValidation("X-Title", "Clicky for Windows");
        }
        return await Http.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, ct);
    }

    // We ask OpenRouter to turn reasoning OFF for speed, but a few models make it
    // mandatory and answer 400. In that case we transparently retry with reasoning
    // left on, so a model choice never breaks the whole reply.
    private async Task<HttpResponseMessage> SendWithReasoningFallbackAsync(JsonObject body, CancellationToken ct)
    {
        var resp = await SendOnceAsync(body, ct);
        if (resp.StatusCode == HttpStatusCode.BadRequest && body.ContainsKey("reasoning"))
        {
            var err = await resp.Content.ReadAsStringAsync(ct);
            resp.Dispose();
            if (err.Contains("reasoning", StringComparison.OrdinalIgnoreCase))
            {
                Log.Warn("Model requires reasoning — retrying with it enabled.");
                body.Remove("reasoning");
                return await SendOnceAsync(body, ct);
            }
            throw new HttpRequestException($"{_provider} 400: {Truncate(err, 300)}");
        }
        return resp;
    }

    private JsonObject BuildBody(
        string userText, IReadOnlyList<LlmImage> images, IReadOnlyList<ChatMessage> history, string systemPrompt)
    {
        var messages = new JsonArray
        {
            new JsonObject { ["role"] = "system", ["content"] = systemPrompt },
        };

        foreach (var m in history)
            messages.Add(new JsonObject { ["role"] = m.Role == "assistant" ? "assistant" : "user", ["content"] = m.Content });

        var content = new JsonArray();
        foreach (var img in images)
        {
            content.Add(new JsonObject { ["type"] = "text", ["text"] = img.Label });
            content.Add(new JsonObject
            {
                ["type"] = "image_url",
                ["image_url"] = new JsonObject
                {
                    ["url"] = $"data:{img.Mime};base64,{Convert.ToBase64String(img.Bytes)}",
                },
            });
        }
        content.Add(new JsonObject { ["type"] = "text", ["text"] = userText });
        messages.Add(new JsonObject { ["role"] = "user", ["content"] = content });

        var body = new JsonObject
        {
            ["model"] = Model,
            ["stream"] = true,
            // Generous cap so a long action tag (e.g. a many-point [DRAW:CURVE] route)
            // is never truncated mid-tag — that's what makes Clicky "say it but not do it".
            ["max_tokens"] = 2048,
            // Lower temperature → far more consistent at emitting action tags when asked.
            ["temperature"] = 0.4,
            ["messages"] = messages,
        };

        // Nvidia/Kimi emit chain-of-thought by default; disable it so reasoning
        // tokens don't leak into the spoken reply or the pointing parser.
        if (_provider == "nvidia")
            body["chat_template_kwargs"] = new JsonObject { ["thinking"] = false };

        // OpenRouter: turn reasoning off. Reasoning models (e.g. GLM-4.5V) otherwise
        // spend 20-40s emitting hidden thinking tokens before the first spoken word.
        // SendWithReasoningFallbackAsync retries without this if a model rejects it.
        if (_provider == "openrouter")
            body["reasoning"] = new JsonObject { ["enabled"] = false };

        return body;
    }

    private static string? ExtractDeltaText(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            var choices = doc.RootElement.GetProperty("choices");
            if (choices.GetArrayLength() == 0) return null;
            var delta = choices[0].GetProperty("delta");
            return delta.TryGetProperty("content", out var c) ? c.GetString() : null;
        }
        catch { return null; }
    }

    private static string Truncate(string s, int max) => s.Length <= max ? s : s[..max] + "…";
}
