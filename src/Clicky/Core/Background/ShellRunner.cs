using System.Diagnostics;
using System.Text;
using System.Text.RegularExpressions;

namespace Clicky.Core.Background;

/// <summary>
/// Runs shell commands for background workers inside a workspace directory.
/// Commands flagged as risky (deletes, force pushes, global installs, system
/// changes) are gated through <paramref name="confirmRisky"/> — Clicky asks the
/// user before they run. Output is captured, truncated, and returned to the agent.
/// </summary>
public static partial class ShellRunner
{
    private const int TimeoutMs = 5 * 60 * 1000; // 5 minutes per command

    public static async Task<string> RunAsync(
        string command,
        string workDir,
        Func<string, bool>? confirmRisky,
        CancellationToken ct)
    {
        command = (command ?? "").Trim();
        if (command.Length == 0) return "[empty command]";

        if (IsRisky(command))
        {
            bool ok = confirmRisky?.Invoke(command) ?? false;
            if (!ok) return $"[blocked] the user did not approve this risky command: {command}";
        }

        var psi = new ProcessStartInfo("cmd.exe", "/d /c " + command)
        {
            WorkingDirectory      = workDir,
            RedirectStandardOutput = true,
            RedirectStandardError  = true,
            UseShellExecute        = false,
            CreateNoWindow         = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding  = Encoding.UTF8,
        };

        using var proc = new Process { StartInfo = psi };
        var output = new StringBuilder();
        proc.OutputDataReceived += (_, e) => { if (e.Data != null) output.AppendLine(e.Data); };
        proc.ErrorDataReceived  += (_, e) => { if (e.Data != null) output.AppendLine(e.Data); };

        try
        {
            proc.Start();
            proc.BeginOutputReadLine();
            proc.BeginErrorReadLine();

            using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeoutCts.CancelAfter(TimeoutMs);
            try
            {
                await proc.WaitForExitAsync(timeoutCts.Token);
            }
            catch (OperationCanceledException)
            {
                try { proc.Kill(entireProcessTree: true); } catch { }
                if (ct.IsCancellationRequested) throw;
                return Trunc(output.ToString()) + "\n[timed out after 5 minutes — killed]";
            }

            return $"[exit {proc.ExitCode}]\n{Trunc(output.ToString())}";
        }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex)
        {
            return $"[failed to run] {ex.Message}";
        }
    }

    private static string Trunc(string s)
    {
        s = s.TrimEnd();
        return s.Length <= 6000 ? s : "… [output truncated]\n" + s[^6000..];
    }

    /// <summary>
    /// Conservative risky-command detector. Flags destructive deletes, disk/registry
    /// /system operations, force pushes, package publishes, and piping a download into
    /// a shell. False positives just mean an extra confirmation prompt.
    /// </summary>
    public static bool IsRisky(string command)
    {
        var c = command.ToLowerInvariant();
        return RiskyRx().IsMatch(c);
    }

    [GeneratedRegex(
        @"(\brm\b\s+-[a-z]*f|\brmdir\b|\brd\b\s+/s|\bdel\b\s+/|\bformat\b|\bdiskpart\b|\bmkfs|" +
        @"\breg\b\s+(add|delete)|\bshutdown\b|\brestart-computer\b|\btaskkill\b|" +
        @"git\s+push\s+.*(-f|--force)|npm\s+publish|yarn\s+publish|" +
        @"\bsudo\b|\bnpx\b\s+.*--yes.*rm|curl[^|]*\|\s*(sh|bash|cmd|powershell)|" +
        @"\b(remove-item|ri)\b.*-recurse|>\s*[a-z]:\\)",
        RegexOptions.IgnoreCase)]
    private static partial Regex RiskyRx();
}
