using Microsoft.Agents.AI;
using Microsoft.Extensions.AI;

namespace Clicky.Core.Background;

public sealed record WorkerResult(string Title, bool Success, string Summary);

/// <summary>
/// A single headless worker. Built on a Microsoft Agent Framework <see cref="ChatClientAgent"/>:
/// it does real work inside the task's workspace by <b>calling tools</b> (write_file, run_shell,
/// fetch_url, …) that the framework invokes automatically. The reason→act→observe loop is driven
/// by <see cref="FunctionInvokingChatClient"/> and bounded by the per-run iteration cap configured
/// in <see cref="BackgroundLlm"/> (mapped from <c>CLICKY_BG_MAX_STEPS</c>), so a worker can't spin
/// forever. Returns a <see cref="WorkerResult"/> the orchestrator assesses.
/// </summary>
public sealed class WorkerAgent
{
    private readonly Func<IChatClient> _chatFactory;
    private readonly Func<string, bool>? _confirmRisky;

    public WorkerAgent(Func<IChatClient> chatFactory, Func<string, bool>? confirmRisky)
    {
        _chatFactory = chatFactory;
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
        var tools = new WorkerTools(task, _confirmRisky, ct).Build();

        var agent = new ChatClientAgent(
            _chatFactory(),
            instructions: BuildSystemPrompt(ws, skillGuidance),
            name: "worker",
            description: "Headless engineering worker that builds software inside a sandboxed workspace.",
            tools: tools);

        string userText =
            $"subtask: {subtaskTitle}\n\n{instructions}\n\n" +
            $"current workspace files:\n{ws.Tree(60)}\n\n" +
            "do the work now by calling the tools. write complete, runnable files. after a build or " +
            "test command, read the output and fix any failure before moving on. when the deliverable " +
            "exists and works, reply with a short summary: what you built, the key files, and how to run it.";

        try
        {
            var response = await agent.RunAsync(userText, cancellationToken: ct);
            var summary = (response.Text ?? "").Trim();

            // If the function loop stopped because it hit the iteration cap (model still wanted to
            // call tools), the subtask is probably unfinished — report it as incomplete so the
            // assessor is honest about it.
            bool hitCap = response.FinishReason == ChatFinishReason.ToolCalls;
            if (summary.Length == 0)
                summary = hitCap ? "ran out of steps before finishing." : "completed.";

            return new WorkerResult(subtaskTitle, !hitCap, summary);
        }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex)
        {
            Log.Warn($"worker '{subtaskTitle}' failed: {ex.Message}");
            return new WorkerResult(subtaskTitle, false, $"failed: {ex.Message}");
        }
    }

    private static string BuildSystemPrompt(Workspace ws, string skillGuidance)
    {
        var prompt = $$"""
            you are a focused background engineering agent working autonomously — no user is watching.
            you complete a software subtask by CALLING TOOLS, not by describing what you'd do. be decisive
            and thorough, and keep going until the deliverable actually exists and works.

            you work entirely inside this sandbox folder (all paths are relative to it):
            {{ws.Root}}

            tools available to you:
              write_file(path, content)  — create or overwrite a file with COMPLETE contents.
              append_file(path, content) — append to a file.
              read_file(path)            — read a file back to inspect or verify it.
              list_dir(path)             — list a directory (empty path = workspace root).
              run_shell(command)         — run a command in the workspace (cmd.exe).
              fetch_url(url)             — fetch a web page as text (docs, references).
              web_search(query)          — quick web search.

            rules:
            - write COMPLETE, working files — never leave "// TODO" stubs or partial code.
            - prefer non-interactive commands; use flags that avoid prompts (e.g. --yes, -y). long
              installs/builds are fine — they run headlessly.
            - after running a build or test, READ the output; if it failed, fix the cause and try a
              DIFFERENT approach rather than repeating the same command.
            - keep everything inside the workspace. destructive/system commands are gated and may be refused.
            - when the deliverable exists and works, stop and give a crisp final summary (what you built,
              key files, how to run it). don't keep calling tools after you're done.
            """;

        if (!string.IsNullOrWhiteSpace(skillGuidance))
            prompt += "\n\n" + skillGuidance;
        return prompt;
    }
}
