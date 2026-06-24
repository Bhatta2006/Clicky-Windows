using System.Text;
using System.Text.RegularExpressions;
using Clicky.Llm;

namespace Clicky.Core.Background;

public sealed record WorkerResult(string Title, bool Success, string Summary);

/// <summary>
/// A single headless worker. Runs a Reason→Act→Observe loop like the on-screen
/// AgentLoop, but instead of clicking it uses file/shell/web tool tags to do real
/// work inside the task's workspace. Loops until it emits [FINISH:] or [BLOCKED:],
/// or hits the step cap.
/// </summary>
public sealed partial class WorkerAgent
{
    private readonly Func<ILlmClient> _llmFactory;
    private readonly Func<string, bool>? _confirmRisky;

    public WorkerAgent(Func<ILlmClient> llmFactory, Func<string, bool>? confirmRisky)
    {
        _llmFactory = llmFactory;
        _confirmRisky = confirmRisky;
    }

    public async Task<WorkerResult> RunAsync(
        BackgroundTask task,
        string subtaskTitle,
        string instructions,
        string skillGuidance,
        CancellationToken ct)
    {
        var ws = task.Workspace;
        var llm = _llmFactory();
        var system = BuildSystemPrompt(ws, skillGuidance);
        var history = new List<ChatMessage>();
        int maxSteps = AppConfig.BgMaxSteps;

        string userText =
            $"subtask: {subtaskTitle}\n\n{instructions}\n\n" +
            $"current workspace files:\n{ws.Tree(60)}\n\n" +
            "do the work now. emit tool tags to act, then [FINISH:summary] when this subtask is complete.";

        for (int step = 0; step < maxSteps; step++)
        {
            ct.ThrowIfCancellationRequested();

            string response = await llm.StreamChatAsync(
                userText, new List<LlmImage>(), history, system,
                onDelta: _ => { }, ct: ct);
            ct.ThrowIfCancellationRequested();

            var finish = FinishRx().Match(response);
            var blocked = BlockedRx().Match(response);

            // Execute every tool tag in textual order, collecting observations.
            string observation = await ExecuteToolsAsync(task, response, ct);

            if (finish.Success)
                return new WorkerResult(subtaskTitle, true, finish.Groups[1].Value.Trim());
            if (blocked.Success)
                return new WorkerResult(subtaskTitle, false, "blocked: " + blocked.Groups[1].Value.Trim());

            history.Add(new ChatMessage("user", userText));
            history.Add(new ChatMessage("assistant", StripTags(response)));
            if (history.Count > 12) history.RemoveRange(0, history.Count - 12);

            userText = string.IsNullOrWhiteSpace(observation)
                ? "no tool tags found in your reply. emit a tool tag to act, or [FINISH:summary] if the " +
                  "subtask is genuinely done. don't just describe — do it."
                : $"results of your actions:\n{observation}\n\nkeep going to the next step, or emit " +
                  "[FINISH:summary] if this subtask is complete.";
        }

        return new WorkerResult(subtaskTitle, false, "hit the step limit before finishing this subtask.");
    }

    // ── Tool execution ──────────────────────────────────────────────────────────

    private async Task<string> ExecuteToolsAsync(BackgroundTask task, string response, CancellationToken ct)
    {
        var ws = task.Workspace;
        var hits = new List<(int Index, string Kind, Match Match)>();
        foreach (Match m in WriteRx().Matches(response))  hits.Add((m.Index, "write", m));
        foreach (Match m in AppendRx().Matches(response)) hits.Add((m.Index, "append", m));
        foreach (Match m in ReadRx().Matches(response))   hits.Add((m.Index, "read", m));
        foreach (Match m in LsRx().Matches(response))     hits.Add((m.Index, "ls", m));
        foreach (Match m in RunRx().Matches(response))    hits.Add((m.Index, "run", m));
        foreach (Match m in FetchRx().Matches(response))  hits.Add((m.Index, "fetch", m));
        foreach (Match m in SearchRx().Matches(response)) hits.Add((m.Index, "search", m));

        var sb = new StringBuilder();
        foreach (var (_, kind, m) in hits.OrderBy(h => h.Index))
        {
            ct.ThrowIfCancellationRequested();
            try
            {
                switch (kind)
                {
                    case "write":
                    {
                        var path = ws.Write(m.Groups[1].Value.Trim(), Unescape(m.Groups[2].Value), append: false);
                        task.Note($"wrote {path}");
                        sb.AppendLine($"[wrote {path}]");
                        break;
                    }
                    case "append":
                    {
                        var path = ws.Write(m.Groups[1].Value.Trim(), Unescape(m.Groups[2].Value), append: true);
                        task.Note($"updated {path}");
                        sb.AppendLine($"[appended {path}]");
                        break;
                    }
                    case "read":
                    {
                        var path = m.Groups[1].Value.Trim();
                        sb.AppendLine($"[read {path}]\n{ws.Read(path)}");
                        break;
                    }
                    case "ls":
                    {
                        var path = m.Groups[1].Value.Trim();
                        sb.AppendLine($"[ls {(path.Length == 0 ? "." : path)}]\n{ws.List(path)}");
                        break;
                    }
                    case "run":
                    {
                        var cmd = m.Groups[1].Value.Trim();
                        task.Note($"ran: {Trunc(cmd, 60)}");
                        var output = await ShellRunner.RunAsync(cmd, ws.Root, _confirmRisky, ct);
                        sb.AppendLine($"[run {cmd}]\n{output}");
                        break;
                    }
                    case "fetch":
                    {
                        var url = m.Groups[1].Value.Trim();
                        task.Note($"fetched {Trunc(url, 50)}");
                        sb.AppendLine($"[fetch {url}]\n{await WebTools.FetchAsync(url, ct)}");
                        break;
                    }
                    case "search":
                    {
                        var q = m.Groups[1].Value.Trim();
                        task.Note($"searched: {Trunc(q, 50)}");
                        sb.AppendLine($"[search {q}]\n{await WebTools.SearchAsync(q, ct)}");
                        break;
                    }
                }
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception ex)
            {
                sb.AppendLine($"[{kind} failed] {ex.Message}");
            }
        }
        return sb.ToString().TrimEnd();
    }

    private static string BuildSystemPrompt(Workspace ws, string skillGuidance)
    {
        var prompt = $$"""
            you are a focused background engineering agent working autonomously — no user is watching.
            you complete a software subtask by USING TOOLS, not by describing what you'd do. every reply
            should either take an action with a tool tag or emit [FINISH:...]. be decisive and thorough.

            you work entirely inside this sandbox folder (all paths are relative to it):
            {{ws.Root}}

            tools — put these tags anywhere in your reply; they run in the order they appear:
              [WRITE:path]full file contents[/WRITE]   — create or overwrite a file (dirs auto-created).
              [APPEND:path]text[/APPEND]               — append to a file.
              [READ:path]                              — read a file back.
              [LS:path]                                — list a directory (empty path = workspace root).
              [RUN]shell command[/RUN]                 — run a command in the workspace (cmd.exe).
              [FETCH:url]                              — fetch a web page as text (docs, references).
              [SEARCH:query]                           — quick web search.
              [FINISH:one-line summary]                — this subtask is done; stop.
              [BLOCKED:reason]                          — you genuinely cannot proceed.

            rules:
            - write COMPLETE, working files in one [WRITE] each — never leave "// TODO" stubs or partial code.
            - prefer non-interactive commands. use flags that avoid prompts (e.g. create-vite with --yes,
              npm install without prompts). long installs/builds are fine; they run headlessly.
            - after running a build or test, READ the output; if it failed, fix the cause and retry a
              DIFFERENT way rather than repeating the same command.
            - keep everything inside the workspace. destructive/system commands get gated and may be refused.
            - when the subtask's deliverable exists and works, emit [FINISH:...] with a crisp summary
              (what you built, key files, how to run it).
            """;

        if (!string.IsNullOrWhiteSpace(skillGuidance))
            prompt += "\n\n" + skillGuidance;
        return prompt;
    }

    // ── helpers ───────────────────────────────────────────────────────────────

    private static string StripTags(string s) => ToolTagRx().Replace(s, "").Trim();

    private static string Unescape(string s) =>
        s.Replace("\\n", "\n").Replace("\\t", "\t");

    private static string Trunc(string s, int n) => s.Length <= n ? s : s[..n] + "…";

    [GeneratedRegex(@"\[WRITE:([^\]\r\n]+)\](.*?)\[/WRITE\]", RegexOptions.Singleline | RegexOptions.IgnoreCase)]
    private static partial Regex WriteRx();

    [GeneratedRegex(@"\[APPEND:([^\]\r\n]+)\](.*?)\[/APPEND\]", RegexOptions.Singleline | RegexOptions.IgnoreCase)]
    private static partial Regex AppendRx();

    [GeneratedRegex(@"\[READ:([^\]\r\n]+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex ReadRx();

    [GeneratedRegex(@"\[LS:([^\]\r\n]*)\]", RegexOptions.IgnoreCase)]
    private static partial Regex LsRx();

    [GeneratedRegex(@"\[RUN\](.*?)\[/RUN\]", RegexOptions.Singleline | RegexOptions.IgnoreCase)]
    private static partial Regex RunRx();

    [GeneratedRegex(@"\[FETCH:([^\]\r\n]+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex FetchRx();

    [GeneratedRegex(@"\[SEARCH:([^\]\r\n]+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex SearchRx();

    [GeneratedRegex(@"\[FINISH:([^\]]*)\]", RegexOptions.IgnoreCase)]
    private static partial Regex FinishRx();

    [GeneratedRegex(@"\[BLOCKED:([^\]]*)\]", RegexOptions.IgnoreCase)]
    private static partial Regex BlockedRx();

    [GeneratedRegex(
        @"\[WRITE:[^\]\r\n]+\].*?\[/WRITE\]|\[APPEND:[^\]\r\n]+\].*?\[/APPEND\]|\[RUN\].*?\[/RUN\]|" +
        @"\[(READ|LS|FETCH|SEARCH|FINISH|BLOCKED):[^\]]*\]",
        RegexOptions.Singleline | RegexOptions.IgnoreCase)]
    private static partial Regex ToolTagRx();
}
