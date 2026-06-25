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

    public static string SelectedBrain
    {
        get => GetString("SelectedBrain", AppConfig.LlmProvider);
        set => SetValue("SelectedBrain", value);
    }

    public static string SelectedEyes
    {
        get => GetString("SelectedEyes", AppConfig.LlmProvider);
        set => SetValue("SelectedEyes", value);
    }

    /// <summary>Last chosen model for a given role and provider (stored as "Model_&lt;role&gt;_&lt;provider&gt;").
    /// Returns <paramref name="fallback"/> when none has been chosen yet.</summary>
    public static string GetModel(string role, string provider, string fallback)
        => GetString($"Model_{role}_{provider}", fallback);

    public static void SetModel(string role, string provider, string model)
        => SetValue($"Model_{role}_{provider}", model);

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
