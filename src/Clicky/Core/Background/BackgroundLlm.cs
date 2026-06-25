using System.ClientModel;
using Microsoft.Extensions.AI;
using OpenAI;

namespace Clicky.Core.Background;

/// <summary>
/// Builds the <see cref="IChatClient"/> the background fleet runs on. Mirrors
/// <see cref="Providers.CreateLlm"/> but targets Microsoft.Extensions.AI instead of the
/// foreground streaming <c>ILlmClient</c>: every brain (OpenRouter / Gemini / Nvidia /
/// Nebius / custom) is reached through one OpenAI-compatible endpoint, and the client is
/// wrapped with automatic <b>function invocation</b> so workers call real tools (structured
/// JSON) rather than emitting parseable text tags.
///
/// The foreground voice pipeline keeps using <see cref="GeminiClient"/> /
/// <see cref="OpenAiCompatibleClient"/> — this adapter is background-only.
/// </summary>
public static class BackgroundLlm
{
    // Gemini exposes an OpenAI-compatible surface, so all five brains share one code path.
    private const string GeminiOpenAiBaseUrl = "https://generativelanguage.googleapis.com/v1beta/openai";
    private const string NebiusBaseUrl = "https://api.tokenfactory.nebius.com/v1";

    /// <summary>
    /// Create a function-invoking chat client for the given brain. <paramref name="modelOverride"/>
    /// (the user's saved per-brain model) wins when non-empty. <paramref name="maxIterations"/> caps
    /// the reason→act→observe rounds inside a single run, replacing the old manual step loop.
    /// </summary>
    public static IChatClient Create(string brain, string? modelOverride = null, int? maxIterations = null)
    {
        brain = Providers.ResolveBrain(brain);
        var (baseUrl, apiKey, model) = brain switch
        {
            "gemini" => (GeminiOpenAiBaseUrl, AppConfig.GeminiApiKey, AppConfig.GeminiModel),
            "nvidia" => (AppConfig.NvidiaBaseUrl, AppConfig.NvidiaApiKey, AppConfig.NvidiaModel),
            "nebius" => (NebiusBaseUrl, AppConfig.NebiusApiKey, AppConfig.NebiusModel),
            "custom" => (AppConfig.CustomBaseUrl, AppConfig.CustomApiKey, AppConfig.CustomModel),
            _ => (AppConfig.OpenRouterBaseUrl, AppConfig.OpenRouterApiKey, AppConfig.OpenRouterModel),
        };
        if (!string.IsNullOrWhiteSpace(modelOverride)) model = modelOverride!;

        var openAi = new OpenAIClient(new ApiKeyCredential(string.IsNullOrEmpty(apiKey) ? "missing" : apiKey),
            new OpenAIClientOptions { Endpoint = new Uri(baseUrl) });

        IChatClient inner = openAi.GetChatClient(model).AsIChatClient();
        var client = new ChatClientBuilder(inner)
            .UseFunctionInvocation(configure: f =>
            {
                if (maxIterations is int m) f.MaximumIterationsPerRequest = m;
                // Surface a sanitised error to the model (which then adapts) rather than
                // leaking stack traces into the prompt.
                f.IncludeDetailedErrors = false;
            })
            .Build();

        Log.Info($"Background brain: {brain} ({model}) @ {baseUrl}");
        return client;
    }
}
