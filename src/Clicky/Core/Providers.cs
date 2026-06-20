using Clicky.Audio.Stt;
using Clicky.Audio.Tts;
using Clicky.Llm;

namespace Clicky.Core;

/// <summary>
/// Constructs the swappable brain (LLM), STT, and TTS providers from config,
/// with graceful fallback when a selected provider has no API key.
///   Brain default: OpenRouter (also Gemini or a custom OpenAI-compatible provider)
///   STT default:   Groq (falls back to local Whisper)
///   TTS default:   Sarvam (falls back to Windows SAPI)
/// </summary>
public static class Providers
{
    public static ILlmClient CreateLlm(string brain)
    {
        brain = ResolveBrain(brain);
        var client = brain switch
        {
            "gemini" => (ILlmClient)new GeminiClient(),
            "nvidia" => new OpenAiCompatibleClient(AppConfig.NvidiaBaseUrl, AppConfig.NvidiaApiKey, AppConfig.NvidiaModel, "nvidia"),
            "nebius" => new OpenAiCompatibleClient("https://api.tokenfactory.nebius.com/v1", AppConfig.NebiusApiKey, AppConfig.NebiusModel, "nebius"),
            "custom" => new OpenAiCompatibleClient(AppConfig.CustomBaseUrl, AppConfig.CustomApiKey, AppConfig.CustomModel, "custom"),
            _ => new OpenAiCompatibleClient(AppConfig.OpenRouterBaseUrl, AppConfig.OpenRouterApiKey, AppConfig.OpenRouterModel, "openrouter"),
        };
        Log.Info($"Brain: {brain} ({client.Model})");
        return client;
    }

    public static string ResolveBrain(string requested)
    {
        var available = AppConfig.AvailableBrains().ToList();
        if (available.Contains(requested)) return requested;
        var fallback = available.FirstOrDefault() ?? requested;
        if (fallback != requested) Log.Warn($"Brain '{requested}' has no key — using '{fallback}'.");
        return fallback;
    }

    public static ITranscriber CreateStt()
    {
        var p = AppConfig.SttProvider;
        bool hasGroq = !string.IsNullOrEmpty(AppConfig.GroqApiKey);

        if (p == "whisper") { Log.Info("STT: local Whisper"); return new WhisperTranscriber(); }
        if (hasGroq) { Log.Info("STT: Groq"); return new GroqTranscriber(); }

        Log.Warn("STT: no Groq key — using local Whisper.");
        return new WhisperTranscriber();
    }

    public static ITextToSpeech CreateTts()
    {
        var p = AppConfig.TtsProvider;
        bool hasSarvam = !string.IsNullOrEmpty(AppConfig.SarvamApiKey);

        if (p == "sapi") { Log.Info("TTS: Windows SAPI"); return new SapiTts(); }
        if (hasSarvam) { Log.Info("TTS: Sarvam"); return new SarvamTts(); }

        Log.Warn("TTS: no Sarvam key — using Windows SAPI.");
        return new SapiTts();
    }
}
