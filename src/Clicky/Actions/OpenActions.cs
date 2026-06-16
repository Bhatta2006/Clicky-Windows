using System.Diagnostics;
using System.Text.RegularExpressions;
using Clicky.Core;

namespace Clicky.Actions;

/// <summary>[OPEN:name] — launch an app by name/path (e.g. notepad, calc, code).</summary>
public sealed partial class OpenAppAction : IAction
{
    public string Name => "open-app";
    public string PromptSpec => "[OPEN:name] — open an app, e.g. [OPEN:notepad], [OPEN:calc], [OPEN:chrome].";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[OPEN:([^\]]+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var target = m.Groups[1].Value.Trim();
        try
        {
            Process.Start(new ProcessStartInfo(target) { UseShellExecute = true });
        }
        catch (Exception ex)
        {
            Log.Error($"OPEN '{target}' failed", ex);
        }
        return Task.CompletedTask;
    }
}

/// <summary>[OPENURL:url] — open a URL in the default browser (a new tab).</summary>
public sealed partial class OpenUrlAction : IAction
{
    public string Name => "open-url";
    public string PromptSpec => "[OPENURL:https://...] — open a website / new browser tab.";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[OPENURL:([^\]]+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var url = m.Groups[1].Value.Trim();
        if (!url.Contains("://")) url = "https://" + url;
        try
        {
            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
        }
        catch (Exception ex)
        {
            Log.Error($"OPENURL '{url}' failed", ex);
        }
        return Task.CompletedTask;
    }
}
