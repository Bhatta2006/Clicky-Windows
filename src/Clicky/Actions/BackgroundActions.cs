using System.Text.RegularExpressions;

namespace Clicky.Actions;

/// <summary>
/// [BG:task] — hand a long, self-contained building/coding job to the background
/// agent fleet. They work headlessly in a workspace folder while the user keeps
/// using their PC; Clicky speaks the result when it's done. The actual work is
/// launched via <see cref="ActionContext.StartBackgroundTask"/>.
/// </summary>
public sealed partial class DelegateAction : IAction
{
    public string Name => "background";

    public string PromptSpec =>
        "[BG:detailed task] — hand a LONG, self-contained building or coding job to your background " +
        "agents (e.g. building a webapp, scaffolding a project, writing a multi-file script or program). " +
        "they work headlessly in a workspace folder while the user keeps using their pc, and you'll tell " +
        "the user the moment it's done. before the tag, say ONE short spoken line of acknowledgement " +
        "(\"on it — i'll build that in the background and let you know when it's ready\"), then emit " +
        "[BG:...] with a clear, COMPLETE description of what to build (stack, features, anything they " +
        "specified), then emit [DONE:...]. use this instead of trying to build big projects by clicking " +
        "around on screen. do NOT use it for quick on-screen actions or questions you can answer now.";

    public Regex Pattern => Rx();

    [GeneratedRegex(@"\[BG:([^\]]*)\]", RegexOptions.IgnoreCase)]
    private static partial Regex Rx();

    public Task ExecuteAsync(Match m, ActionContext ctx)
    {
        var request = m.Groups[1].Value.Trim();
        if (request.Length > 0)
            ctx.StartBackgroundTask?.Invoke(request);
        return Task.CompletedTask;
    }
}
