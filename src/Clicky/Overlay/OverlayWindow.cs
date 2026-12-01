using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Effects;
using System.Windows.Shapes;
using System.Windows.Threading;
using Clicky.Core;
using Point = System.Windows.Point;
using Color = System.Windows.Media.Color;
using Rectangle = System.Windows.Shapes.Rectangle;
using Brushes = System.Windows.Media.Brushes;
using Size = System.Windows.Size;

namespace Clicky.Overlay;

public enum CursorMode { Hidden, Triangle, Waveform, Spinner }

/// <summary>
/// A transparent, click-through, topmost window covering exactly one monitor.
/// Hosts the tutor cursor (triangle / waveform / spinner), the speech bubble,
/// and an annotation layer. All drawing happens on the UI thread.
/// </summary>
public sealed class OverlayWindow : Window
{
    public static readonly Color CursorBlue = Color.FromRgb(0x33, 0x80, 0xFF);

    public Rect MonitorBounds { get; }   // physical pixels on the virtual desktop
    public double DpiScale { get; private set; } = 1.0;

    private IntPtr _hwnd;
    private readonly Canvas _root = new();
    public Canvas AnnotationLayer { get; } = new();

    // Cursor visual ---------------------------------------------------------------
    private readonly Canvas _cursorGroup = new() { Width = 40, Height = 40, IsHitTestVisible = false };
    private Polygon _triangle = null!;
    private Canvas _waveform = null!;
    private Rectangle[] _bars = Array.Empty<Rectangle>();
    private Path _spinner = null!;
    private readonly RotateTransform _triRotate = new(-35, 20, 20);
    private readonly ScaleTransform _triScale = new(1, 1, 20, 20);

    // Bubble ----------------------------------------------------------------------
    private Border _bubble = null!;
    private TextBlock _bubbleText = null!;

    // Draw animation timing -------------------------------------------------------
    // How fast strokes are revealed: DIU/second. Short shapes clamp to DrawMinSec.
    private const double DrawPixelsPerSec = 500.0;
    private const double DrawMinSec       = 0.35;
    private const double DrawMaxSec       = 1.10;

    public OverlayWindow(Rect monitorBoundsPhysical)
    {
        MonitorBounds = monitorBoundsPhysical;
        WindowStyle = WindowStyle.None;
        AllowsTransparency = true;
        Background = Brushes.Transparent;
        ShowInTaskbar = false;
        ShowActivated = false;
        Topmost = true;
        ResizeMode = ResizeMode.NoResize;
        IsHitTestVisible = false;
        Focusable = false;
        WindowStartupLocation = WindowStartupLocation.Manual;
        BuildVisualTree();
        Content = _root;
        SourceInitialized += OnSourceInitialized;
    }

    private void BuildVisualTree()
    {
        _root.IsHitTestVisible = false;
        _root.Children.Add(AnnotationLayer);

        // Triangle + blue glow.
        _triangle = new Polygon
        {
            Fill = new SolidColorBrush(CursorBlue),
            Points = new PointCollection { new(20, 10.8), new(12, 24.6), new(28, 24.6) },
            Effect = new DropShadowEffect { Color = CursorBlue, BlurRadius = 12, ShadowDepth = 0, Opacity = 0.9 },
        };
        _triangle.RenderTransform = new TransformGroup { Children = { _triScale, _triRotate } };

        // Waveform: 5 bars.
        _waveform = new Canvas { Width = 40, Height = 40, Visibility = Visibility.Collapsed };
        _bars = new Rectangle[5];
        for (int i = 0; i < 5; i++)
        {
            var bar = new Rectangle
            {
                Width = 3, Height = 6, RadiusX = 1.5, RadiusY = 1.5,
                Fill = new SolidColorBrush(CursorBlue),
                Effect = new DropShadowEffect { Color = CursorBlue, BlurRadius = 6, ShadowDepth = 0, Opacity = 0.8 },
            };
            Canvas.SetLeft(bar, 8 + i * 6);
            _bars[i] = bar;
            _waveform.Children.Add(bar);
        }
        LayoutBars();

        // Spinner: trimmed arc that rotates forever.
        _spinner = new Path
        {
            Stroke = new SolidColorBrush(CursorBlue), StrokeThickness = 3,
            StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round,
            Data = BuildArc(new Point(20, 20), 9, 20, 300),
            Visibility = Visibility.Collapsed,
            Effect = new DropShadowEffect { Color = CursorBlue, BlurRadius = 8, ShadowDepth = 0, Opacity = 0.8 },
        };
        var spinRot = new RotateTransform(0, 20, 20);
        _spinner.RenderTransform = spinRot;
        var spin = new DoubleAnimation(0, 360, TimeSpan.FromSeconds(0.8)) { RepeatBehavior = RepeatBehavior.Forever };
        spinRot.BeginAnimation(RotateTransform.AngleProperty, spin);

        _cursorGroup.Children.Add(_triangle);
        _cursorGroup.Children.Add(_waveform);
        _cursorGroup.Children.Add(_spinner);
        _cursorGroup.Visibility = Visibility.Collapsed;
        _root.Children.Add(_cursorGroup);

        // Speech bubble.
        _bubbleText = new TextBlock
        {
            Foreground = Brushes.White, FontSize = 12,
            FontWeight = FontWeights.Medium, TextWrapping = TextWrapping.NoWrap,
        };
        _bubble = new Border
        {
            Background = new SolidColorBrush(CursorBlue),
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(10, 6, 10, 6),
            Child = _bubbleText,
            Visibility = Visibility.Collapsed,
            Effect = new DropShadowEffect { Color = CursorBlue, BlurRadius = 14, ShadowDepth = 0, Opacity = 0.6 },
        };
        _root.Children.Add(_bubble);
    }

    private void OnSourceInitialized(object? sender, EventArgs e)
    {
        _hwnd = NativeOverlay.GetHwnd(this);
        NativeOverlay.MakeOverlay(_hwnd);
        DpiScale = NativeOverlay.DpiScaleFor(_hwnd);
        NativeOverlay.PlaceAt(_hwnd,
            (int)MonitorBounds.X, (int)MonitorBounds.Y,
            (int)MonitorBounds.Width, (int)MonitorBounds.Height);
    }

    // ── Public API ───────────────────────────────────────────────────────────────

    public Point PhysicalToLocal(double physX, double physY) =>
        new((physX - MonitorBounds.X) / DpiScale, (physY - MonitorBounds.Y) / DpiScale);

    public bool ContainsPhysical(double physX, double physY) =>
        physX >= MonitorBounds.X && physX < MonitorBounds.X + MonitorBounds.Width &&
        physY >= MonitorBounds.Y && physY < MonitorBounds.Y + MonitorBounds.Height;

    public void SetMode(CursorMode mode)
    {
        _cursorGroup.Visibility = mode == CursorMode.Hidden ? Visibility.Collapsed : Visibility.Visible;
        _triangle.Visibility   = mode == CursorMode.Triangle ? Visibility.Visible : Visibility.Collapsed;
        _waveform.Visibility   = mode == CursorMode.Waveform ? Visibility.Visible : Visibility.Collapsed;
        _spinner.Visibility    = mode == CursorMode.Spinner  ? Visibility.Visible : Visibility.Collapsed;
    }

    public void MoveToLocal(Point local)
    {
        Canvas.SetLeft(_cursorGroup, local.X - 20);
        Canvas.SetTop(_cursorGroup,  local.Y - 20);
        if (_bubble.Visibility == Visibility.Visible) PositionBubble(local);
    }

    public void SetTriangleTransform(double rotationDeg, double scale)
    {
        _triRotate.Angle = rotationDeg;
        _triScale.ScaleX = _triScale.ScaleY = scale;
        if (_triangle.Effect is DropShadowEffect ds)
            ds.BlurRadius = 12 + (scale - 1.0) * 30;
    }

    public void SetPower(float level)
    {
        double[] profile = { 0.4, 0.7, 1.0, 0.7, 0.4 };
        for (int i = 0; i < _bars.Length; i++)
        {
            double reactive = Math.Pow(Math.Min(Math.Max(level - 0.008, 0) * 2.85, 1), 0.76) * 16 * profile[i];
            double h = 4 + reactive;
            _bars[i].Height = h;
            Canvas.SetTop(_bars[i], 20 - h / 2);
        }
    }

    public void ShowBubble(string text, Point cursorLocal)
    {
        _bubbleText.Text = text;
        _bubble.Visibility = Visibility.Visible;
        PositionBubble(cursorLocal);
        AnimateBubbleIn();
    }

    public void HideBubble() => _bubble.Visibility = Visibility.Collapsed;

    // ── Annotation helpers ────────────────────────────────────────────────────────

    /// <summary>Register an element on the annotation layer and schedule auto-fade after ttl.</summary>
    public void AddAnnotation(FrameworkElement el, TimeSpan ttl)
    {
        AnnotationLayer.Children.Add(el);
        el.BeginAnimation(OpacityProperty, new DoubleAnimation(0, 1, TimeSpan.FromMilliseconds(150)));

        if (ttl <= TimeSpan.Zero) return;
        var timer = new DispatcherTimer { Interval = ttl };
        timer.Tick += (_, _) =>
        {
            timer.Stop();
            var fade = new DoubleAnimation(1, 0, TimeSpan.FromMilliseconds(300));
            fade.Completed += (_, _) => AnnotationLayer.Children.Remove(el);
            el.BeginAnimation(OpacityProperty, fade);
        };
        timer.Start();
    }

    /// <summary>Register an element without the fade-in (used by animated draw methods that control opacity themselves).</summary>
    private void AddAnnotationRaw(FrameworkElement el, TimeSpan ttl)
    {
        AnnotationLayer.Children.Add(el);
        if (ttl <= TimeSpan.Zero) return;
        var timer = new DispatcherTimer { Interval = ttl };
        timer.Tick += (_, _) =>
        {
            timer.Stop();
            var fade = new DoubleAnimation(1, 0, TimeSpan.FromMilliseconds(300));
            fade.Completed += (_, _) => AnnotationLayer.Children.Remove(el);
            el.BeginAnimation(OpacityProperty, fade);
        };
        timer.Start();
    }

    public void AddHighlight(Rect local, TimeSpan ttl)
    {
        var r = new Rectangle
        {
            Width = local.Width, Height = local.Height, RadiusX = 6, RadiusY = 6,
            Fill = new SolidColorBrush(Color.FromArgb(40, 0x33, 0x80, 0xFF)),
            Stroke = new SolidColorBrush(CursorBlue), StrokeThickness = 2,
            Effect = new DropShadowEffect { Color = CursorBlue, BlurRadius = 14, ShadowDepth = 0, Opacity = 0.7 },
        };
        Canvas.SetLeft(r, local.X);
        Canvas.SetTop(r, local.Y);
        AddAnnotation(r, ttl);
    }

    public void ClearAnnotations()
    {
        AnnotationLayer.Children.Clear();
        _selectionStroke = null;   // it lived on the annotation layer; the clear removed it
    }

    // ── Selection lasso (Point & Ask) ─────────────────────────────────────────────
    // A single persistent polygon traced live while the user circles a region during
    // push-to-talk. Unlike the draw primitives it does NOT auto-fade — it stays until
    // the request starts (ClearAnnotations) or the selection is cancelled.
    private Polygon? _selectionStroke;

    /// <summary>Update the live lasso to the given local (DIU) points. Creates it on first call.</summary>
    public void SetSelectionStroke(IList<Point> local)
    {
        if (local.Count == 0) { ClearSelectionStroke(); return; }

        _selectionStroke ??= new Polygon
        {
            Fill   = new SolidColorBrush(Color.FromArgb(36, 0x33, 0x80, 0xFF)),
            Stroke = new SolidColorBrush(CursorBlue),
            StrokeThickness = 2,
            StrokeLineJoin = PenLineJoin.Round,
            StrokeStartLineCap = PenLineCap.Round,
            StrokeEndLineCap = PenLineCap.Round,
            Effect = new DropShadowEffect { Color = CursorBlue, BlurRadius = 10, ShadowDepth = 0, Opacity = 0.6 },
            IsHitTestVisible = false,
        };

        if (!AnnotationLayer.Children.Contains(_selectionStroke))
            AnnotationLayer.Children.Add(_selectionStroke);

        _selectionStroke.Points = new PointCollection(local);
    }

    public void ClearSelectionStroke()
    {
        if (_selectionStroke is null) return;
        AnnotationLayer.Children.Remove(_selectionStroke);
        _selectionStroke = null;
    }

    public void EnsureTopmost()
    {
        if (_hwnd != IntPtr.Zero) NativeOverlay.BringToTop(_hwnd);
    }

    public void EnsureTopmost()
    {
        if (_hwnd != IntPtr.Zero) NativeOverlay.BringToTop(_hwnd);
    }

    // ── Animated draw primitives (local DIU coords, called by OverlayController) ──

    /// <summary>
    /// Reveal a straight line progressively from A to B using StrokeDashOffset.
    /// The stroke tip sweeps from A → B matching the virtual cursor's motion.
    /// Returns a Task that completes when the reveal finishes.
    /// </summary>
    public Task DrawLineAnimated(Point a, Point b, TimeSpan ttl)
    {
        double len = Distance(a, b);
        if (len < 1) return Task.CompletedTask;

        // Use a PathGeometry (not LineGeometry) so StrokeDashOffset measures work
        // reliably – LineGeometry can have rounding issues in some WPF versions.
        var geom = MakeLineGeom(a, b);
        var path = new Path
        {
            Stroke = Blue(), StrokeThickness = 3,
            StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round,
            Data = geom,
            Effect = Glow(),
            // Dash pattern exactly equal to path length: one dash covers entire stroke.
            StrokeDashArray  = new DoubleCollection { len + 1, len + 1 },
            StrokeDashOffset = len + 1,   // fully hidden: gap fills the visible portion
        };
        AddAnnotationRaw(path, ttl);

        double dur = Math.Clamp(len / DrawPixelsPerSec, DrawMinSec, DrawMaxSec);
        var tcs = new TaskCompletionSource();
        var anim = new DoubleAnimation(len + 1, 0, TimeSpan.FromSeconds(dur))
            { EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut } };
        anim.Completed += (_, _) => tcs.TrySetResult();
        path.BeginAnimation(Path.StrokeDashOffsetProperty, anim);
        return tcs.Task;
    }

    /// <summary>
    /// Draw arrow shaft progressively, then spring-pop the arrowhead at the tip.
    /// </summary>
    public Task DrawArrowAnimated(Point a, Point b, TimeSpan ttl)
    {
        double len = Distance(a, b);
        if (len < 1) return Task.CompletedTask;

        var shaft = new Path
        {
            Stroke = Blue(), StrokeThickness = 3,
            StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round,
            Data = MakeLineGeom(a, b), Effect = Glow(),
            StrokeDashArray  = new DoubleCollection { len + 1, len + 1 },
            StrokeDashOffset = len + 1,
        };
        AddAnnotationRaw(shaft, ttl);

        double dur = Math.Clamp(len / DrawPixelsPerSec, DrawMinSec, DrawMaxSec);
        var tcs = new TaskCompletionSource();
        var shaftAnim = new DoubleAnimation(len + 1, 0, TimeSpan.FromSeconds(dur))
            { EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut } };

        shaftAnim.Completed += (_, _) =>
        {
            double ang = Math.Atan2(b.Y - a.Y, b.X - a.X);
            const double hLen = 14, spread = Math.PI / 7;
            var p1 = new Point(b.X - hLen * Math.Cos(ang - spread), b.Y - hLen * Math.Sin(ang - spread));
            var p2 = new Point(b.X - hLen * Math.Cos(ang + spread), b.Y - hLen * Math.Sin(ang + spread));
            var head = new Polygon
            {
                Points = new PointCollection { b, p1, p2 },
                Fill = Blue(), Effect = Glow(),
                RenderTransformOrigin = new Point(0.5, 0.5),
                RenderTransform = new ScaleTransform(0, 0),
            };
            AddAnnotationRaw(head, ttl);
            var sc  = (ScaleTransform)head.RenderTransform;
            var pop = new DoubleAnimation(0, 1, TimeSpan.FromMilliseconds(160))
                { EasingFunction = new BackEase { Amplitude = 0.5, EasingMode = EasingMode.EaseOut } };
            pop.Completed += (_, _) => tcs.TrySetResult();
            sc.BeginAnimation(ScaleTransform.ScaleXProperty, pop);
            sc.BeginAnimation(ScaleTransform.ScaleYProperty, pop);
        };

        shaft.BeginAnimation(Path.StrokeDashOffsetProperty, shaftAnim);
        return tcs.Task;
    }

    /// <summary>
    /// Expand a rectangle outline from its top-left corner outward,
    /// like dragging a selection box diagonally to the bottom-right.
    /// </summary>
    public Task DrawRectAnimated(Rect r, TimeSpan ttl)
    {
        var rect = new Rectangle
        {
            Width = r.Width, Height = r.Height, RadiusX = 4, RadiusY = 4,
            Stroke = Blue(), StrokeThickness = 3, Fill = Brushes.Transparent,
            Effect = Glow(),
            RenderTransformOrigin = new Point(0, 0),   // expand from top-left
            RenderTransform = new ScaleTransform(0, 0),
        };
        Canvas.SetLeft(rect, r.X);
        Canvas.SetTop(rect, r.Y);
        AddAnnotationRaw(rect, ttl);

        double diag = Math.Sqrt(r.Width * r.Width + r.Height * r.Height);
        double dur  = Math.Clamp(diag / DrawPixelsPerSec, DrawMinSec, DrawMaxSec);
        var tcs  = new TaskCompletionSource();
        var ease = new CubicEase { EasingMode = EasingMode.EaseOut };
        var sc   = (ScaleTransform)rect.RenderTransform;
        var sx   = new DoubleAnimation(0, 1, TimeSpan.FromSeconds(dur)) { EasingFunction = ease };
        var sy   = new DoubleAnimation(0, 1, TimeSpan.FromSeconds(dur)) { EasingFunction = ease };
        sx.Completed += (_, _) => tcs.TrySetResult();
        sc.BeginAnimation(ScaleTransform.ScaleXProperty, sx);
        sc.BeginAnimation(ScaleTransform.ScaleYProperty, sy);
        return tcs.Task;
    }

    /// <summary>
    /// Expand a highlight box from its top-left corner — same drag feel as DrawRectAnimated
    /// but with a translucent fill.
    /// </summary>
    public Task AddHighlightAnimated(Rect local, TimeSpan ttl)
    {
        var r = new Rectangle
        {
            Width = local.Width, Height = local.Height, RadiusX = 6, RadiusY = 6,
            Fill = new SolidColorBrush(Color.FromArgb(40, 0x33, 0x80, 0xFF)),
            Stroke = new SolidColorBrush(CursorBlue), StrokeThickness = 2,
            Effect = new DropShadowEffect { Color = CursorBlue, BlurRadius = 14, ShadowDepth = 0, Opacity = 0.7 },
            RenderTransformOrigin = new Point(0, 0),
            RenderTransform = new ScaleTransform(0, 0),
        };
        Canvas.SetLeft(r, local.X);
        Canvas.SetTop(r, local.Y);
        AddAnnotationRaw(r, ttl);

        double diag = Math.Sqrt(local.Width * local.Width + local.Height * local.Height);
        double dur  = Math.Clamp(diag / DrawPixelsPerSec, DrawMinSec, DrawMaxSec);
        var tcs  = new TaskCompletionSource();
        var ease = new CubicEase { EasingMode = EasingMode.EaseOut };
        var sc   = (ScaleTransform)r.RenderTransform;
        var sx   = new DoubleAnimation(0, 1, TimeSpan.FromSeconds(dur)) { EasingFunction = ease };
        var sy   = new DoubleAnimation(0, 1, TimeSpan.FromSeconds(dur)) { EasingFunction = ease };
        sx.Completed += (_, _) => tcs.TrySetResult();
        sc.BeginAnimation(ScaleTransform.ScaleXProperty, sx);
        sc.BeginAnimation(ScaleTransform.ScaleYProperty, sy);
        return tcs.Task;
    }

    /// <summary>
    /// Grow an ellipse from its center outward with a soft spring overshoot.
    /// </summary>
    public Task DrawEllipseAnimated(Rect r, TimeSpan ttl)
    {
        var el = new Ellipse
        {
            Width = r.Width, Height = r.Height,
            Stroke = Blue(), StrokeThickness = 3, Fill = Brushes.Transparent,
            Effect = Glow(),
            RenderTransformOrigin = new Point(0.5, 0.5),
            RenderTransform = new ScaleTransform(0, 0),
        };
        Canvas.SetLeft(el, r.X);
        Canvas.SetTop(el, r.Y);
        AddAnnotationRaw(el, ttl);

        double diameter = Math.Max(r.Width, r.Height);
        double dur  = Math.Clamp(diameter / DrawPixelsPerSec, DrawMinSec, DrawMaxSec);
        var tcs  = new TaskCompletionSource();
        var ease = new BackEase { Amplitude = 0.3, EasingMode = EasingMode.EaseOut };
        var sc   = (ScaleTransform)el.RenderTransform;
        var sx   = new DoubleAnimation(0, 1, TimeSpan.FromSeconds(dur)) { EasingFunction = ease };
        var sy   = new DoubleAnimation(0, 1, TimeSpan.FromSeconds(dur)) { EasingFunction = ease };
        sx.Completed += (_, _) => tcs.TrySetResult();
        sc.BeginAnimation(ScaleTransform.ScaleXProperty, sx);
        sc.BeginAnimation(ScaleTransform.ScaleYProperty, sy);
        return tcs.Task;
    }

    /// <summary>
    /// Trace a smooth curve (Catmull-Rom spline) progressively using StrokeDashOffset,
    /// so the stroke tip advances from the first point to the last.
    /// </summary>
    public Task DrawCurveAnimated(IList<Point> pts, TimeSpan ttl)
    {
        if (pts.Count < 2) return Task.CompletedTask;

        var geom = pts.Count >= 3 ? SmoothGeometry(pts) : MakeLineGeom(pts[0], pts[1]);
        // Approximate arc length by sampling the PathGeometry.
        double totalLen = MeasurePathLength(geom, 128);

        var path = new Path
        {
            Stroke = Blue(), StrokeThickness = 3,
            StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round,
            StrokeLineJoin = PenLineJoin.Round,
            Data = geom, Effect = Glow(),
            StrokeDashArray  = new DoubleCollection { totalLen + 1, totalLen + 1 },
            StrokeDashOffset = totalLen + 1,
        };
        AddAnnotationRaw(path, ttl);

        double dur = Math.Clamp(totalLen / DrawPixelsPerSec, DrawMinSec, DrawMaxSec);
        var tcs  = new TaskCompletionSource();
        var anim = new DoubleAnimation(totalLen + 1, 0, TimeSpan.FromSeconds(dur))
            { EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut } };
        anim.Completed += (_, _) => tcs.TrySetResult();
        path.BeginAnimation(Path.StrokeDashOffsetProperty, anim);
        return tcs.Task;
    }

    /// <summary>
    /// Draw a labeled circle node centered at <paramref name="center"/> with
    /// <paramref name="radius"/> (local DIU). The circle and label scale from the
    /// center with a spring overshoot. Used by [DRAW:NODE:cx,cy,r:label] for trees/graphs.
    /// </summary>
    public Task DrawNodeAnimated(Point center, double radius, string label, TimeSpan ttl)
    {
        var grid = new Grid
        {
            Width  = radius * 2,
            Height = radius * 2,
            RenderTransformOrigin = new Point(0.5, 0.5),
            RenderTransform = new ScaleTransform(0, 0),
        };
        Canvas.SetLeft(grid, center.X - radius);
        Canvas.SetTop(grid,  center.Y - radius);

        grid.Children.Add(new Ellipse
        {
            Stroke = Blue(), StrokeThickness = 2.5,
            Fill   = new SolidColorBrush(Color.FromArgb(45, 0x33, 0x80, 0xFF)),
            Effect = Glow(),
        });

        if (!string.IsNullOrWhiteSpace(label))
        {
            grid.Children.Add(new TextBlock
            {
                Text = label,
                Foreground  = Brushes.White,
                FontSize    = Math.Clamp(radius * 0.55, 9, 18),
                FontWeight  = FontWeights.SemiBold,
                HorizontalAlignment = System.Windows.HorizontalAlignment.Center,
                VerticalAlignment   = System.Windows.VerticalAlignment.Center,
            });
        }

        AddAnnotationRaw(grid, ttl);

        double dur = Math.Clamp(radius * 2 / DrawPixelsPerSec, DrawMinSec, DrawMaxSec);
        var tcs  = new TaskCompletionSource();
        var ease = new BackEase { Amplitude = 0.3, EasingMode = EasingMode.EaseOut };
        var sc   = (ScaleTransform)grid.RenderTransform;
        var sx   = new DoubleAnimation(0, 1, TimeSpan.FromSeconds(dur)) { EasingFunction = ease };
        var sy   = new DoubleAnimation(0, 1, TimeSpan.FromSeconds(dur)) { EasingFunction = ease };
        sx.Completed += (_, _) => tcs.TrySetResult();
        sc.BeginAnimation(ScaleTransform.ScaleXProperty, sx);
        sc.BeginAnimation(ScaleTransform.ScaleYProperty, sy);
        return tcs.Task;
    }

    // ── Sync draw primitives (kept for back-compat with non-animated callers) ────

    public void DrawLineLocal(Point a, Point b, TimeSpan ttl)
    {
        var ln = new Line
        {
            X1 = a.X, Y1 = a.Y, X2 = b.X, Y2 = b.Y,
            Stroke = Blue(), StrokeThickness = 3,
            StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round,
            Effect = Glow(),
        };
        AddAnnotation(ln, ttl);
    }

    public void DrawArrowLocal(Point a, Point b, TimeSpan ttl)
    {
        DrawLineLocal(a, b, ttl);
        double ang = Math.Atan2(b.Y - a.Y, b.X - a.X);
        const double len = 14, spread = Math.PI / 7;
        var p1 = new Point(b.X - len * Math.Cos(ang - spread), b.Y - len * Math.Sin(ang - spread));
        var p2 = new Point(b.X - len * Math.Cos(ang + spread), b.Y - len * Math.Sin(ang + spread));
        AddAnnotation(new Polygon { Points = new PointCollection { b, p1, p2 }, Fill = Blue(), Effect = Glow() }, ttl);
    }

    public void DrawRectLocal(Rect r, TimeSpan ttl)
    {
        var rect = new Rectangle
        {
            Width = r.Width, Height = r.Height, RadiusX = 4, RadiusY = 4,
            Stroke = Blue(), StrokeThickness = 3, Fill = Brushes.Transparent, Effect = Glow(),
        };
        Canvas.SetLeft(rect, r.X); Canvas.SetTop(rect, r.Y);
        AddAnnotation(rect, ttl);
    }

    public void DrawEllipseLocal(Rect r, TimeSpan ttl)
    {
        var el = new Ellipse
        {
            Width = r.Width, Height = r.Height,
            Stroke = Blue(), StrokeThickness = 3, Fill = Brushes.Transparent, Effect = Glow(),
        };
        Canvas.SetLeft(el, r.X); Canvas.SetTop(el, r.Y);
        AddAnnotation(el, ttl);
    }

    public void DrawCurveLocal(IList<Point> pts, TimeSpan ttl)
    {
        if (pts.Count < 2) return;
        var path = new Path
        {
            Stroke = Blue(), StrokeThickness = 3,
            StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round,
            StrokeLineJoin = PenLineJoin.Round,
            Data = pts.Count >= 3 ? SmoothGeometry(pts) : MakeLineGeom(pts[0], pts[1]),
            Effect = Glow(),
        };
        AddAnnotation(path, ttl);
    }

    // ── Geometry helpers ──────────────────────────────────────────────────────────

    private static PathGeometry MakeLineGeom(Point a, Point b)
    {
        var fig = new PathFigure { StartPoint = a };
        fig.Segments.Add(new LineSegment(b, true));
        var g = new PathGeometry();
        g.Figures.Add(fig);
        return g;
    }

    private static PathGeometry SmoothGeometry(IList<Point> p)
    {
        var fig = new PathFigure { StartPoint = p[0] };
        for (int i = 0; i < p.Count - 1; i++)
        {
            var p0 = i == 0 ? p[0] : p[i - 1];
            var p1 = p[i];
            var p2 = p[i + 1];
            var p3 = i + 2 < p.Count ? p[i + 2] : p[i + 1];
            var c1 = new Point(p1.X + (p2.X - p0.X) / 6.0, p1.Y + (p2.Y - p0.Y) / 6.0);
            var c2 = new Point(p2.X - (p3.X - p1.X) / 6.0, p2.Y - (p3.Y - p1.Y) / 6.0);
            fig.Segments.Add(new BezierSegment(c1, c2, p2, true));
        }
        var g = new PathGeometry();
        g.Figures.Add(fig);
        return g;
    }

    /// <summary>Approximate arc length via chord-sum on N samples.</summary>
    private static double MeasurePathLength(PathGeometry geom, int samples)
    {
        double total = 0;
        geom.GetPointAtFractionLength(0, out var prev, out _);
        for (int i = 1; i <= samples; i++)
        {
            geom.GetPointAtFractionLength((double)i / samples, out var pt, out _);
            double dx = pt.X - prev.X, dy = pt.Y - prev.Y;
            total += Math.Sqrt(dx * dx + dy * dy);
            prev = pt;
        }
        return total;
    }

    private static double Distance(Point a, Point b)
    {
        double dx = b.X - a.X, dy = b.Y - a.Y;
        return Math.Sqrt(dx * dx + dy * dy);
    }

    // ── Internals ─────────────────────────────────────────────────────────────────

    private SolidColorBrush Blue() => new(CursorBlue);
    private DropShadowEffect Glow() => new() { Color = CursorBlue, BlurRadius = 10, ShadowDepth = 0, Opacity = 0.7 };

    private void LayoutBars()
    {
        for (int i = 0; i < _bars.Length; i++) { _bars[i].Height = 6; Canvas.SetTop(_bars[i], 17); }
    }

    private void PositionBubble(Point cursorLocal)
    {
        _bubble.Measure(new Size(double.PositiveInfinity, double.PositiveInfinity));
        Canvas.SetLeft(_bubble, cursorLocal.X + 24);
        Canvas.SetTop(_bubble,  cursorLocal.Y - 10);
    }

    private void AnimateBubbleIn()
    {
        var sc = new ScaleTransform(0.6, 0.6);
        _bubble.RenderTransform = sc;
        _bubble.RenderTransformOrigin = new Point(0, 0.5);
        var a = new DoubleAnimation(0.6, 1.0, TimeSpan.FromMilliseconds(180))
            { EasingFunction = new BackEase { Amplitude = 0.4, EasingMode = EasingMode.EaseOut } };
        sc.BeginAnimation(ScaleTransform.ScaleXProperty, a);
        sc.BeginAnimation(ScaleTransform.ScaleYProperty, a);
        _bubble.BeginAnimation(OpacityProperty, new DoubleAnimation(0, 1, TimeSpan.FromMilliseconds(150)));
    }

    private static Geometry BuildArc(Point center, double radius, double startDeg, double sweepDeg)
    {
        double s = startDeg * Math.PI / 180.0;
        double e = (startDeg + sweepDeg) * Math.PI / 180.0;
        var p0 = new Point(center.X + radius * Math.Cos(s), center.Y + radius * Math.Sin(s));
        var p1 = new Point(center.X + radius * Math.Cos(e), center.Y + radius * Math.Sin(e));
        var fig = new PathFigure { StartPoint = p0 };
        fig.Segments.Add(new ArcSegment(p1, new Size(radius, radius), 0, sweepDeg > 180,
            SweepDirection.Clockwise, true));
        var g = new PathGeometry(); g.Figures.Add(fig); return g;
    }
}
