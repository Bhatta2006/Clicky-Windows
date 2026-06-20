using System.Text.RegularExpressions;
using Clicky.Input;

namespace Clicky.Actions;

internal static class ActionParse
{
    public static int? Group(Match m, int i) =>
        m.Groups[i].Success ? int.Parse(m.Groups[i].Value) : null;
}

/// <summary>[CLICK:x,y] — left-click.</summary>
public sealed partial class ClickAction : IAction
{
    public string Name => "click";
    public string PromptSpec => "[CLICK:x,y] — left-click at pixel x,y (append :screenN for another monitor).";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[CLICK:(\d+)\s*,\s*(\d+)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var p = ctx.ToPhysical(int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value), ActionParse.Group(m, 3));
        if (p is not { } pt) return;
        if (ctx.Overlay is not null)
            await ctx.Overlay.FlyToAsync(pt.X, pt.Y, null);
        await Task.Delay(180); // dwell: user sees cursor at target before click fires
        await InputSynth.VirtualClickAsync((int)pt.X, (int)pt.Y);
    }
}

/// <summary>[RCLICK:x,y] — right-click.</summary>
public sealed partial class RightClickAction : IAction
{
    public string Name => "right-click";
    public string PromptSpec => "[RCLICK:x,y] — right-click at pixel x,y.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[RCLICK:(\d+)\s*,\s*(\d+)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var p = ctx.ToPhysical(int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value), ActionParse.Group(m, 3));
        if (p is not { } pt) return;
        if (ctx.Overlay is not null)
            await ctx.Overlay.FlyToAsync(pt.X, pt.Y, null);
        await Task.Delay(180);
        await InputSynth.VirtualClickAsync((int)pt.X, (int)pt.Y, MouseButton.Right);
    }
}

/// <summary>[DCLICK:x,y] — double-click.</summary>
public sealed partial class DoubleClickAction : IAction
{
    public string Name => "double-click";
    public string PromptSpec => "[DCLICK:x,y] — double-click at pixel x,y.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[DCLICK:(\d+)\s*,\s*(\d+)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var p = ctx.ToPhysical(int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value), ActionParse.Group(m, 3));
        if (p is not { } pt) return;
        if (ctx.Overlay is not null)
            await ctx.Overlay.FlyToAsync(pt.X, pt.Y, null);
        await Task.Delay(180);
        await InputSynth.VirtualDoubleClickAsync((int)pt.X, (int)pt.Y);
    }
}

/// <summary>[DRAG:x1,y1,x2,y2] — press at (x1,y1), drag to (x2,y2), release.</summary>
public sealed partial class DragAction : IAction
{
    public string Name => "drag";
    public string PromptSpec => "[DRAG:x1,y1,x2,y2] — drag from (x1,y1) to (x2,y2).";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[DRAG:(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        int? screen = ActionParse.Group(m, 5);
        var a = ctx.ToPhysical(int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value), screen);
        var b = ctx.ToPhysical(int.Parse(m.Groups[3].Value), int.Parse(m.Groups[4].Value), screen);
        if (a is not { } pa || b is not { } pb) return;
        // Fly virtual cursor to drag start, then perform drag with real cursor
        // (drag requires SendInput; there's no background-drag equivalent).
        if (ctx.Overlay is not null)
            await ctx.Overlay.FlyToAsync(pa.X, pa.Y, null);
        await InputSynth.DragAsync((int)pa.X, (int)pa.Y, (int)pb.X, (int)pb.Y);
    }
}
