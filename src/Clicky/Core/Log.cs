using System.Diagnostics;

namespace Clicky.Core;

/// <summary>
/// Minimal logging shim. Writes to the debugger/trace output (visible under
/// a debugger or DebugView) since the app runs as a WinExe with no console.
/// Swap for a real logger later without touching call sites.
/// </summary>
public static class Log
{
    public static void Info(string message) => Write("INFO", message);
    public static void Warn(string message) => Write("WARN", message);
    public static void Error(string message) => Write("ERROR", message);

    public static void Error(string message, Exception ex) =>
        Write("ERROR", $"{message} :: {ex.GetType().Name}: {ex.Message}");

    private static void Write(string level, string message)
    {
        var line = $"[Clicky {DateTime.Now:HH:mm:ss}] {level}: {message}";
        Trace.WriteLine(line);
    }
}
