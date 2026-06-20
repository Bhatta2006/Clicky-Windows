using System.Text.RegularExpressions;

namespace Clicky.Actions;

/// <summary>[DRAW:LINE:x1,y1,x2,y2] — draw a straight line.</summary>
public sealed partial class DrawLineAction : IAction
{
    public string Name => "draw-line";
    public string PromptSpec => "[DRAW:LINE:x1,y1,x2,y2] — draw a line between two points.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[DRAW:LINE:(\d+),(\d+),(\d+),(\d+)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        int? sc = ActionParse.Group(m, 5);
        var a = ctx.ToPhysical(int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value), sc);
        var b = ctx.ToPhysical(int.Parse(m.Groups[3].Value), int.Parse(m.Groups[4].Value), sc);
        if (a is { } pa && b is { } pb) ctx.OnUi(() => ctx.Overlay?.DrawLine(pa.X, pa.Y, pb.X, pb.Y));
        return Task.CompletedTask;
    }
}

/// <summary>[DRAW:ARROW:x1,y1,x2,y2] — draw an arrow pointing at (x2,y2).</summary>
public sealed partial class DrawArrowAction : IAction
{
    public string Name => "draw-arrow";
    public string PromptSpec => "[DRAW:ARROW:x1,y1,x2,y2] — draw an arrow from the first point to the second.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[DRAW:ARROW:(\d+),(\d+),(\d+),(\d+)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        int? sc = ActionParse.Group(m, 5);
        var a = ctx.ToPhysical(int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value), sc);
        var b = ctx.ToPhysical(int.Parse(m.Groups[3].Value), int.Parse(m.Groups[4].Value), sc);
        if (a is { } pa && b is { } pb) ctx.OnUi(() => ctx.Overlay?.DrawArrow(pa.X, pa.Y, pb.X, pb.Y));
        return Task.CompletedTask;
    }
}

/// <summary>[DRAW:RECT:x,y,w,h] — draw a rectangle outline.</summary>
public sealed partial class DrawRectAction : IAction
{
    public string Name => "draw-rect";
    public string PromptSpec => "[DRAW:RECT:x,y,w,h] — draw a rectangle outline.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[DRAW:RECT:(\d+),(\d+),(\d+),(\d+)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var r = ctx.RectToPhysical(int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value),
            int.Parse(m.Groups[3].Value), int.Parse(m.Groups[4].Value), ActionParse.Group(m, 5));
        if (r is { } rc) ctx.OnUi(() => ctx.Overlay?.DrawRect(rc.X, rc.Y, rc.W, rc.H));
        return Task.CompletedTask;
    }
}

/// <summary>[DRAW:ELLIPSE:x,y,w,h] — draw an ellipse/circle outline.</summary>
public sealed partial class DrawEllipseAction : IAction
{
    public string Name => "draw-ellipse";
    public string PromptSpec => "[DRAW:ELLIPSE:x,y,w,h] — draw an ellipse/circle (x,y is top-left of its box).";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[DRAW:ELLIPSE:(\d+),(\d+),(\d+),(\d+)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var r = ctx.RectToPhysical(int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value),
            int.Parse(m.Groups[3].Value), int.Parse(m.Groups[4].Value), ActionParse.Group(m, 5));
        if (r is { } rc) ctx.OnUi(() => ctx.Overlay?.DrawEllipse(rc.X, rc.Y, rc.W, rc.H));
        return Task.CompletedTask;
    }
}

/// <summary>[DRAW:CURVE:x1,y1,x2,y2,...] — draw a smooth curve through 2+ points.</summary>
public sealed partial class DrawCurveAction : IAction
{
    public string Name => "draw-curve";
    public string PromptSpec => "[DRAW:CURVE:x1,y1,x2,y2,x3,y3,...] — draw a smooth curved line through the points.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[DRAW:CURVE:([0-9,\s]+?)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();
    [GeneratedRegex(@"\d+")]
    private static partial Regex Num();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        int? sc = ActionParse.Group(m, 2);
        var nums = Num().Matches(m.Groups[1].Value).Select(x => int.Parse(x.Value)).ToList();

        var pts = new List<(double X, double Y)>();
        for (int i = 0; i + 1 < nums.Count; i += 2)
        {
            var p = ctx.ToPhysical(nums[i], nums[i + 1], sc);
            if (p is { } pp) pts.Add((pp.X, pp.Y));
        }
        if (pts.Count >= 2) ctx.OnUi(() => ctx.Overlay?.DrawCurve(pts));
        return Task.CompletedTask;
    }
}

/// <summary>
/// [DRAW:NODE:cx,cy,r:label] — draw a labeled circle node centered at (cx,cy) with radius r.
/// Draws an outlined, semi-transparent circle with white text inside. Ideal for tree nodes.
/// Edges ([DRAW:LINE:...]) should be emitted BEFORE nodes so nodes cover the endpoints.
/// </summary>
public sealed partial class DrawNodeAction : IAction
{
    public string Name => "draw-node";
    public string PromptSpec =>
        "[DRAW:NODE:cx,cy,r:label] — labeled circle node at center (cx,cy) with radius r. " +
        "e.g. [DRAW:NODE:400,200,28:root]. emit edges before nodes so nodes cover endpoints.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[DRAW:NODE:(\d+),(\d+),(\d+):([^\]:]+)(?::screen(\d+))?\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        int? sc = ActionParse.Group(m, 5);
        int cx = int.Parse(m.Groups[1].Value);
        int cy = int.Parse(m.Groups[2].Value);
        int r  = int.Parse(m.Groups[3].Value);
        string label = m.Groups[4].Value.Trim();

        // Convert bounding box to properly scale center and radius to physical pixels.
        var box = ctx.RectToPhysical(cx - r, cy - r, r * 2, r * 2, sc);
        if (box is not { } b) return Task.CompletedTask;

        double physCX = b.X + b.W / 2;
        double physCY = b.Y + b.H / 2;
        double physR  = b.W / 2;

        ctx.OnUi(() => ctx.Overlay?.DrawNode(physCX, physCY, physR, label));
        return Task.CompletedTask;
    }
}

/// <summary>[CLEAR] — remove all on-screen drawings/highlights.</summary>
public sealed partial class ClearAction : IAction
{
    public string Name => "clear";
    public string PromptSpec => "[CLEAR] — erase everything you've drawn/highlighted.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[CLEAR\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        ctx.OnUi(() => ctx.Overlay?.ClearAnnotations());
        return Task.CompletedTask;
    }
}
