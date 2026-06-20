using System.Text.RegularExpressions;
using Clicky.Input;

namespace Clicky.Actions;

/// <summary>[TYPE:text] — type a string via keyboard. Use \n for Enter, \t for Tab, \] for literal ].</summary>
public sealed partial class TypeAction : IAction
{
    public string Name => "type";
    public string PromptSpec =>
        "[TYPE:text] — type text via keyboard, e.g. [TYPE:hello world\\n]. Use \\n for Enter, \\t for Tab, \\] for a literal ] character.";
    public Regex Pattern => Rx();
    // Allows \] as an escaped bracket inside the TYPE payload.
    [GeneratedRegex(@"\[TYPE:((?:[^\]\\]|\\[\s\S])*)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var text = m.Groups[1].Value
            .Replace("\\n", "\n")
            .Replace("\\t", "\t")
            .Replace("\\]", "]");
        await InputSynth.TypeTextAsync(text);
    }
}

/// <summary>[KEY:combo] — send a keyboard shortcut, e.g. [KEY:ctrl+c], [KEY:alt+f4].</summary>
public sealed partial class KeyAction : IAction
{
    public string Name => "key";
    public string PromptSpec =>
        "[KEY:combo] — keyboard shortcut, e.g. [KEY:ctrl+c], [KEY:ctrl+shift+t], [KEY:alt+f4], [KEY:enter], [KEY:esc].";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[KEY:([^\]]+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx) =>
        await InputSynth.SendKeyComboAsync(m.Groups[1].Value.Trim());
}

/// <summary>[SCROLL:x,y:up|down:n] — scroll at a coordinate by n notches.</summary>
public sealed partial class ScrollAction : IAction
{
    public string Name => "scroll";
    public string PromptSpec =>
        "[SCROLL:x,y:up|down:n] — scroll at position, e.g. [SCROLL:640,400:down:3].";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[SCROLL:(\d+),(\d+):(up|down):(\d+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var pt = ctx.ToPhysical(int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value), null);
        if (pt is null) return;
        int n     = int.Parse(m.Groups[4].Value);
        int delta = m.Groups[3].Value.Equals("up", StringComparison.OrdinalIgnoreCase) ? n : -n;
        await InputSynth.VirtualScrollAsync((int)pt.Value.X, (int)pt.Value.Y, delta);
    }
}

/// <summary>[WAIT:ms] — pause ms milliseconds (max 5000) to let UI animations settle.</summary>
public sealed partial class WaitAction : IAction
{
    public string Name => "wait";
    public string PromptSpec =>
        "[WAIT:ms] — pause for milliseconds, e.g. [WAIT:1000]. Use after opening apps or triggering slow UI.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[WAIT:(\d+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public async Task ExecuteAsync(Match m, ActionContext ctx) =>
        await Task.Delay(Math.Clamp(int.Parse(m.Groups[1].Value), 0, 5000));
}
