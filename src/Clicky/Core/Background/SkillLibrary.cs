using System.IO;
using System.Text;
using System.Text.RegularExpressions;

namespace Clicky.Core.Background;

/// <summary>
/// Reads the repo's <c>skills/</c> folder — a library of SKILL.md knowledge files
/// (web-artifacts-builder, frontend-design, webapp-testing, …). Each has YAML
/// frontmatter with a name + description. Background workers pull the most relevant
/// skills' guidance into their prompts so they build things the right way.
/// </summary>
public sealed partial class SkillLibrary
{
    public static readonly SkillLibrary Instance = new();

    public sealed record Skill(string Name, string Description, string Path);

    private readonly object _lock = new();
    private List<Skill>? _skills;

    private List<Skill> All()
    {
        lock (_lock)
        {
            if (_skills != null) return _skills;
            _skills = Load();
            Log.Info($"SkillLibrary: {_skills.Count} skills available.");
            return _skills;
        }
    }

    private static List<Skill> Load()
    {
        var skills = new List<Skill>();
        var dir = FindSkillsDir();
        if (dir == null) return skills;

        foreach (var md in Directory.EnumerateFiles(dir, "SKILL.md", SearchOption.AllDirectories))
        {
            try
            {
                var (name, desc) = ParseFrontmatter(File.ReadAllText(md));
                if (string.IsNullOrWhiteSpace(name))
                    name = Path.GetFileName(Path.GetDirectoryName(md)) ?? "skill";
                skills.Add(new Skill(name, desc, md));
            }
            catch (Exception ex) { Log.Warn($"skill parse failed for {md}: {ex.Message}"); }
        }
        return skills;
    }

    /// <summary>Find the skills/ dir by walking up from the binary (like .env discovery).</summary>
    private static string? FindSkillsDir()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        for (int i = 0; i < 8 && dir is not null; i++, dir = dir.Parent)
        {
            var candidate = Path.Combine(dir.FullName, "skills");
            if (Directory.Exists(candidate)) return candidate;
        }
        return null;
    }

    private static (string Name, string Description) ParseFrontmatter(string content)
    {
        var m = FrontmatterRx().Match(content);
        if (!m.Success) return ("", "");
        var fm = m.Groups[1].Value;
        string name = FieldRx("name").Match(fm) is { Success: true } nm ? nm.Groups[1].Value.Trim() : "";
        string desc = FieldRx("description").Match(fm) is { Success: true } dm ? dm.Groups[1].Value.Trim() : "";
        return (name, desc);
    }

    /// <summary>Rank skills by keyword overlap with the request; return the top matches.</summary>
    public List<Skill> FindRelevant(string request, int max = 2)
    {
        var words = Tokenize(request);
        if (words.Count == 0) return new();

        return All()
            .Select(s => (Skill: s, Score: Score(s, words)))
            .Where(x => x.Score > 0)
            .OrderByDescending(x => x.Score)
            .Take(max)
            .Select(x => x.Skill)
            .ToList();
    }

    private static int Score(Skill s, HashSet<string> words)
    {
        var hay = Tokenize(s.Name + " " + s.Description);
        int score = 0;
        foreach (var w in words)
            if (hay.Contains(w)) score += s.Name.Contains(w, StringComparison.OrdinalIgnoreCase) ? 3 : 1;
        return score;
    }

    private static HashSet<string> Tokenize(string s) =>
        WordRx().Matches(s.ToLowerInvariant())
            .Select(m => m.Value)
            .Where(w => w.Length > 2 && !Stop.Contains(w))
            .ToHashSet();

    /// <summary>Build a prompt block from relevant skills: their names + (truncated) bodies.</summary>
    public string BuildGuidance(IReadOnlyList<Skill> skills)
    {
        if (skills.Count == 0) return "";
        var sb = new StringBuilder();
        sb.AppendLine("relevant skill guidance (expert playbooks — follow them where they apply):");
        foreach (var s in skills)
        {
            sb.AppendLine($"\n### skill: {s.Name}");
            try
            {
                var body = StripFrontmatter(File.ReadAllText(s.Path));
                sb.AppendLine(body.Length <= 1800 ? body : body[..1800] + "\n… [truncated]");
            }
            catch { sb.AppendLine(s.Description); }
        }
        return sb.ToString().Trim();
    }

    private static string StripFrontmatter(string content)
    {
        var m = FrontmatterRx().Match(content);
        return (m.Success ? content[m.Length..] : content).Trim();
    }

    private static readonly HashSet<string> Stop = new(StringComparer.OrdinalIgnoreCase)
    {
        "the","and","for","with","that","this","build","make","create","want","need",
        "please","using","use","into","your","you","app","application","some","like",
    };

    [GeneratedRegex(@"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n", RegexOptions.Singleline)]
    private static partial Regex FrontmatterRx();

    [GeneratedRegex(@"[a-z0-9]+")]
    private static partial Regex WordRx();

    private static Regex FieldRx(string field) =>
        new($@"^{field}\s*:\s*(.+)$", RegexOptions.Multiline | RegexOptions.IgnoreCase);
}
