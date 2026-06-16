using Microsoft.Win32;

namespace Clicky.Core;

/// <summary>
/// Small persisted user settings under HKCU\Software\Clicky (onboarding flag,
/// chosen model). Survives restarts without a config file.
/// </summary>
public static class Settings
{
    private const string KeyPath = @"Software\Clicky";

    public static bool Onboarded
    {
        get => GetBool("Onboarded", false);
        set => SetValue("Onboarded", value ? "1" : "0");
    }

    public static string SelectedModel
    {
        get => GetString("SelectedModel", AppConfig.GeminiModel);
        set => SetValue("SelectedModel", value);
    }

    public static string SelectedBrain
    {
        get => GetString("SelectedBrain", AppConfig.LlmProvider);
        set => SetValue("SelectedBrain", value);
    }

    private static string GetString(string name, string fallback)
    {
        try
        {
            using var k = Registry.CurrentUser.OpenSubKey(KeyPath);
            return k?.GetValue(name) as string ?? fallback;
        }
        catch { return fallback; }
    }

    private static bool GetBool(string name, bool fallback)
        => GetString(name, fallback ? "1" : "0") == "1";

    private static void SetValue(string name, string value)
    {
        try
        {
            using var k = Registry.CurrentUser.CreateSubKey(KeyPath);
            k.SetValue(name, value);
        }
        catch (Exception ex) { Log.Error($"Settings.Set {name} failed", ex); }
    }
}
