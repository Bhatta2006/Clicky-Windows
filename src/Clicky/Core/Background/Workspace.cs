using System.IO;
using System.Text;

namespace Clicky.Core.Background;

/// <summary>
/// A sandboxed folder a background task works inside. Every file path a worker
/// emits is resolved relative to <see cref="Root"/> and validated so it cannot
/// escape the workspace (no "..\.." traversal, no absolute paths elsewhere).
/// This is the safety boundary for headless file writes.
/// </summary>
public sealed class Workspace
{
    public string Root { get; }

    public Workspace(string root)
    {
        Root = Path.GetFullPath(root);
        Directory.CreateDirectory(Root);
    }

    /// <summary>Resolve a workspace-relative path to a full path, refusing escapes.</summary>
    public string Resolve(string relative)
    {
        relative = (relative ?? "").Trim().Replace('/', Path.DirectorySeparatorChar);
        if (relative.Length == 0) return Root;

        var full = Path.GetFullPath(Path.Combine(Root, relative));
        var root = Root.TrimEnd(Path.DirectorySeparatorChar);
        if (!full.Equals(root, StringComparison.OrdinalIgnoreCase) &&
            !full.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException($"path '{relative}' escapes the workspace");
        return full;
    }

    public string Write(string relative, string content, bool append)
    {
        var full = Resolve(relative);
        var dir = Path.GetDirectoryName(full);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        if (append) File.AppendAllText(full, content);
        else File.WriteAllText(full, content);
        return Path.GetRelativePath(Root, full).Replace(Path.DirectorySeparatorChar, '/');
    }

    public string Read(string relative)
    {
        var full = Resolve(relative);
        if (!File.Exists(full)) return "[file not found]";
        var text = File.ReadAllText(full);
        return text.Length <= 8000 ? text : text[..8000] + "\n… [truncated]";
    }

    public string List(string relative)
    {
        var full = Resolve(relative);
        if (!Directory.Exists(full)) return "[not a directory]";
        var sb = new StringBuilder();
        foreach (var d in Directory.GetDirectories(full))
            sb.AppendLine(Path.GetFileName(d) + "/");
        foreach (var f in Directory.GetFiles(full))
            sb.AppendLine(Path.GetFileName(f));
        return sb.Length == 0 ? "[empty]" : sb.ToString().TrimEnd();
    }

    /// <summary>A flat listing of every file in the workspace (relative paths), capped.</summary>
    public string Tree(int max = 200)
    {
        if (!Directory.Exists(Root)) return "[empty]";
        var files = Directory
            .EnumerateFiles(Root, "*", SearchOption.AllDirectories)
            .Where(f => !f.Contains($"{Path.DirectorySeparatorChar}node_modules{Path.DirectorySeparatorChar}") &&
                        !f.Contains($"{Path.DirectorySeparatorChar}.git{Path.DirectorySeparatorChar}"))
            .Select(f => Path.GetRelativePath(Root, f).Replace(Path.DirectorySeparatorChar, '/'))
            .OrderBy(p => p)
            .ToList();

        if (files.Count == 0) return "[empty]";
        var shown = files.Take(max);
        var text = string.Join("\n", shown);
        if (files.Count > max) text += $"\n… (+{files.Count - max} more files)";
        return text;
    }
}
