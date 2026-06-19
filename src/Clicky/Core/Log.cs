using System.Diagnostics;
using System.IO;

namespace Clicky.Core;

/// <summary>
/// Lightweight logger. Writes to a rolling log file under
/// %LOCALAPPDATA%\Clicky\clicky.log (open it from the tray's "Open Logs" item)
/// and mirrors every line to the debugger/Trace output. The app is a WinExe
/// with no console, so the file is how you see what happened after a run.
/// </summary>
public static class Log
{
    private static readonly object Gate = new();
    private const long MaxBytes = 2 * 1024 * 1024; // roll at ~2 MB
    private const int MaxRecent = 200;
    private static readonly List<string> _recent = new(MaxRecent);

    /// <summary>Absolute path of the active log file.</summary>
    public static string FilePath { get; } = BuildPath();

    /// <summary>Fired after each line is written; used by the tray panel for live display.</summary>
    public static event Action<string>? LineAppended;

    /// <summary>Thread-safe snapshot of the most recent log lines (up to 200).</summary>
    public static IReadOnlyList<string> RecentLines { get { lock (Gate) return _recent.ToArray(); } }

    public static void Info(string message) => Write("INFO", message);
    public static void Warn(string message) => Write("WARN", message);
    public static void Error(string message) => Write("ERROR", message);

    // Full exception (type, message, stack, inner exceptions) for debugging.
    public static void Error(string message, Exception ex) =>
        Write("ERROR", $"{message}{Environment.NewLine}{ex}");

    /// <summary>Opens the log file in the user's default text editor.</summary>
    public static void Open()
    {
        try
        {
            Process.Start(new ProcessStartInfo(FilePath) { UseShellExecute = true });
        }
        catch (Exception ex) { Write("ERROR", $"Could not open log file: {ex.Message}"); }
    }

    private static string BuildPath()
    {
        try
        {
            var dir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Clicky");
            Directory.CreateDirectory(dir);
            return Path.Combine(dir, "clicky.log");
        }
        catch
        {
            // Fall back to next to the executable if LOCALAPPDATA is unavailable.
            return Path.Combine(AppContext.BaseDirectory, "clicky.log");
        }
    }

    private static void Write(string level, string message)
    {
        var line = $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss.fff}] {level}: {message}";
        Trace.WriteLine(line);
        try
        {
            lock (Gate)
            {
                RollIfNeeded();
                File.AppendAllText(FilePath, line + Environment.NewLine);
                if (_recent.Count >= MaxRecent) _recent.RemoveAt(0);
                _recent.Add(line);
            }
        }
        catch { /* logging must never throw */ }
        try { LineAppended?.Invoke(line); }
        catch { /* event handlers must not break logging */ }
    }

    private static void RollIfNeeded()
    {
        try
        {
            var fi = new FileInfo(FilePath);
            if (!fi.Exists || fi.Length < MaxBytes) return;

            var backup = FilePath + ".1";
            if (File.Exists(backup)) File.Delete(backup);
            File.Move(FilePath, backup);
        }
        catch { /* ignore roll failures — keep appending */ }
    }
}
