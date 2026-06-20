using System.Text.RegularExpressions;
using Clicky.Vision;

namespace Clicky.Actions;

/// <summary>
/// Handles [POINT:x,y:label] and [POINT:x,y:label:screenN] tags.
/// Awaits the Bézier arc animation so the agent loop is gated on the animation
/// completing — keeping pointer motion in sync with TTS narration.
/// </summary>
public sealed partial class PointAction : IAction
{
    public string Name => "point";
    public string PromptSpec =>
        "[POINT:x,y:label] — fly the cursor to a spot and label it, e.g. [POINT:320,240:search bar]. " +
        "Use [POINT:none] if pointing wouldn't help. Put it last in your reply.";

    public Regex Pattern => Rx();

    [GeneratedRegex(
        @"\[POINT:(?:none|(?<x>\d+)\s*,\s*(?<y>\d+)(?::(?<label>[^\]:]*?))?(?::screen(?<screen>\d+))?)\]",
        RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        if (ctx.Overlay is null || !m.Groups["x"].Success)
            return;

        int x       = int.Parse(m.Groups["x"].Value);
        int y       = int.Parse(m.Groups["y"].Value);
        int? screen = m.Groups["screen"].Success ? int.Parse(m.Groups["screen"].Value) : null;
        string? label = m.Groups["label"].Success ? m.Groups["label"].Value.Trim() : null;

        var pt = CoordinateMapper.ToPhysical(x, y, screen, ctx.Screens);
        if (pt is null) return;

        // FlyToAsync is thread-safe and dispatches to the UI thread internally;
        // awaiting it gates the agent loop until the arc finishes.
        await ctx.Overlay.FlyToAsync(pt.Value.X, pt.Value.Y, label);
    }
}
