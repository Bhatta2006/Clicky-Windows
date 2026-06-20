using System.Diagnostics;
using System.Text.RegularExpressions;
using Clicky.Core;

namespace Clicky.Actions;

/// <summary>[OPEN:name] — launch an app by name/path (e.g. notepad, calc, chrome).</summary>
public sealed partial class OpenAppAction : IAction
{
    public string Name => "open-app";
    public string PromptSpec => "[OPEN:name] — open an app, e.g. [OPEN:notepad], [OPEN:calc], [OPEN:chrome].";
    public Regex Pattern => Rx();
    [GeneratedRegex(@"\[OPEN:([^\]]+)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    private static readonly Dictionary<string, string> Aliases = new(StringComparer.OrdinalIgnoreCase)
    {
        // Windows built-ins
        ["explorer"]       = "explorer.exe",
        ["file explorer"]  = "explorer.exe",
        ["files"]          = "explorer.exe",
        ["file manager"]   = "explorer.exe",
        ["terminal"]       = "wt.exe",
        ["windows terminal"] = "wt.exe",
        ["cmd"]            = "cmd.exe",
        ["command prompt"] = "cmd.exe",
        ["powershell"]     = "powershell.exe",
        ["notepad"]        = "notepad.exe",
        ["calculator"]     = "calc.exe",
        ["calc"]           = "calc.exe",
        ["paint"]          = "mspaint.exe",
        ["snipping tool"]  = "snippingtool.exe",
        ["task manager"]   = "taskmgr.exe",
        ["settings"]       = "ms-settings:",
        ["control panel"]  = "control.exe",
        ["device manager"] = "devmgmt.msc",

        // UWP / Store apps (protocol URIs)
        ["whatsapp"]       = "whatsapp:",
        ["store"]          = "ms-windows-store:",
        ["microsoft store"] = "ms-windows-store:",
        ["mail"]           = "mailto:",
        ["maps"]           = "bingmaps:",
        ["weather"]        = "msnweather:",
        ["clock"]          = "ms-clock:",
        ["alarms"]         = "ms-clock:",
        ["camera"]         = "microsoft.windows.camera:",
        ["photos"]         = "ms-photos:",
        ["xbox"]           = "xbox:",
        ["spotify"]        = "spotify:",
        ["teams"]          = "msteams:",
        ["microsoft teams"] = "msteams:",
        ["telegram"]       = "tg:",
        ["discord"]        = "discord:",

        // Popular desktop apps
        ["chrome"]         = "chrome.exe",
        ["google chrome"]  = "chrome.exe",
        ["firefox"]        = "firefox.exe",
        ["edge"]           = "msedge.exe",
        ["microsoft edge"] = "msedge.exe",
        ["brave"]          = "brave.exe",
        ["code"]           = "code.exe",
        ["vscode"]         = "code.exe",
        ["visual studio code"] = "code.exe",
        ["obs"]            = "obs64.exe",
        ["vlc"]            = "vlc.exe",
        ["word"]           = "winword.exe",
        ["excel"]          = "excel.exe",
        ["powerpoint"]     = "powerpnt.exe",
        ["outlook"]        = "outlook.exe",
        ["slack"]          = "slack.exe",
    };

    public async Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var target = m.Groups[1].Value.Trim();
        var resolved = Aliases.GetValueOrDefault(target, target);
        try
        {
            Process.Start(new ProcessStartInfo(resolved) { UseShellExecute = true });
            if (resolved != target) Log.Info($"OPEN '{target}' → '{resolved}'");
        }
        catch (Exception ex)
        {
            Log.Error($"OPEN '{target}' (resolved: '{resolved}') failed", ex);
            return;
        }
        // Apps take 1-3 s to render their window. Without this wait the settle
        // loop fires on a still-blank screen and the LLM sees a stale screenshot.
        await Task.Delay(2000);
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
