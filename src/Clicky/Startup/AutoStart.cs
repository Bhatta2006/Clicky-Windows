using Microsoft.Win32;
using Clicky.Core;

namespace Clicky.Startup;

/// <summary>
/// Manages "start with Windows" via the per-user Run key
/// (HKCU\Software\Microsoft\Windows\CurrentVersion\Run). No admin rights needed,
/// mirrors how Hey Clicky registers itself as a login item on macOS.
/// </summary>
public static class AutoStart
{
    private const string RunKeyPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string ValueName = "Clicky";

    private static string ExecutablePath
    {
        get
        {
            // Path to the running .exe (Environment.ProcessPath is exact under .NET 6+).
            var path = Environment.ProcessPath;
            return string.IsNullOrEmpty(path)
                ? System.Diagnostics.Process.GetCurrentProcess().MainModule?.FileName ?? ""
                : path;
        }
    }

    public static bool IsEnabled()
    {
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(RunKeyPath, writable: false);
            var value = key?.GetValue(ValueName) as string;
            return !string.IsNullOrEmpty(value);
        }
        catch (Exception ex)
        {
            Log.Error("AutoStart.IsEnabled failed", ex);
            return false;
        }
    }

    public static void Enable()
    {
        try
        {
            using var key = Registry.CurrentUser.CreateSubKey(RunKeyPath, writable: true);
            key.SetValue(ValueName, $"\"{ExecutablePath}\"");
            Log.Info("AutoStart enabled.");
        }
        catch (Exception ex)
        {
            Log.Error("AutoStart.Enable failed", ex);
        }
    }

    public static void Disable()
    {
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(RunKeyPath, writable: true);
            key?.DeleteValue(ValueName, throwOnMissingValue: false);
            Log.Info("AutoStart disabled.");
        }
        catch (Exception ex)
        {
            Log.Error("AutoStart.Disable failed", ex);
        }
    }

    public static void Toggle() { if (IsEnabled()) Disable(); else Enable(); }
}
