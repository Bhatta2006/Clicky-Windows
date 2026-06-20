using System.Text.RegularExpressions;
using Clicky.Input;

namespace Clicky.Actions;

/// <summary>
/// Element-ID actions for Set-of-Mark mode. Instead of pixel coordinates, the
/// LLM emits an element ID (the badge number on the screenshot) and these
/// actions resolve it to a physical center point via ActionContext.ElementMap.
///
/// Fallback: if ElementMap is null (UIA found nothing this iteration) the tag
/// is silently ignored — the LLM should have used [CLICK:x,y] instead.
/// </summary>

/// <summary>[CLICKID:n] — left-click the centre of element n.</summary>
public sealed partial class ClickIdAction : IAction
{
    public string Name => "click-id";
    public string PromptSpec =>
        "[CLICKID:n] — left-click element n from the manifest, e.g. [CLICKID:3]. " +
        "Preferred over [CLICK:x,y] when element badges are visible.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[CLICKID:(\d+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        if (!IdResolver.TryGet(m.Groups[1].Value, ctx, out var pt)) return;
        if (ctx.Overlay is not null)
            await ctx.Overlay.FlyToAsync(pt.X, pt.Y, null);
        await Task.Delay(180);
        await InputSynth.VirtualClickAsync((int)pt.X, (int)pt.Y);
    }
}

/// <summary>[RCLICKID:n] — right-click the centre of element n.</summary>
public sealed partial class RightClickIdAction : IAction
{
    public string Name => "rclick-id";
    public string PromptSpec =>
        "[RCLICKID:n] — right-click element n, e.g. [RCLICKID:7].";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[RCLICKID:(\d+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        if (!IdResolver.TryGet(m.Groups[1].Value, ctx, out var pt)) return;
        if (ctx.Overlay is not null)
            await ctx.Overlay.FlyToAsync(pt.X, pt.Y, null);
        await Task.Delay(180);
        await InputSynth.VirtualClickAsync((int)pt.X, (int)pt.Y, MouseButton.Right);
    }
}

/// <summary>[DCLICKID:n] — double-click the centre of element n.</summary>
public sealed partial class DoubleClickIdAction : IAction
{
    public string Name => "dclick-id";
    public string PromptSpec =>
        "[DCLICKID:n] — double-click element n, e.g. [DCLICKID:2].";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[DCLICKID:(\d+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        if (!IdResolver.TryGet(m.Groups[1].Value, ctx, out var pt)) return;
        if (ctx.Overlay is not null)
            await ctx.Overlay.FlyToAsync(pt.X, pt.Y, null);
        await Task.Delay(180);
        await InputSynth.VirtualDoubleClickAsync((int)pt.X, (int)pt.Y);
    }
}

/// <summary>[SCROLLID:n:up|down:steps] — scroll at the centre of element n.</summary>
public sealed partial class ScrollIdAction : IAction
{
    public string Name => "scroll-id";
    public string PromptSpec =>
        "[SCROLLID:n:up|down:steps] — scroll at element n, e.g. [SCROLLID:5:down:3]. " +
        "Preferred over [SCROLL:x,y:up|down:n] when element badges are visible.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[SCROLLID:(\d+):(up|down):(\d+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        if (!IdResolver.TryGet(m.Groups[1].Value, ctx, out var pt)) return;
        int steps = int.Parse(m.Groups[3].Value);
        int delta = m.Groups[2].Value.Equals("up", StringComparison.OrdinalIgnoreCase) ? steps : -steps;
        await InputSynth.VirtualScrollAsync((int)pt.X, (int)pt.Y, delta);
    }
}

/// <summary>Shared element-ID resolution used by all ClickId-family actions.</summary>
internal static class IdResolver
{
    public static bool TryGet(string idText, ActionContext ctx, out (double X, double Y) pt)
    {
        pt = default;
        if (ctx.ElementMap is null) return false;
        if (!int.TryParse(idText, out int id)) return false;
        return ctx.ElementMap.TryGetValue(id, out pt);
    }
}
