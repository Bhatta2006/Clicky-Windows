using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.RegularExpressions;

namespace Clicky.Core.Background;

/// <summary>
/// Lightweight web access for background workers: fetch a URL as readable text,
/// or run a quick web search. Best-effort and resilient — on any failure it
/// returns an error string the agent can read rather than throwing.
/// </summary>
public static partial class WebTools
{
    private static readonly HttpClient Http = CreateClient();

    private static HttpClient CreateClient()
    {
        var http = new HttpClient { Timeout = TimeSpan.FromSeconds(30) };
        http.DefaultRequestHeaders.UserAgent.ParseAdd(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Clicky/1.0");
        return http;
    }

    public static async Task<string> FetchAsync(string url, CancellationToken ct)
    {
        try
        {
            if (!url.StartsWith("http", StringComparison.OrdinalIgnoreCase)) url = "https://" + url;
            using var resp = await Http.GetAsync(url, ct);
            var raw = await resp.Content.ReadAsStringAsync(ct);
            var text = HtmlToText(raw);
            return text.Length <= 5000 ? text : text[..5000] + "\n… [truncated]";
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested) { throw; }
        catch (Exception ex) { return $"[fetch failed] {ex.Message}"; }
    }

    public static async Task<string> SearchAsync(string query, CancellationToken ct)
    {
        try
        {
            var url = "https://html.duckduckgo.com/html/?q=" + Uri.EscapeDataString(query);
            using var resp = await Http.GetAsync(url, ct);
            var html = await resp.Content.ReadAsStringAsync(ct);

            var sb = new StringBuilder();
            int n = 0;
            foreach (Match m in ResultRx().Matches(html))
            {
                var title = HtmlToText(m.Groups["title"].Value).Trim();
                var snippet = HtmlToText(m.Groups["snip"].Value).Trim();
                if (title.Length == 0) continue;
                sb.AppendLine($"- {title}");
                if (snippet.Length > 0) sb.AppendLine($"  {snippet}");
                if (++n >= 6) break;
            }
            return sb.Length == 0 ? "[no results]" : sb.ToString().TrimEnd();
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested) { throw; }
        catch (Exception ex) { return $"[search failed] {ex.Message}"; }
    }

    private static string HtmlToText(string html)
    {
        if (string.IsNullOrEmpty(html)) return "";
        html = ScriptStyleRx().Replace(html, " ");
        html = TagRx().Replace(html, " ");
        html = WebUtility.HtmlDecode(html);
        html = WhitespaceRx().Replace(html, " ");
        return html.Trim();
    }

    // DuckDuckGo HTML results: a result anchor followed by a snippet anchor.
    [GeneratedRegex(
        "result__a[^>]*>(?<title>.*?)</a>.*?result__snippet[^>]*>(?<snip>.*?)</a>",
        RegexOptions.Singleline | RegexOptions.IgnoreCase)]
    private static partial Regex ResultRx();

    [GeneratedRegex(@"<(script|style)[^>]*>.*?</\1>", RegexOptions.Singleline | RegexOptions.IgnoreCase)]
    private static partial Regex ScriptStyleRx();

    [GeneratedRegex("<[^>]+>")]
    private static partial Regex TagRx();

    [GeneratedRegex(@"\s+")]
    private static partial Regex WhitespaceRx();
}
