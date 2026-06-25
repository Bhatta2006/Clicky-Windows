using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Extensions.AI;

namespace Clicky.Core.Background;

/// <summary>
/// Owns all background jobs. The foreground agent hands a request to <see cref="Start"/>;
/// the manager creates a sandboxed workspace, spins the orchestrator on a background
/// thread, and raises <see cref="TaskCompleted"/> when it finishes so the companion can
/// speak the result. <see cref="StatusReport"/> feeds the foreground prompt so Clicky can
/// answer "how's it going?" at any time.
/// </summary>
public sealed partial class BackgroundTaskManager
{
    private readonly Func<IChatClient> _llmFactory;
    private readonly List<BackgroundTask> _tasks = new();
    private readonly object _lock = new();
    private int _nextId = 1;

    /// <summary>Asked before a risky shell command runs; returns true to allow. Set by the host.</summary>
    public Func<string, bool>? ConfirmRisky { get; set; }

    /// <summary>Raised (on a background thread) when a task finishes — success or failure.</summary>
    public event Action<BackgroundTask>? TaskCompleted;

    public BackgroundTaskManager(Func<IChatClient> llmFactory) => _llmFactory = llmFactory;

    public BackgroundTask Start(string request)
    {
        int id;
        lock (_lock) id = _nextId++;

        var title = MakeTitle(request);
        var folder = $"{Slug(title)}-{id}";
        var workspace = new Workspace(Path.Combine(AppConfig.WorkspaceDir, folder));

        var task = new BackgroundTask
        {
            Id = id,
            Request = request,
            Title = title,
            Workspace = workspace,
        };
        lock (_lock) _tasks.Add(task);

        Log.Info($"Background task #{id} started: {title}  ({workspace.Root})");
        _ = Task.Run(() => RunAsync(task));
        return task;
    }

    private async Task RunAsync(BackgroundTask task)
    {
        try
        {
            var orchestrator = new BackgroundOrchestrator(_llmFactory, ConfirmRisky);
            task.Summary = await orchestrator.RunAsync(task, task.Cts.Token);
            if (task.Status != BgStatus.Failed) task.Status = BgStatus.Done;
        }
        catch (OperationCanceledException)
        {
            task.Status = BgStatus.Cancelled;
            if (string.IsNullOrEmpty(task.Summary)) task.Summary = "i stopped that background task.";
        }
        catch (Exception ex)
        {
            Log.Error($"Background task #{task.Id} crashed", ex);
            task.Status = BgStatus.Failed;
            task.Summary = $"that background task ran into a problem: {ex.Message}";
        }
        finally
        {
            TaskCompleted?.Invoke(task);
        }
    }

    public IReadOnlyList<BackgroundTask> Tasks
    {
        get { lock (_lock) return _tasks.ToArray(); }
    }

    public bool HasActive => Tasks.Any(t => !t.IsFinished);

    /// <summary>Cancel every running task (called on shutdown).</summary>
    public void CancelAll()
    {
        foreach (var t in Tasks)
            try { t.Cts.Cancel(); } catch { }
    }

    /// <summary>A compact, model-readable status block appended to the foreground prompt.</summary>
    public string StatusReport()
    {
        var tasks = Tasks;
        if (tasks.Count == 0) return "";

        var sb = new StringBuilder();
        sb.AppendLine("── your background tasks ──");
        sb.AppendLine("you delegated these jobs to your background agents. if the user asks how they're");
        sb.AppendLine("going (or you just finished delegating), report their state naturally from this list.");
        sb.AppendLine("do NOT start a duplicate [BG:] task for something already running here.");
        foreach (var t in tasks.TakeLast(6))
        {
            string state = t.Status switch
            {
                BgStatus.Planning  => "planning the work",
                BgStatus.Running   => $"working — latest: {t.LastNote ?? "in progress"}",
                BgStatus.Assessing => "wrapping up",
                BgStatus.Done      => $"done: {t.Summary}",
                BgStatus.Failed    => $"failed: {t.Summary}",
                BgStatus.Cancelled => "cancelled",
                _ => "unknown",
            };
            sb.AppendLine($"- #{t.Id} \"{t.Title}\" — {state}");
        }
        return sb.ToString().Trim();
    }

    private static string MakeTitle(string request)
    {
        var t = WhitespaceRx().Replace(request.Trim(), " ");
        return t.Length <= 60 ? t : t[..60].TrimEnd() + "…";
    }

    private static string Slug(string s)
    {
        var slug = SlugRx().Replace(s.ToLowerInvariant(), "-").Trim('-');
        if (slug.Length > 40) slug = slug[..40].Trim('-');
        return slug.Length == 0 ? "task" : slug;
    }

    [GeneratedRegex(@"\s+")]
    private static partial Regex WhitespaceRx();

    [GeneratedRegex("[^a-z0-9]+")]
    private static partial Regex SlugRx();
}
