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
        sb.AppendLine();
        sb.AppendLine("using actions — important:");
        sb.AppendLine("- when the user asks you to do, draw, point at, click, open, or highlight something, you MUST include the matching tag in this same reply. don't only say you'll do it — actually emit the tag, every time.");
        sb.AppendLine("- to click, prefer the element badges: match your target in the manifest and use [CLICKID:n] (exact). only use [CLICK:x,y] when no badge covers the target, reading x,y from the red grid (never guess) and aiming for the CENTER.");
        sb.AppendLine("- keep speaking short and natural; the tag does the real work and is silent.");
        sb.AppendLine("- for graphs, sine/cosine waves, or any smooth shape, sample MANY points — at least 12 to 20 x,y pairs spread evenly across the width — so [DRAW:CURVE] comes out smooth instead of jagged.");
        sb.AppendLine("- only skip acting when the user is clearly just chatting and wants nothing done.");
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
