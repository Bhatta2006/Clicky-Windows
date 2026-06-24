using System.IO;

namespace Clicky.Core;

/// <summary>
/// Loads configuration from a .env file (searched next to the executable and
/// up the directory tree) plus process environment variables. Values are read
/// once at startup. Missing keys fall back to sensible defaults.
/// </summary>
public static class AppConfig
{
    private static readonly Dictionary<string, string> _values =
        new(StringComparer.OrdinalIgnoreCase);

    public static void Load()
    {
        var envPath = FindEnvFile();
        if (envPath is not null)
        {
            ParseEnvFile(envPath);
            Log.Info($"Loaded config from {envPath}");
        }
        else
        {
            Log.Warn("No .env file found — relying on process environment + defaults.");
        }
    }

    // ── Brain (LLM) selection ──────────────────────────────────────────────────
    /// <summary>openrouter | gemini | custom  (default openrouter).</summary>
    public static string LlmProvider => Get("LLM_PROVIDER", "openrouter").Trim().ToLowerInvariant();

    public static string GeminiApiKey => Get("GEMINI_API_KEY", "");
    public static string GeminiModel  => Get("GEMINI_MODEL", "gemini-2.0-flash");

    public static string OpenRouterApiKey => Get("OPENROUTER_API_KEY", "");
    // A fast, vision-capable default model on OpenRouter.
    public static string OpenRouterModel => Get("OPENROUTER_MODEL", "google/gemini-2.0-flash-001");
    public static string OpenRouterBaseUrl => Get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1");

    // A generic OpenAI-compatible "custom" provider (any vendor with /chat/completions).
    public static string CustomApiKey => Get("API_KEY_FROM_CUSTOM_PROVIDER", "");
    public static string CustomBaseUrl => Get("CUSTOM_PROVIDER_BASE_URL", "");
    public static string CustomModel => Get("CUSTOM_PROVIDER_MODEL", "");

    // Nvidia NIM — OpenAI-compatible (/v1/chat/completions). Paste a key in .env.
    public static string NvidiaApiKey => Get("NVIDIA_API_KEY", "");
    public static string NvidiaModel => Get("NVIDIA_MODEL", "moonshotai/kimi-k2.6");
    public static string NvidiaBaseUrl => Get("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1");

    // Nebius AI Studio — OpenAI-compatible (/v1/chat/completions).
    public static string NebiusApiKey => Get("NEBIUS_API_KEY", "");
    public static string NebiusModel  => Get("NEBIUS_MODEL", "");

    /// <summary>Optional Cloudflare Worker proxy base URL. Empty = call Gemini directly.</summary>
    public static string WorkerBaseUrl => Get("WORKER_BASE_URL", "");

    // ── STT selection ───────────────────────────────────────────────────────────
    /// <summary>groq | whisper  (default groq; falls back to local whisper if no key).</summary>
    public static string SttProvider => Get("STT_PROVIDER", "groq").Trim().ToLowerInvariant();
    public static string GroqApiKey => Get("GROQ_API_KEY", "");
    public static string GroqSttModel => Get("GROQ_STT_MODEL", "whisper-large-v3-turbo");
    public static string GroqBaseUrl => Get("GROQ_BASE_URL", "https://api.groq.com/openai/v1");

    public static string WhisperModel => Get("FASTER_WHISPER_MODEL", "base.en");
    public static string WhisperModelDir => Get(
        "WHISPER_MODEL_DIR",
        Path.Combine(AppContext.BaseDirectory, "models"));

    // ── TTS selection ───────────────────────────────────────────────────────────
    /// <summary>sarvam | sapi  (default sarvam; falls back to SAPI if no key).</summary>
    public static string TtsProvider => Get("TTS_PROVIDER", "sarvam").Trim().ToLowerInvariant();
    public static string SarvamApiKey => Get("SARVAM_API_KEY", "");
    public static string SarvamModel => Get("SARVAM_MODEL", "bulbul:v2");
    public static string SarvamSpeaker => Get("SARVAM_SPEAKER", "anushka");
    public static string SarvamLanguage => Get("SARVAM_LANGUAGE", "en-IN");
    public static string SarvamBaseUrl => Get("SARVAM_BASE_URL", "https://api.sarvam.ai");

    public static string TtsVoice => Get("TTS_VOICE", "en-US-AriaNeural");

    public static int MaxHistoryExchanges => GetInt("MAX_HISTORY_EXCHANGES", 10);

    // ── Background agents ────────────────────────────────────────────────────────
    /// <summary>Sandbox root for headless background tasks (default: Documents\ClickyWorkspace).</summary>
    public static string WorkspaceDir => Get(
        "CLICKY_WORKSPACE_DIR",
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), "ClickyWorkspace"));

    /// <summary>Max worker agents running concurrently within one wave.</summary>
    public static int BgMaxParallel => GetInt("CLICKY_BG_MAX_PARALLEL", 3);

    /// <summary>Max reason→act→observe steps a single worker may take on a subtask.</summary>
    public static int BgMaxSteps => GetInt("CLICKY_BG_MAX_STEPS", 24);

    /// <summary>When true, background workers ask the user before running risky shell commands.</summary>
    public static bool BgConfirmRisky =>
        Get("CLICKY_BG_CONFIRM_RISKY", "true").Trim().ToLowerInvariant() != "false";

    /// <summary>Which brains have a usable API key (for the panel selector).</summary>
    public static IEnumerable<string> AvailableBrains()
    {
        if (!string.IsNullOrEmpty(OpenRouterApiKey)) yield return "openrouter";
        if (!string.IsNullOrEmpty(GeminiApiKey)) yield return "gemini";
        if (!string.IsNullOrEmpty(NvidiaApiKey)) yield return "nvidia";
        if (!string.IsNullOrEmpty(NebiusApiKey)) yield return "nebius";
        if (!string.IsNullOrEmpty(CustomApiKey) && !string.IsNullOrEmpty(CustomBaseUrl)) yield return "custom";
    }

    /// <summary>
    /// Suggested model ids for the panel's model picker, per brain. The brain's
    /// configured default (from .env) is always listed first. Clicky's screen
    /// pointing needs a vision-capable model — the Nvidia entries below all
    /// accept images.
    /// </summary>
    public static IReadOnlyList<string> ModelsFor(string brain) => brain switch
    {
        "nvidia" => WithDefaultFirst(NvidiaModel,
            "moonshotai/kimi-k2.6",
            "meta/llama-3.2-90b-vision-instruct",
            "meta/llama-4-maverick-17b-128e-instruct",
            "google/gemma-3-27b-it"),
        "openrouter" => WithDefaultFirst(OpenRouterModel,
            "google/gemini-2.0-flash-001",
            "anthropic/claude-3.5-sonnet",
            "openai/gpt-4o"),
        "gemini" => WithDefaultFirst(GeminiModel,
            "gemini-2.0-flash",
            "gemini-1.5-pro",
            "gemini-1.5-flash"),
        "nebius" => WithDefaultFirst(NebiusModel),
        "custom" => WithDefaultFirst(CustomModel),
        _ => Array.Empty<string>(),
    };

    private static IReadOnlyList<string> WithDefaultFirst(string preferred, params string[] rest)
    {
        var list = new List<string>();
        if (!string.IsNullOrWhiteSpace(preferred)) list.Add(preferred.Trim());
        foreach (var m in rest)
            if (!string.IsNullOrWhiteSpace(m) && !list.Contains(m)) list.Add(m);
        return list;
    }

    // ── Raw accessors ────────────────────────────────────────────────────────
    public static string Get(string key, string fallback = "")
    {
        if (_values.TryGetValue(key, out var v) && !string.IsNullOrEmpty(v))
            return v;
        var env = Environment.GetEnvironmentVariable(key);
        return string.IsNullOrEmpty(env) ? fallback : env;
    }

    /// <summary>
    /// Update a config value at runtime (e.g. from the panel UI). The new value
    /// is stored in-memory only — it does NOT persist to the .env file.
    /// </summary>
    public static void Set(string key, string value) => _values[key] = value;

    public static int GetInt(string key, int fallback)
        => int.TryParse(Get(key, ""), out var n) ? n : fallback;

    // ── Internals ────────────────────────────────────────────────────────────
    private static string? FindEnvFile()
    {
        // 1) Next to the binary (csproj copies it there in dev runs).
        var beside = Path.Combine(AppContext.BaseDirectory, ".env");
        if (File.Exists(beside)) return beside;

        // 2) Walk up from the binary looking for a .env (covers bin/Debug/... layouts).
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        for (int i = 0; i < 8 && dir is not null; i++, dir = dir.Parent)
        {
            var candidate = Path.Combine(dir.FullName, ".env");
            if (File.Exists(candidate)) return candidate;
        }
        return null;
    }

    private static void ParseEnvFile(string path)
    {
        foreach (var raw in File.ReadAllLines(path))
        {
            var line = raw.Trim();
            if (line.Length == 0 || line.StartsWith('#')) continue;

            var eq = line.IndexOf('=');
            if (eq <= 0) continue;

            var key = line[..eq].Trim();
            var value = line[(eq + 1)..].Trim();

            // Strip matching surrounding quotes.
            if (value.Length >= 2 &&
                ((value[0] == '"' && value[^1] == '"') ||
                 (value[0] == '\'' && value[^1] == '\'')))
            {
                value = value[1..^1];
            }

            _values[key] = value;
        }
    }
}
