using System.Text.RegularExpressions;

namespace Clicky.Actions;

/// <summary>
/// Control-flow tags for the agent loop.  AgentLoop inspects these to decide
/// whether to continue iterating; their IAction registration just ensures they
/// appear in the system prompt capability list.  ExecuteAsync is intentionally
/// a no-op — the loop itself handles their semantics.
/// </summary>

/// <summary>[DONE:summary] — signals task completion; loop exits.</summary>
public sealed partial class DoneAction : IAction
{
    public string Name => "done";
    public string PromptSpec =>
        "[DONE:brief summary] — emit when the task is fully complete, e.g. [DONE:opened chrome and navigated to gmail].";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[DONE:[^\]]*\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();
    public Task ExecuteAsync(Match m, ActionContext ctx) => Task.CompletedTask;
}

/// <summary>[ASK:question] — agent needs user clarification before continuing.</summary>
public sealed partial class AskAction : IAction
{
    public string Name => "ask";
    public string PromptSpec =>
        "[ASK:question] — emit when you need the user to clarify something before continuing, e.g. [ASK:which folder should I save this to?].";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[ASK:[^\]]*\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();
    public Task ExecuteAsync(Match m, ActionContext ctx) => Task.CompletedTask;
}

/// <summary>[STUCK:reason] — agent genuinely cannot continue.</summary>
public sealed partial class StuckAction : IAction
{
    public string Name => "stuck";
    public string PromptSpec =>
        "[STUCK:reason] — emit only if you've genuinely tried and cannot continue, e.g. [STUCK:button is greyed out].";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[STUCK:[^\]]*\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();
    public Task ExecuteAsync(Match m, ActionContext ctx) => Task.CompletedTask;
}
