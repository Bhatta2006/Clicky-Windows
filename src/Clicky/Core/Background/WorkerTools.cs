using System.ComponentModel;
using Microsoft.Extensions.AI;

namespace Clicky.Core.Background;

/// <summary>
/// The file / shell / web tools a background worker can call. Each is exposed to the model
/// as a structured <see cref="AIFunction"/> (JSON arguments the model cannot malform — the fix
/// for the old text-tag parsing). Every tool catches its own errors and returns a readable
/// string so a failed call never crashes the run; the model reads the error and adapts.
///
/// All file access goes through the task's <see cref="Workspace"/>, so the sandbox boundary is
/// preserved. The cancellation token and risky-command confirmation are captured per task.
/// </summary>
public sealed class WorkerTools
{
    private readonly BackgroundTask _task;
    private readonly Func<string, bool>? _confirmRisky;
    private readonly CancellationToken _ct;

    private Workspace Ws => _task.Workspace;

    public WorkerTools(BackgroundTask task, Func<string, bool>? confirmRisky, CancellationToken ct)
    {
        _task = task;
        _confirmRisky = confirmRisky;
        _ct = ct;
    }

    /// <summary>The tool set handed to the worker agent.</summary>
    public IList<AITool> Build() => new List<AITool>
    {
        AIFunctionFactory.Create(WriteFile, "write_file",
            "Create or overwrite a file with its COMPLETE contents. Parent directories are created automatically."),
        AIFunctionFactory.Create(AppendFile, "append_file",
            "Append text to the end of an existing file (creates it if missing)."),
        AIFunctionFactory.Create(ReadFile, "read_file",
            "Read a file back so you can inspect or verify its contents."),
        AIFunctionFactory.Create(ListDir, "list_dir",
            "List the files and folders in a workspace directory."),
        AIFunctionFactory.Create(RunShell, "run_shell",
            "Run a non-interactive shell command (cmd.exe) inside the workspace and return its exit code and output."),
        AIFunctionFactory.Create(FetchUrl, "fetch_url",
            "Fetch a web page and return it as readable text (for docs or references)."),
        AIFunctionFactory.Create(WebSearch, "web_search",
            "Run a quick web search and return the top results."),
    };

    private string WriteFile(
        [Description("Path relative to the workspace root, e.g. 'src/index.html'.")] string path,
        [Description("The full contents to write. Provide complete, working code — no placeholders or TODO stubs.")] string content)
    {
        try
        {
            var p = Ws.Write(path, content, append: false);
            _task.Note($"wrote {p}");
            return $"wrote {p} ({content.Length} chars)";
        }
        catch (Exception ex) { return $"[write failed] {ex.Message}"; }
    }

    private string AppendFile(
        [Description("Path relative to the workspace root.")] string path,
        [Description("The text to append to the file.")] string content)
    {
        try
        {
            var p = Ws.Write(path, content, append: true);
            _task.Note($"updated {p}");
            return $"appended to {p}";
        }
        catch (Exception ex) { return $"[append failed] {ex.Message}"; }
    }

    private string ReadFile(
        [Description("Path relative to the workspace root.")] string path)
    {
        try { return Ws.Read(path); }
        catch (Exception ex) { return $"[read failed] {ex.Message}"; }
    }

    private string ListDir(
        [Description("Directory path relative to the workspace root. Empty string lists the workspace root.")] string path)
    {
        try { return Ws.List(path ?? ""); }
        catch (Exception ex) { return $"[list failed] {ex.Message}"; }
    }

    private async Task<string> RunShell(
        [Description("The command line to run, e.g. 'npm install' or 'dotnet build'. Use non-interactive flags.")] string command)
    {
        _task.Note($"ran: {Trunc(command, 60)}");
        try
        {
            return await ShellRunner.RunAsync(command, Ws.Root, _confirmRisky, _ct);
        }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex) { return $"[run failed] {ex.Message}"; }
    }

    private async Task<string> FetchUrl(
        [Description("The URL to fetch.")] string url)
    {
        _task.Note($"fetched {Trunc(url, 50)}");
        try { return await WebTools.FetchAsync(url, _ct); }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex) { return $"[fetch failed] {ex.Message}"; }
    }

    private async Task<string> WebSearch(
        [Description("The search query.")] string query)
    {
        _task.Note($"searched: {Trunc(query, 50)}");
        try { return await WebTools.SearchAsync(query, _ct); }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex) { return $"[search failed] {ex.Message}"; }
    }

    private static string Trunc(string s, int n) => s.Length <= n ? s : s[..n] + "…";
}
