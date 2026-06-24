namespace Clicky.Core.Background;

public enum BgStatus { Planning, Running, Assessing, Done, Failed, Cancelled }

/// <summary>
/// One background job the user delegated (e.g. "build a react todo app"). Holds
/// its workspace, live progress notes (for spoken status), and the final summary.
/// Notes are written from worker threads, so access is synchronized.
/// </summary>
public sealed class BackgroundTask
{
    public int Id { get; init; }
    public required string Request { get; init; }
    public required string Title { get; set; }
    public required Workspace Workspace { get; init; }

    public BgStatus Status { get; set; } = BgStatus.Planning;
    public string Summary { get; set; } = "";

    /// <summary>Cancels this task's worker tree (linked to app shutdown / user cancel).</summary>
    public CancellationTokenSource Cts { get; } = new();

    private readonly List<string> _notes = new();
    private readonly object _lock = new();

    public void Note(string note)
    {
        lock (_lock)
        {
            _notes.Add(note);
            if (_notes.Count > 300) _notes.RemoveAt(0);
        }
        Log.Info($"[bg#{Id}] {note}");
    }

    public string? LastNote
    {
        get { lock (_lock) return _notes.Count > 0 ? _notes[^1] : null; }
    }

    public IReadOnlyList<string> Notes
    {
        get { lock (_lock) return _notes.ToArray(); }
    }

    public bool IsFinished =>
        Status is BgStatus.Done or BgStatus.Failed or BgStatus.Cancelled;
}
