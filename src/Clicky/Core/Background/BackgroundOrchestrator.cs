using System.ComponentModel;
using System.Text;
using Microsoft.Agents.AI;
using Microsoft.Extensions.AI;

namespace Clicky.Core.Background;

/// <summary>
/// Coordinates the "multiple agents in harmony" part of a background task:
///   1. PLAN   — a planner agent returns a STRUCTURED subtask list (typed JSON, not parsed text),
///               grouped into sequential waves.
///   2. EXECUTE— each wave's subtasks run as parallel <see cref="WorkerAgent"/>s (capped); later
///               waves run after earlier ones and may build on their output.
///   3. ASSESS — an assessor agent reviews what was built and writes the spoken summary.
///
/// Every role is a Microsoft Agent Framework agent over the background <see cref="IChatClient"/>.
/// </summary>
public sealed class BackgroundOrchestrator
{
    private readonly Func<IChatClient> _chatFactory;
    private readonly Func<string, bool>? _confirmRisky;

    public BackgroundOrchestrator(Func<IChatClient> chatFactory, Func<string, bool>? confirmRisky)
    {
        _chatFactory = chatFactory;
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
                    var worker = new WorkerAgent(_chatFactory, _confirmRisky);
                    return await worker.RunAsync(task, st.Title, st.Instructions, skillGuidance, ct);
                }
                finally { gate.Release(); }
            });

            results.AddRange(await Task.WhenAll(running));
        }

        task.Status = BgStatus.Assessing;
        task.Note("reviewing the result…");
        // Only a total wipeout counts as failed; partial success is reported honestly by the assessor.
        if (results.Count > 0 && results.All(r => !r.Success))
            task.Status = BgStatus.Failed;

        return await AssessAsync(task, results, ct);
    }

    // ── Planning (structured output) ──────────────────────────────────────────────

    private sealed record Subtask(int Wave, string Title, string Instructions);

    private async Task<List<Subtask>> PlanAsync(BackgroundTask task, CancellationToken ct)
    {
        const string instructions = """
            you are a planning agent for an autonomous software-building system. break the user's
            request into concrete engineering subtasks grouped into sequential waves.

            - subtasks in the SAME wave are independent and run in parallel — they must not edit the
              same files or depend on each other.
            - later waves run after earlier ones and may build on their output.
            - wave 1 usually scaffolds the project (folder structure / tooling init).
            - aim for 3–8 subtasks total. don't over-split; each subtask is a meaningful chunk a single
              agent can finish end to end.
            - each subtask's instructions must be detailed and self-contained: the exact files to create
              and any commands to run.
            """;

        try
        {
            var planner = new ChatClientAgent(_chatFactory(), instructions: instructions, name: "planner");
            var resp = await planner.RunAsync<WorkerPlan>(
                $"request: {task.Request}\n\nproduce the wave plan now.",
                serializerOptions: AIJsonUtilities.DefaultOptions,
                cancellationToken: ct);

            var list = (resp.Result?.Subtasks ?? new())
                .Where(s => !string.IsNullOrWhiteSpace(s.Title))
                .Select(s => new Subtask(s.Wave <= 0 ? 1 : s.Wave, s.Title.Trim(),
                    string.IsNullOrWhiteSpace(s.Instructions) ? s.Title.Trim() : s.Instructions.Trim()))
                .ToList();

            if (list.Count > 0) return list;
            Log.Warn("planner returned an empty plan — falling back to a single subtask.");
        }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex)
        {
            // Structured output unsupported by the model, or a transient error: degrade gracefully
            // to a single worker that tackles the whole request rather than failing the job.
            Log.Warn($"structured planning failed ({ex.Message}) — falling back to a single subtask.");
        }

        return new List<Subtask> { new(1, task.Title, task.Request) };
    }

    // ── Assessment ──────────────────────────────────────────────────────────────

    private async Task<string> AssessAsync(BackgroundTask task, List<WorkerResult> results, CancellationToken ct)
    {
        var sb = new StringBuilder();
        foreach (var r in results)
            sb.AppendLine($"- [{(r.Success ? "ok" : "incomplete")}] {r.Title}: {r.Summary}");

        const string instructions = """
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
            var assessor = new ChatClientAgent(_chatFactory(), instructions: instructions, name: "assessor");
            var resp = await assessor.RunAsync(user, cancellationToken: ct);
            var summary = (resp.Text ?? "").Trim();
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
}

/// <summary>Structured plan the planner agent returns (typed JSON via the model's structured output).</summary>
public sealed class WorkerPlan
{
    [Description("The full list of engineering subtasks needed to fulfil the request.")]
    public List<PlanSubtask> Subtasks { get; set; } = new();
}

public sealed class PlanSubtask
{
    [Description("Wave number (1-based). Subtasks in the same wave run in parallel; later waves run after earlier ones.")]
    public int Wave { get; set; } = 1;

    [Description("Short subtask title, e.g. 'scaffold the vite project'.")]
    public string Title { get; set; } = "";

    [Description("Detailed, self-contained instructions: the exact files to create and any commands to run.")]
    public string Instructions { get; set; } = "";
}
