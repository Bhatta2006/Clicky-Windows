using System.Diagnostics;
using System.Windows;
using System.Windows.Threading;
using WinForms = System.Windows.Forms;
using Clicky.Core;

namespace Clicky.Overlay;

/// <summary>
/// Owns one <see cref="OverlayWindow"/> per monitor and drives a fully virtual
/// agent cursor that is completely independent of the real system cursor.
///
/// Two modes:
///   Idle   — virtual cursor smoothly trails the real cursor (~280 ms lag).
///   Agent  — virtual cursor is locked to the last action target; it does NOT
///            drift back to the real cursor between agent steps.  The agent
///            calls <see cref="SetAgentMode"/> to enter/leave this mode.
///
/// <see cref="FlyToAsync"/> is thread-safe: dispatches internally and completes
/// only when the arc + landing pulse finish, so the agent loop can await it.
/// The real system cursor is never touched.
/// </summary>
public sealed class OverlayController
{
    // Offset of the virtual cursor from the real cursor while idle.
    private const int OffsetX = 30;
    private const int OffsetY = 25;

    // Lerp alpha per 60 fps tick while in idle follow mode.
    // 0.12 → ~280 ms effective lag.
    private const double FollowAlpha = 0.12;

    private readonly List<OverlayWindow> _windows = new();
    private readonly DispatcherTimer _followTimer;
    private readonly Dispatcher _dispatcher;

    // Virtual cursor — physical desktop pixels.
    private double _vx, _vy;
    private bool _vInitialized;

    // _flying     : arc or pulse animation is in progress.
    // _drawActive : fly+draw sequence is running; cursor must stay pinned until complete.
    // _agentActive: agent pipeline is active; cursor stays at last target between steps.
    private bool _flying;
    private bool _drawActive;
    private bool _agentActive;

    private CursorMode _mode = CursorMode.Triangle;
    private float _power;
    private OverlayWindow? _active;
    private DispatcherTimer? _bubbleTimer;

    public OverlayController()
    {
        _dispatcher = Dispatcher.CurrentDispatcher;

        foreach (var screen in WinForms.Screen.AllScreens)
        {
            var b = screen.Bounds;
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

    // ── Public API ───────────────────────────────────────────────────────────────

    public void SetVoiceState(VoiceState state)
    {
        _mode = state switch
        {
            VoiceState.Listening  => CursorMode.Waveform,
            VoiceState.Processing => CursorMode.Spinner,
            _                     => CursorMode.Triangle,
        };
    }

    public void SetPower(float level) => _power = level;

    /// <summary>The virtual cursor's current position in physical desktop pixels — used to anchor the chat box.</summary>
    public (double X, double Y) VirtualCursorPosition
    {
        get { EnsureInitialized(); return (_vx, _vy); }
    }

    /// <summary>
    /// Called by CompanionManager to pin/unpin the virtual cursor from the real one.
    /// While active the cursor stays at the last action target; on deactivate it
    /// smoothly drifts back to the real cursor via the normal follow lerp.
    /// </summary>
    public void SetAgentMode(bool active) => _agentActive = active;

    /// <summary>Show a transient speech bubble near the virtual cursor (welcome / onboarding).</summary>
    public void ShowMessage(string text, double seconds = 3.5)
    {
        if (_flying) return;
        EnsureInitialized();

        var win = FindWindow(_vx, _vy);
        if (win is null) return;

        win.SetMode(CursorMode.Triangle);
        var local = win.PhysicalToLocal(_vx, _vy);
        win.MoveToLocal(local);
        win.ShowBubble(text, local);

        StartBubbleTimer(seconds);
    }

    /// <summary>
    /// Thread-safe.  Flies the virtual cursor from its current position to
    /// (physX, physY) on a Bézier arc, plays a landing pulse, optionally shows
    /// a label bubble, then returns.  Real cursor is never moved.
    /// </summary>
    public Task FlyToAsync(double physX, double physY, string? label)
    {
        var tcs = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        _dispatcher.InvokeAsync(async () =>
        {
            await FlyToInternalAsync(physX, physY, label);
            tcs.TrySetResult();
        });
        return tcs.Task;
    }

    public Task HighlightAsync(double physX, double physY, double physW, double physH, double seconds = 2.5)
        => DispatchDrawAsync(async () =>
        {
            await FlyToInternalAsync(physX, physY, null);
            var win = FindWindow(physX + physW / 2, physY + physH / 2) ?? FindWindow(physX, physY);
            if (win is null) return;
            var tl = win.PhysicalToLocal(physX, physY);
            await win.AddHighlightAnimated(
                new Rect(tl.X, tl.Y, physW / win.DpiScale, physH / win.DpiScale),
                TimeSpan.FromSeconds(seconds));
        }, "Highlight");

    public void Highlight(double physX, double physY, double physW, double physH, double seconds = 2.5)
        => _ = HighlightAsync(physX, physY, physW, physH, seconds);

    public void ClearAnnotations()
    {
        foreach (var w in _windows) w.ClearAnnotations();
    }

    // ── Selection lasso (Point & Ask) ─────────────────────────────────────────────
    // Live freehand stroke the user traces while circling a region during push-to-talk.
    // Rendered on the monitor that owns the stroke's start point; points crossing into
    // another monitor simply clip at the edge. Called on the UI thread from the mouse hook.
    private OverlayWindow? _selectionWindow;

    /// <summary>Begin a new lasso anchored on the monitor under the start point.</summary>
    public void BeginSelection(double physX, double physY) => RunUi(() =>
        _selectionWindow = FindWindow(physX, physY) ?? _windows.FirstOrDefault());

    /// <summary>Update the live lasso with the full physical-coordinate point list traced so far.</summary>
    public void UpdateSelection(IReadOnlyList<(double X, double Y)> physPts) => RunUi(() =>
    {
        var win = _selectionWindow;
        if (win is null || physPts.Count == 0) return;
        var locals = physPts.Select(p => win.PhysicalToLocal(p.X, p.Y)).ToList();
        win.SetSelectionStroke(locals);
    });

    /// <summary>Erase the lasso from every monitor and forget the anchor.</summary>
    public void ClearSelection() => RunUi(() =>
    {
        foreach (var w in _windows) w.ClearSelectionStroke();
        _selectionWindow = null;
    });

    private void RunUi(Action a)
    {
        if (_dispatcher.CheckAccess()) a();
        else _dispatcher.InvokeAsync(a);
    }

    public void Stop()
    {
        _followTimer.Stop();
        foreach (var w in _windows) { try { w.Close(); } catch { } }
        _windows.Clear();
    }

    // ── Drawing (physical desktop coords) ────────────────────────────────────────
    // Drawings are DYNAMIC: each shape animates on, then auto-fades after DrawTtl so
    // stale annotations clear themselves once clicky has moved on. The window is
    // generous enough that a multi-shape diagram (e.g. a tree's edges + nodes, all
    // emitted together in one response) stays fully visible while clicky explains it,
    // then fades cleanly. [CLEAR] removes everything immediately; starting a new task
    // also wipes the canvas via ClearAnnotations().
    private static readonly TimeSpan DrawTtl = TimeSpan.FromSeconds(20);

    public Task DrawLineAsync(double x1, double y1, double x2, double y2)
        => DispatchDrawAsync(async () =>
        {
            await FlyToInternalAsync(x1, y1, null);
            var win = FindWindow((x1 + x2) / 2, (y1 + y2) / 2) ?? FindWindow(x1, y1);
            if (win is null) return;
            await win.DrawLineAnimated(win.PhysicalToLocal(x1, y1), win.PhysicalToLocal(x2, y2), DrawTtl);
        }, "DrawLine");

    public void DrawLine(double x1, double y1, double x2, double y2) => _ = DrawLineAsync(x1, y1, x2, y2);

    public Task DrawArrowAsync(double x1, double y1, double x2, double y2)
        => DispatchDrawAsync(async () =>
        {
            await FlyToInternalAsync(x1, y1, null);
            var win = FindWindow((x1 + x2) / 2, (y1 + y2) / 2) ?? FindWindow(x1, y1);
            if (win is null) return;
            await win.DrawArrowAnimated(win.PhysicalToLocal(x1, y1), win.PhysicalToLocal(x2, y2), DrawTtl);
        }, "DrawArrow");

    public void DrawArrow(double x1, double y1, double x2, double y2) => _ = DrawArrowAsync(x1, y1, x2, y2);

    public Task DrawRectAsync(double x, double y, double w, double h)
        => DispatchDrawAsync(async () =>
        {
            await FlyToInternalAsync(x, y, null);
            var win = FindWindow(x + w / 2, y + h / 2) ?? FindWindow(x, y);
            if (win is null) return;
            var tl = win.PhysicalToLocal(x, y);
            await win.DrawRectAnimated(new Rect(tl.X, tl.Y, w / win.DpiScale, h / win.DpiScale), DrawTtl);
        }, "DrawRect");

    public void DrawRect(double x, double y, double w, double h) => _ = DrawRectAsync(x, y, w, h);

    public Task DrawEllipseAsync(double x, double y, double w, double h)
        => DispatchDrawAsync(async () =>
        {
            await FlyToInternalAsync(x + w / 2, y + h / 2, null);
            var win = FindWindow(x + w / 2, y + h / 2) ?? FindWindow(x, y);
            if (win is null) return;
            var tl = win.PhysicalToLocal(x, y);
            await win.DrawEllipseAnimated(new Rect(tl.X, tl.Y, w / win.DpiScale, h / win.DpiScale), DrawTtl);
        }, "DrawEllipse");

    public void DrawEllipse(double x, double y, double w, double h) => _ = DrawEllipseAsync(x, y, w, h);

    public Task DrawCurveAsync(IReadOnlyList<(double X, double Y)> pts)
    {
        if (pts.Count == 0) return Task.CompletedTask;
        return DispatchDrawAsync(async () =>
        {
            await FlyToInternalAsync(pts[0].X, pts[0].Y, null);
            var win = FindWindow(pts[0].X, pts[0].Y);
            if (win is null) return;
            var locals = pts.Select(p => win.PhysicalToLocal(p.X, p.Y)).ToList();
            await win.DrawCurveAnimated(locals, DrawTtl);
        }, "DrawCurve");
    }

    public void DrawCurve(IReadOnlyList<(double X, double Y)> pts) => _ = DrawCurveAsync(pts);

    public Task DrawNodeAsync(double physCX, double physCY, double physR, string label)
        => DispatchDrawAsync(async () =>
        {
            await FlyToInternalAsync(physCX, physCY, null);
            var win = FindWindow(physCX, physCY);
            if (win is null) return;
            var local = win.PhysicalToLocal(physCX, physCY);
            await win.DrawNodeAnimated(local, physR / win.DpiScale, label, DrawTtl);
        }, "DrawNode");

    public void DrawNode(double physCX, double physCY, double physR, string label)
        => _ = DrawNodeAsync(physCX, physCY, physR, label);

    /// <summary>Marshal an async draw action to the UI dispatcher, pinning the cursor for the full duration.</summary>
    private Task DispatchDrawAsync(Func<Task> action, string name)
    {
        var tcs = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        _dispatcher.InvokeAsync(async () =>
        {
            _drawActive = true;   // pin cursor: suppresses FollowTick lerp until we're done
            try   { await action(); }
            catch (Exception ex) { Log.Error($"{name} failed", ex); }
            finally
            {
                _drawActive = false;   // release: cursor smoothly drifts back to mouse
                tcs.TrySetResult();
            }
        });
        return tcs.Task;
    }

    // ── Idle follow (UI thread, 60 fps) ──────────────────────────────────────────

    private void FollowTick()
    {
        EnsureInitialized();

        if (!_flying && !_drawActive)
        {
            if (_agentActive)
            {
                // Agent is working: keep virtual cursor exactly where it is.
                // When the agent finishes (_agentActive = false) the lerp below
                // will resume and smoothly glide the cursor back to the real mouse.
            }
            else
            {
                var (cx, cy) = NativeOverlay.CursorPos();
                double tx = cx + OffsetX, ty = cy + OffsetY;
                _vx += (tx - _vx) * FollowAlpha;
                _vy += (ty - _vy) * FollowAlpha;
            }
        }

        var win = FindWindow(_vx, _vy);
        if (win is null) return;

        ShowOn(win, _mode, _vx, _vy, rotation: -35, scale: 1.0);
        if (_mode == CursorMode.Waveform) win.SetPower(_power);
    }

    // ── Core flight (UI thread) ──────────────────────────────────────────────────

    private async Task FlyToInternalAsync(double physX, double physY, string? label)
    {
        if (_flying) return;
        _flying = true;
        HideBubbles();
        StopBubbleTimer();
        try
        {
            await ArcAsync(_vx, _vy, physX, physY);
            _vx = physX;
            _vy = physY;

            // Landing pulse: quick scale bounce so the user registers "arrived here".
            await LandPulseAsync(physX, physY);

            if (!string.IsNullOrWhiteSpace(label))
            {
                ShowBubble(physX, physY, label);
                StartBubbleTimer(4.0);
            }
        }
        catch (Exception ex) { Log.Error("Flight failed", ex); }
        finally { _flying = false; }
    }

    // ── Bézier arc ───────────────────────────────────────────────────────────────

    private async Task ArcAsync(double x0, double y0, double x1, double y1)
    {
        double dist = Math.Sqrt((x1 - x0) * (x1 - x0) + (y1 - y0) * (y1 - y0));
        if (dist < 2) return;

        // 0.35–0.9 s based on distance.  Faster than before so the user sees action,
        // but the landing pulse + agent-lock give enough visual weight on arrival.
        double dur  = Math.Clamp(dist / 1200.0, 0.35, 0.9);
        double arcH = Math.Min(dist * 0.18, 60);

        double mx = (x0 + x1) / 2, my = (y0 + y1) / 2 - arcH;

        await AnimateAsync(dur, p =>
        {
            double t  = EaseInOut(p);
            double u  = 1 - t;
            double px = u * u * x0 + 2 * u * t * mx + t * t * x1;
            double py = u * u * y0 + 2 * u * t * my + t * t * y1;

            _vx = px; _vy = py;

            double tanx  = 2 * u * (mx - x0) + 2 * t * (x1 - mx);
            double tany  = 2 * u * (my - y0) + 2 * t * (y1 - my);
            double rot   = Math.Atan2(tany, tanx) * 180 / Math.PI + 90;
            double scale = 1.0 + Math.Sin(p * Math.PI) * 0.25;  // swells mid-arc

            var win = FindWindow(px, py);
            if (win is not null) ShowOn(win, CursorMode.Triangle, px, py, rot, scale);
        });
    }

    /// <summary>
    /// Quick decaying-oscillation bounce when the cursor lands.
    /// Scale: 1.0 → 1.35 (peak at t≈0) → 0.97 (slight undershoot) → 1.0 (settled).
    /// Duration: 300 ms.
    /// </summary>
    private async Task LandPulseAsync(double physX, double physY)
    {
        var win = FindWindow(physX, physY);
        if (win is null) return;

        await AnimateAsync(0.30, p =>
        {
            // Decaying cosine: peaks immediately, decays to neutral.
            double scale = 1.0 + 0.35 * Math.Exp(-p * 9) * Math.Cos(p * Math.PI * 3);
            win.SetMode(CursorMode.Triangle);
            var local = win.PhysicalToLocal(physX, physY);
            win.MoveToLocal(local);
            win.SetTriangleTransform(-35, scale);
        });

        // Settle to exactly 1.0 after the pulse.
        var w2 = FindWindow(physX, physY);
        w2?.SetTriangleTransform(-35, 1.0);
    }

    private static double EaseInOut(double t) =>
        t < 0.5 ? 4 * t * t * t : 1 - Math.Pow(-2 * t + 2, 3) / 2;

    private static Task AnimateAsync(double seconds, Action<double> onProgress)
    {
        var tcs   = new TaskCompletionSource();
        var sw    = Stopwatch.StartNew();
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

    // ── Rendering helpers ────────────────────────────────────────────────────────

    private void ShowOn(OverlayWindow win, CursorMode mode,
                        double physX, double physY, double rotation, double scale)
    {
        if (_active is not null && !ReferenceEquals(_active, win))
            _active.SetMode(CursorMode.Hidden);
        _active = win;

        win.EnsureTopmost();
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

    private void StartBubbleTimer(double seconds)
    {
        StopBubbleTimer();
        _bubbleTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(seconds) };
        _bubbleTimer.Tick += (_, _) => { StopBubbleTimer(); HideBubbles(); };
        _bubbleTimer.Start();
    }

    private void StopBubbleTimer()
    {
        _bubbleTimer?.Stop();
        _bubbleTimer = null;
    }

    private OverlayWindow? FindWindow(double physX, double physY) =>
        _windows.FirstOrDefault(w => w.ContainsPhysical(physX, physY));

    private void EnsureInitialized()
    {
        if (_vInitialized) return;
        var (cx, cy) = NativeOverlay.CursorPos();
        _vx = cx + OffsetX;
        _vy = cy + OffsetY;
        _vInitialized = true;
    }
}
