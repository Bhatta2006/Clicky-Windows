using System.Text.RegularExpressions;

namespace Clicky.Actions;

/// <summary>
/// One ability Clicky can perform in response to a tag in the model's reply.
/// Adding a new feature = implement this and register it in <see cref="ActionRegistry"/>.
/// </summary>
public interface IAction
{
    /// <summary>Short identifier (for logs).</summary>
    string Name { get; }

    /// <summary>Lines describing this action's tag format, injected into the system prompt.</summary>
    string PromptSpec { get; }

    /// <summary>Regex matching this action's tag(s) in the response text.</summary>
    Regex Pattern { get; }

    /// <summary>Execute one matched occurrence.</summary>
    Task ExecuteAsync(Match match, ActionContext ctx);
}
