using Clicky.Input;
using Clicky.Overlay;
using Clicky.Vision;
using Drawing = System.Drawing;
using WinForms = System.Windows.Forms;

namespace Clicky.Core;

/// <summary>
/// Owns the "Point &amp; Ask" lasso lifecycle during push-to-talk. While armed it listens to the
/// <see cref="MouseHook"/>, accumulates the traced points, drives the <see cref="OverlayController"/>
/// live lasso, and on mouse-up produces a <see cref="UserSelection"/> (bounding box clamped to one
/// monitor, resolved screen number, DPI). Drags below <see cref="MinDragPx"/> are discarded so a tiny
/// accidental click never grounds the model.
///
/// All callbacks arrive on the UI thread (the hook is armed from the Ctrl+Alt handler), so no extra
/// marshalling is needed here.
/// </summary>
public sealed class SelectionManager
{
    // A drag whose bounding box is smaller than this (physical px) is treated as a stray click.
    private const int MinDragPx = 8;
    // Only record a new point once the cursor has moved this far — keeps the list bounded on fast scribbles.
    private const double MinPointStepPx = 3.0;

    private readonly MouseHook _hook;
    private readonly OverlayController _overlay;

    private readonly List<(double X, double Y)> _points = new();
    private bool _dragging;
    private UserSelection? _pending;

    public SelectionManager(MouseHook hook, OverlayController overlay)
    {
        _hook = hook;
        _overlay = overlay;
        _hook.LeftDown += OnLeftDown;
        _hook.Moved    += OnMoved;
        _hook.LeftUp   += OnLeftUp;
    }

    /// <summary>Start a fresh selection window (push-to-talk pressed). Installs the mouse hook.</summary>
    public void Arm()
    {
        Reset();
        _overlay.ClearSelection();   // wipe any lasso left over from a prior turn
        _hook.Arm();
    }

    /// <summary>Stop intercepting the mouse (push-to-talk released). Any pending selection survives
    /// for <see cref="Take"/>; the lasso stays drawn until the request starts or is cancelled.</summary>
    public void Disarm() => _hook.Disarm();

    /// <summary>Return and consume the selection the user drew this turn (null if none / too small).</summary>
    public UserSelection? Take()
    {
        var s = _pending;
        _pending = null;
        return s;
    }

    /// <summary>Discard the in-progress/pending selection and wipe the lasso (Escape, new request).</summary>
    public void Cancel()
    {
        Reset();
        _hook.Disarm();
        _overlay.ClearSelection();
    }

    // ── Mouse hook events (UI thread) ────────────────────────────────────────────
    private void OnLeftDown(int x, int y)
    {
        _dragging = true;
        _points.Clear();
        _points.Add((x, y));
        _overlay.BeginSelection(x, y);
        _overlay.UpdateSelection(_points);
    }

    private void OnMoved(int x, int y)
    {
        if (!_dragging) return;
        var (lx, ly) = _points[^1];
        if (Math.Abs(x - lx) < MinPointStepPx && Math.Abs(y - ly) < MinPointStepPx) return;
        _points.Add((x, y));
        _overlay.UpdateSelection(_points);
    }

    private void OnLeftUp(int x, int y)
    {
        if (!_dragging) return;
        _dragging = false;
        _points.Add((x, y));
        _pending = Build(_points);
        if (_pending is null) _overlay.ClearSelection();   // too small — drop the stray stroke
    }

    // ── Build the immutable selection ────────────────────────────────────────────
    private static UserSelection? Build(IReadOnlyList<(double X, double Y)> raw)
    {
        if (raw.Count < 2) return null;

        // Clamp every point into the virtual desktop so off-screen drags stay valid.
        var vd = WinForms.SystemInformation.VirtualScreen;
        var pts = raw
            .Select(p => (X: Math.Clamp(p.X, vd.Left, vd.Right - 1),
                          Y: Math.Clamp(p.Y, vd.Top,  vd.Bottom - 1)))
            .ToList();

        int minX = (int)pts.Min(p => p.X), maxX = (int)pts.Max(p => p.X);
        int minY = (int)pts.Min(p => p.Y), maxY = (int)pts.Max(p => p.Y);
        if (maxX - minX < MinDragPx && maxY - minY < MinDragPx) return null;

        var box = Drawing.Rectangle.FromLTRB(minX, minY, maxX, maxY);
        int cx = box.X + box.Width / 2, cy = box.Y + box.Height / 2;

        // Resolve the monitor under the selection centre using the SAME ordering as
        // ScreenCapture.CaptureAll (cursor screen first) so ScreenNumber matches the
        // image labels the model sees. Clamp the box to that monitor.
        var cursor = WinForms.Cursor.Position;
        var ordered = WinForms.Screen.AllScreens
            .OrderByDescending(s => s.Bounds.Contains(cursor))
            .ToList();
        int idx = ordered.FindIndex(s => s.Bounds.Contains(cx, cy));
        if (idx < 0) idx = 0;
        var mon = ordered[idx].Bounds;
        box = Drawing.Rectangle.Intersect(box, mon);
        if (box.Width < 1 || box.Height < 1) return null;

        return new UserSelection(pts, box, idx + 1, mon, DpiScaleFor(mon));
    }

    private static double DpiScaleFor(Drawing.Rectangle mon)
    {
        // Per-monitor DPI from the device context at the monitor's top-left.
        try
        {
            using var g = Drawing.Graphics.FromHwnd(IntPtr.Zero);
            return g.DpiX / 96.0;
        }
        catch { return 1.0; }
    }

    private void Reset()
    {
        _dragging = false;
        _points.Clear();
        _pending = null;
    }
}
