using System.Text;
using System.Text.RegularExpressions;
using Clicky.Llm;

namespace Clicky.Core.Background;

/// <summary>
/// Coordinates the "multiple agents in harmony" part of a background task:
///   1. PLAN   — one planner LLM call breaks the request into subtasks grouped in waves.
///   2. EXECUTE— each wave's subtasks run as parallel <see cref="WorkerAgent"/>s (capped);
///               later waves depend on earlier ones and run after them.
///   3. ASSESS — a final LLM call reviews what was built and writes the spoken summary.
/// </summary>
public sealed partial class BackgroundOrchestrator
{
    private readonly Func<ILlmClient> _llmFactory;
    private readonly Func<string, bool>? _confirmRisky;

    private sealed record Subtask(int Wave, string Title, string Instructions);

    public BackgroundOrchestrator(Func<ILlmClient> llmFactory, Func<string, bool>? confirmRisky)
    {
        _llmFactory = llmFactory;
        _confirmRisky = confirmRisky;
    }

    public async Task<string> RunAsync(BackgroundTask task, CancellationToken ct)
    {
        task.Status = BgStatus.Planning;
        task.Note("planning the work…");

        // Pull in relevant skill playbooks once; share with every worker.
        var skills = SkillLibrary.Instance.FindRelevant(task.Request, 2);
        if (skills.Count > 0)
            task.Note("using skills: " + string.Join(", ", skills.Select(s => s.Name)));
        string skillGuidance = SkillLibrary.Instance.BuildGuidance(skills);

        var subtasks = await PlanAsync(task, ct);
        task.Note($"plan: {subtasks.Count} subtask(s) across {subtasks.Select(s => s.Wave).Distinct().Count()} wave(s).");

        task.Status = BgStatus.Running;
        var results = new List<WorkerResult>();
        int maxParallel = Math.Max(1, AppConfig.BgMaxParallel);

        foreach (var wave in subtasks.GroupBy(s => s.Wave).OrderBy(g => g.Key))
        {
            ct.ThrowIfCancellationRequested();
            var waveItems = wave.ToList();
            task.Note($"wave {wave.Key}: {waveItems.Count} agent(s) working…");

            using var gate = new SemaphoreSlim(maxParallel);
            var running = waveItems.Select(async st =>
            {
                await gate.WaitAsync(ct);
                try
                {
                    var worker = new WorkerAgent(_llmFactory, _confirmRisky);
                    return await worker.RunAsync(task, st.Title, st.Instructions, skillGuidance, ct);
                }
                finally { gate.Release(); }
            });

            results.AddRange(await Task.WhenAll(running));
        }

        task.Status = BgStatus.Assessing;
        task.Note("reviewing the result…");
        if (results.All(r => !r.Success))
            task.Status = BgStatus.Failed;

        return await AssessAsync(task, results, ct);
    }

    // ── Planning ────────────────────────────────────────────────────────────────

    private async Task<List<Subtask>> PlanAsync(BackgroundTask task, CancellationToken ct)
    {
        const string system = """
            you are a planning agent for an autonomous software-building system. break the user's
            request into concrete engineering subtasks grouped into sequential WAVES.

            - subtasks in the SAME wave are independent and run in parallel — they must not edit the
              same files or depend on each other.
            - later waves run after earlier ones and may build on their output.
            - wave 1 usually scaffolds the project (create the folder structure / init the tooling).
            - aim for 3–8 subtasks total. don't over-split; each subtask is a meaningful chunk a single
              agent can finish end to end.

            output ONLY lines in EXACTLY this format, nothing else:
            WAVE <number> :: <short subtask title> :: <detailed, self-contained instructions including the
            exact files to create and any commands to run>
            """;

        var llm = _llmFactory();
        string resp = await llm.StreamChatAsync(
            $"request: {task.Request}\n\nproduce the wave plan now.",
            new List<LlmImage>(), new List<ChatMessage>(), system,
            onDelta: _ => { }, ct: ct);

        var list = new List<Subtask>();
        foreach (Match m in PlanLineRx().Matches(resp))
        {
            int wave = int.TryParse(m.Groups[1].Value, out var w) ? w : 1;
            var title = m.Groups[2].Value.Trim();
            var instr = m.Groups[3].Value.Trim();
            if (title.Length > 0) list.Add(new Subtask(wave, title, instr));
        }

        // Fallback: if parsing produced nothing, do the whole thing as one subtask.
        if (list.Count == 0)
            list.Add(new Subtask(1, task.Title, task.Request));

        return list;
    }

    // ── Assessment ──────────────────────────────────────────────────────────────

    private async Task<string> AssessAsync(BackgroundTask task, List<WorkerResult> results, CancellationToken ct)
    {
        var sb = new StringBuilder();
        foreach (var r in results)
            sb.AppendLine($"- [{(r.Success ? "ok" : "incomplete")}] {r.Title}: {r.Summary}");

        string system = """
            you are clicky, summarizing a finished background job for the user, spoken aloud through a
            text-to-speech voice. write 2–4 short, warm, lowercase sentences for the ear.
            - lead with what got built and whether it worked.
            - tell them plainly WHERE it lives (the workspace folder path) and how to open or run it.
            - if something didn't finish, say so honestly and briefly.
            no markdown, no tags, no bullet lists, no code symbols read literally.
            """;

        string user =
            $"original request: {task.Request}\n\n" +
            $"workspace folder: {task.Workspace.Root}\n\n" +
            $"what the agents reported:\n{sb}\n\n" +
            $"files now in the workspace:\n{task.Workspace.Tree(80)}\n\n" +
            "write the spoken summary now.";

        try
        {
            var llm = _llmFactory();
            string summary = await llm.StreamChatAsync(
                user, new List<LlmImage>(), new List<ChatMessage>(), system,
                onDelta: _ => { }, ct: ct);
            summary = summary.Trim();
            return summary.Length > 0
                ? summary
                : $"i finished working on that. it's in {task.Workspace.Root}.";
        }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex)
        {
            Log.Warn($"assessment summary failed: {ex.Message}");
            return $"i finished that build — it's in the folder {task.Workspace.Root}.";
        }
    }

    [GeneratedRegex(@"^\s*WAVE\s*(\d+)\s*::\s*(.+?)\s*::\s*(.+?)\s*$",
        RegexOptions.Multiline | RegexOptions.IgnoreCase)]
    private static partial Regex PlanLineRx();
}
