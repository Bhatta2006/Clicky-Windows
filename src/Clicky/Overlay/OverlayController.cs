using System.Diagnostics;
using System.Windows;
using System.Windows.Threading;
using WinForms = System.Windows.Forms;
using Clicky.Core;
using Point = System.Windows.Point;

namespace Clicky.Overlay;

/// <summary>
/// Owns one <see cref="OverlayWindow"/> per monitor and drives the tutor cursor:
/// 60 fps cursor-follow, voice-state visuals (triangle / waveform / spinner), and
/// the quadratic-bezier "fly to element, point, fly back" animation.
///
/// Everything here runs on the UI thread (DispatcherTimers + async animation),
/// so there are no cross-thread UI violations.
/// </summary>
public sealed class OverlayController
{
    private const int OffsetX = 35;   // physical px the buddy sits off the real cursor
    private const int OffsetY = 25;

    private readonly List<OverlayWindow> _windows = new();
    private readonly DispatcherTimer _followTimer;

    private CursorMode _mode = CursorMode.Triangle;
    private bool _flying;
    private float _power;
    private OverlayWindow? _active;

    public OverlayController()
    {
        foreach (var screen in WinForms.Screen.AllScreens)
        {
            var b = screen.Bounds; // physical px (process is PerMonitorV2)
            var win = new OverlayWindow(new Rect(b.X, b.Y, b.Width, b.Height));
            win.Show();
            _windows.Add(win);
        }

        _followTimer = new DispatcherTimer(DispatcherPriority.Render)
        {
            Interval = TimeSpan.FromMilliseconds(16),
        };
        _followTimer.Tick += (_, _) => FollowTick();
        _followTimer.Start();
    }

    // ── Public API (UI thread) ──────────────────────────────────────────────────
    public void SetVoiceState(VoiceState state)
    {
        _mode = state switch
        {
            VoiceState.Listening => CursorMode.Waveform,
            VoiceState.Processing => CursorMode.Spinner,
            _ => CursorMode.Triangle,
        };
    }

    public void SetPower(float level) => _power = level;

    /// <summary>Show a transient speech bubble near the cursor (welcome/onboarding).</summary>
    public void ShowMessage(string text, double seconds = 3.5)
    {
        if (_flying) return;
        var (cx, cy) = NativeOverlay.CursorPos();
        var win = FindWindow(cx + OffsetX, cy + OffsetY) ?? FindWindow(cx, cy);
        if (win is null) return;

        win.SetMode(CursorMode.Triangle);
        var local = win.PhysicalToLocal(cx + OffsetX, cy + OffsetY);
        win.MoveToLocal(local);
        win.ShowBubble(text, local);

        var t = new DispatcherTimer { Interval = TimeSpan.FromSeconds(seconds) };
        t.Tick += (_, _) => { t.Stop(); HideBubbles(); };
        t.Start();
    }

    /// <summary>Fly the cursor to a physical screen point, point + speak-bubble, then return.</summary>
    public async void FlyToAsync(double physX, double physY, string? label)
    {
        if (_flying) return;
        _flying = true;
        try
        {
            var (sx, sy) = NativeOverlay.CursorPos();
            var (tx, ty) = ClampToMonitor(physX + 8, physY + 12);

            await ArcAsync(sx, sy, tx, ty);                 // fly out
            ShowBubble(tx, ty, string.IsNullOrWhiteSpace(label) ? RandomPhrase() : label!);
            await Task.Delay(3000);                          // point for 3s
            HideBubbles();

            var (cx, cy) = NativeOverlay.CursorPos();        // fly back to wherever the mouse is now
            await ArcAsync(tx, ty, cx, cy);
        }
        catch (Exception ex) { Log.Error("Flight failed", ex); }
        finally { _flying = false; }
    }

    /// <summary>Highlight a physical-desktop rectangle for a few seconds.</summary>
    public void Highlight(double physX, double physY, double physW, double physH, double seconds = 2.5)
    {
        var win = FindWindow(physX + physW / 2, physY + physH / 2) ?? FindWindow(physX, physY);
        if (win is null) return;
        var tl = win.PhysicalToLocal(physX, physY);
        win.AddHighlight(new Rect(tl.X, tl.Y, physW / win.DpiScale, physH / win.DpiScale),
            TimeSpan.FromSeconds(seconds));
    }

    public void ClearAnnotations()
    {
        foreach (var w in _windows) w.ClearAnnotations();
    }

    // ── Drawing (physical desktop coords) ───────────────────────────────────────
    private static TimeSpan DrawTtl => TimeSpan.FromSeconds(6);

    public void DrawLine(double x1, double y1, double x2, double y2)
    {
        var win = FindWindow((x1 + x2) / 2, (y1 + y2) / 2) ?? FindWindow(x1, y1);
        win?.DrawLineLocal(win.PhysicalToLocal(x1, y1), win.PhysicalToLocal(x2, y2), DrawTtl);
    }

    public void DrawArrow(double x1, double y1, double x2, double y2)
    {
        var win = FindWindow((x1 + x2) / 2, (y1 + y2) / 2) ?? FindWindow(x1, y1);
        win?.DrawArrowLocal(win.PhysicalToLocal(x1, y1), win.PhysicalToLocal(x2, y2), DrawTtl);
    }

    public void DrawRect(double x, double y, double w, double h)
    {
        var win = FindWindow(x + w / 2, y + h / 2) ?? FindWindow(x, y);
        if (win is null) return;
        var tl = win.PhysicalToLocal(x, y);
        win.DrawRectLocal(new Rect(tl.X, tl.Y, w / win.DpiScale, h / win.DpiScale), DrawTtl);
    }

    public void DrawEllipse(double x, double y, double w, double h)
    {
        var win = FindWindow(x + w / 2, y + h / 2) ?? FindWindow(x, y);
        if (win is null) return;
        var tl = win.PhysicalToLocal(x, y);
        win.DrawEllipseLocal(new Rect(tl.X, tl.Y, w / win.DpiScale, h / win.DpiScale), DrawTtl);
    }

    public void DrawCurve(IReadOnlyList<(double X, double Y)> pts)
    {
        if (pts.Count == 0) return;
        var win = FindWindow(pts[0].X, pts[0].Y);
        if (win is null) return;
        var locals = pts.Select(p => win.PhysicalToLocal(p.X, p.Y)).ToList();
        win.DrawCurveLocal(locals, DrawTtl);
    }

    public void Stop()
    {
        _followTimer.Stop();
        foreach (var w in _windows) { try { w.Close(); } catch { } }
        _windows.Clear();
    }

    // ── Follow loop ─────────────────────────────────────────────────────────────
    private void FollowTick()
    {
        if (_flying) return;

        var (cx, cy) = NativeOverlay.CursorPos();
        var win = FindWindow(cx + OffsetX, cy + OffsetY) ?? FindWindow(cx, cy);
        if (win is null) return;

        ShowOn(win, _mode, cx + OffsetX, cy + OffsetY, rotation: -35, scale: 1.0);
        if (_mode == CursorMode.Waveform) win.SetPower(_power);
    }

    // ── Bezier flight ───────────────────────────────────────────────────────────
    private async Task ArcAsync(double x0, double y0, double x1, double y1)
    {
        double dist = Math.Sqrt((x1 - x0) * (x1 - x0) + (y1 - y0) * (y1 - y0));
        double dur = Math.Clamp(dist / 800.0, 0.6, 1.4);
        double arcH = Math.Min(dist * 0.2, 80);

        // Control point: midpoint raised "up" for a parabolic arc.
        double mx = (x0 + x1) / 2, my = (y0 + y1) / 2 - arcH;

        await AnimateAsync(dur, p =>
        {
            double t = p * p * (3 - 2 * p);               // smoothstep
            double u = 1 - t;
            double px = u * u * x0 + 2 * u * t * mx + t * t * x1;
            double py = u * u * y0 + 2 * u * t * my + t * t * y1;

            double tanx = 2 * u * (mx - x0) + 2 * t * (x1 - mx);
            double tany = 2 * u * (my - y0) + 2 * t * (y1 - my);
            double rot = Math.Atan2(tany, tanx) * 180 / Math.PI + 90;

            double scale = 1.0 + Math.Sin(p * Math.PI) * 0.3;

            var win = FindWindow(px, py);
            if (win is not null) ShowOn(win, CursorMode.Triangle, px, py, rot, scale);
        });
    }

    private static Task AnimateAsync(double seconds, Action<double> onProgress)
    {
        var tcs = new TaskCompletionSource();
        var sw = Stopwatch.StartNew();
        var timer = new DispatcherTimer(DispatcherPriority.Render)
        { Interval = TimeSpan.FromMilliseconds(16) };
        timer.Tick += (_, _) =>
        {
            double p = Math.Min(1.0, sw.Elapsed.TotalSeconds / seconds);
            try { onProgress(p); } catch (Exception ex) { Log.Error("anim step", ex); }
            if (p >= 1.0) { timer.Stop(); tcs.TrySetResult(); }
        };
        timer.Start();
        return tcs.Task;
    }

    // ── Rendering helpers ───────────────────────────────────────────────────────
    private void ShowOn(OverlayWindow win, CursorMode mode, double physX, double physY, double rotation, double scale)
    {
        if (_active is not null && !ReferenceEquals(_active, win))
            _active.SetMode(CursorMode.Hidden);
        _active = win;

        win.SetMode(mode);
        var local = win.PhysicalToLocal(physX, physY);
        win.MoveToLocal(local);
        if (mode == CursorMode.Triangle) win.SetTriangleTransform(rotation, scale);
    }

    private void ShowBubble(double physX, double physY, string text)
    {
        var win = FindWindow(physX, physY);
        if (win is null) return;
        var local = win.PhysicalToLocal(physX, physY);
        win.ShowBubble(text, local);
    }

    private void HideBubbles()
    {
        foreach (var w in _windows) w.HideBubble();
    }

    private OverlayWindow? FindWindow(double physX, double physY) =>
        _windows.FirstOrDefault(w => w.ContainsPhysical(physX, physY));

    private (double, double) ClampToMonitor(double x, double y)
    {
        var win = FindWindow(x, y);
        if (win is null) return (x, y);
        var b = win.MonitorBounds;
        double cx = Math.Clamp(x, b.X + 20, b.X + b.Width - 20);
        double cy = Math.Clamp(y, b.Y + 20, b.Y + b.Height - 20);
        return (cx, cy);
    }

    private static readonly string[] Phrases =
        { "right here!", "this one!", "over here!", "click this!", "here it is!", "found it!" };
    private int _phraseIdx;
    private string RandomPhrase() => Phrases[_phraseIdx++ % Phrases.Length];
}
