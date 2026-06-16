using System.Text.RegularExpressions;

namespace Clicky.Actions;

/// <summary>[HIGHLIGHT:x,y,w,h] — draw a translucent box over a screen region.</summary>
public sealed partial class HighlightAction : IAction
{
    public string Name => "highlight";
    public string PromptSpec => "[HIGHLIGHT:x,y,w,h] — highlight a rectangular region (pixel x,y plus width,height).";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[HIGHLIGHT:(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var r = ctx.RectToPhysical(
            int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value),
            int.Parse(m.Groups[3].Value), int.Parse(m.Groups[4].Value),
            ActionParse.Group(m, 5));
        if (r is { } rect)
            ctx.OnUi(() => ctx.Overlay?.Highlight(rect.X, rect.Y, rect.W, rect.H));
        return Task.CompletedTask;
    }
}
