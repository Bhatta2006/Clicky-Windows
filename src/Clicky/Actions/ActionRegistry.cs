using System.Text;
using System.Text.RegularExpressions;
using Clicky.Core;

namespace Clicky.Actions;

/// <summary>
/// Holds all registered <see cref="IAction"/>s. Builds the capability section of
/// the system prompt and dispatches matched tags in the order they appear in the
/// response, so e.g. "click X then drag Y" runs in sequence.
/// </summary>
public sealed class ActionRegistry
{
    private readonly List<IAction> _actions = new();

    public ActionRegistry Register(IAction action) { _actions.Add(action); return this; }

    /// <summary>The prompt fragment listing every available action's tag format.</summary>
    public string BuildPromptSection()
    {
        if (_actions.Count == 0) return "";
        var sb = new StringBuilder();
        sb.AppendLine("actions you can take (put tags anywhere in your reply; tags are never spoken):");
        foreach (var a in _actions) sb.AppendLine(a.PromptSpec);
        sb.AppendLine("only act when the user clearly wants you to do something. coordinates are pixels in the attached screenshot.");
        return sb.ToString();
    }

    /// <summary>Find and execute every action tag, in textual order.</summary>
    public async Task ProcessAsync(string text, ActionContext ctx)
    {
        if (string.IsNullOrEmpty(text)) return;

        var hits = new List<(int Index, IAction Action, Match Match)>();
        foreach (var a in _actions)
            foreach (Match m in a.Pattern.Matches(text))
                hits.Add((m.Index, a, m));

        foreach (var (_, action, match) in hits.OrderBy(h => h.Index))
        {
            try
            {
                Log.Info($"Action: {action.Name} «{match.Value}»");
                await action.ExecuteAsync(match, ctx);
            }
            catch (Exception ex)
            {
                Log.Error($"Action {action.Name} failed", ex);
            }
        }
    }
}
