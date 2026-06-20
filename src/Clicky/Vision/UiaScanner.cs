using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Automation;
using Clicky.Core;

namespace Clicky.Vision;

/// <summary>
/// Scans the foreground window's UI Automation tree to extract interactable
/// elements and their bounding boxes in physical screen coordinates.
///
/// Uses System.Windows.Automation (ships with WPF, no extra NuGet needed).
/// Runs FindAll on a background thread with a hard timeout so a slow or
/// unresponsive app never blocks the agent pipeline.
/// </summary>
public static class UiaScanner
{
    [DllImport("user32.dll")] private static extern nint GetForegroundWindow();
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(nint hWnd, StringBuilder sb, int capacity);

    private static readonly ControlType[] InteractableTypes =
    [
        ControlType.Button,
        ControlType.Edit,
        ControlType.ComboBox,
        ControlType.CheckBox,
        ControlType.RadioButton,
        ControlType.MenuItem,
        ControlType.ListItem,
        ControlType.Hyperlink,
        ControlType.TabItem,
        ControlType.TreeItem,
        ControlType.Spinner,
    ];

    public sealed record ScanResult(List<UiaElement> Elements, string WindowTitle);

    /// <summary>
    /// Scan the current foreground window. Always returns quickly — if the UIA
    /// tree takes longer than <paramref name="timeoutMs"/> ms to walk, returns
    /// whatever elements were found so far (or an empty list).
    /// </summary>
    public static ScanResult Scan(int maxElements = 80, int timeoutMs = 300)
    {
        try
        {
            var hwnd = GetForegroundWindow();
            if (hwnd == 0) return new ScanResult([], "");

            var titleSb = new StringBuilder(256);
            GetWindowText(hwnd, titleSb, titleSb.Capacity);
            string title = titleSb.ToString();

            // FindAll is synchronous and can block; run it on a pool thread with timeout.
            var findTask = Task.Run(() => FindElements(hwnd, maxElements));
            bool done = findTask.Wait(timeoutMs);

            var elements = done ? findTask.Result : [];
            Log.Info($"[UIA] scanned {elements.Count} elements from \"{title}\"" +
                     (done ? "" : " (timed out)"));
            return new ScanResult(elements, title);
        }
        catch (Exception ex)
        {
            Log.Error("UIA scan failed", ex);
            return new ScanResult([], "");
        }
    }

    private static List<UiaElement> FindElements(nint hwnd, int max)
    {
        AutomationElement root;
        try { root = AutomationElement.FromHandle(hwnd); }
        catch { return []; }

        Condition condition = new OrCondition(
            InteractableTypes
                .Select(t => (Condition)new PropertyCondition(AutomationElement.ControlTypeProperty, t))
                .ToArray());

        AutomationElementCollection found;
        try { found = root.FindAll(TreeScope.Descendants, condition); }
        catch { return []; }

        var result = new List<UiaElement>(Math.Min(found.Count, max));
        int id = 1;

        foreach (AutomationElement el in found)
        {
            if (id > max) break;
            try
            {
                if (el.Current.IsOffscreen) continue;
                if (!el.Current.IsEnabled) continue;

                var rect = el.Current.BoundingRectangle;
                if (rect.IsEmpty || rect.Width < 3 || rect.Height < 3) continue;

                string name = el.Current.Name.Trim();
                if (string.IsNullOrWhiteSpace(name))
                    name = el.Current.AutomationId.Trim();
                if (string.IsNullOrWhiteSpace(name))
                    name = el.Current.ControlType.ProgrammaticName.Replace("ControlType.", "");

                string typeName = el.Current.ControlType.ProgrammaticName
                    .Replace("ControlType.", "");

                result.Add(new UiaElement(id++, typeName, name, rect));
            }
            catch { /* skip elements that throw during property access */ }
        }

        return result;
    }

    /// <summary>
    /// Serialises the element list into the compact text manifest injected into
    /// the LLM observation message alongside the SoM screenshot.
    /// </summary>
    public static string BuildManifest(IReadOnlyList<UiaElement> elements, string windowTitle)
    {
        if (elements.Count == 0) return "";

        var sb = new StringBuilder();
        if (!string.IsNullOrWhiteSpace(windowTitle))
            sb.AppendLine($"[Active Window: {windowTitle}]");
        sb.AppendLine("Interactable Elements:");
        foreach (var el in elements)
            sb.AppendLine($"[{el.Id}] {el.ControlType} \"{el.Name}\"");
        sb.Append("(use [CLICKID:n] to interact — numbers match the badges on the screenshot)");
        return sb.ToString();
    }
}
