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
/// and an annotation layer (used by later phases for highlight/draw). All drawing
/// happens on the UI thread; the window never receives input (capture-excluded).
/// </summary>
public sealed class OverlayWindow : Window
{
    public static readonly Color CursorBlue = Color.FromRgb(0x33, 0x80, 0xFF);

    public Rect MonitorBounds { get; }   // physical pixels on the virtual desktop
    public double DpiScale { get; private set; } = 1.0;

    private readonly Canvas _root = new();
    public Canvas AnnotationLayer { get; } = new();   // for Phase 3/4 draws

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
                Width = 3,
                Height = 6,
                RadiusX = 1.5,
                RadiusY = 1.5,
                Fill = new SolidColorBrush(CursorBlue),
                Effect = new DropShadowEffect { Color = CursorBlue, BlurRadius = 6, ShadowDepth = 0, Opacity = 0.8 },
            };
            Canvas.SetLeft(bar, 8 + i * 6);
            _bars[i] = bar;
            _waveform.Children.Add(bar);
        }
        LayoutBars();

        // Spinner: trimmed circle arc that rotates forever.
        _spinner = new Path
        {
            Stroke = new SolidColorBrush(CursorBlue),
            StrokeThickness = 3,
            StrokeStartLineCap = PenLineCap.Round,
            StrokeEndLineCap = PenLineCap.Round,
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
            Foreground = Brushes.White,
            FontSize = 12,
            FontWeight = FontWeights.Medium,
            TextWrapping = TextWrapping.NoWrap,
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
        var hwnd = NativeOverlay.GetHwnd(this);
        NativeOverlay.MakeOverlay(hwnd);
        DpiScale = NativeOverlay.DpiScaleFor(hwnd);
        NativeOverlay.PlaceAt(hwnd,
            (int)MonitorBounds.X, (int)MonitorBounds.Y,
            (int)MonitorBounds.Width, (int)MonitorBounds.Height);
    }

    // ── Public API (called by OverlayController on the UI thread) ───────────────

    /// <summary>Convert a physical desktop point to this window's local DIU coords.</summary>
    public Point PhysicalToLocal(double physX, double physY) =>
        new((physX - MonitorBounds.X) / DpiScale, (physY - MonitorBounds.Y) / DpiScale);

    public bool ContainsPhysical(double physX, double physY) =>
        physX >= MonitorBounds.X && physX < MonitorBounds.X + MonitorBounds.Width &&
        physY >= MonitorBounds.Y && physY < MonitorBounds.Y + MonitorBounds.Height;

    public void SetMode(CursorMode mode)
    {
        _cursorGroup.Visibility = mode == CursorMode.Hidden ? Visibility.Collapsed : Visibility.Visible;
        _triangle.Visibility = mode == CursorMode.Triangle ? Visibility.Visible : Visibility.Collapsed;
        _waveform.Visibility = mode == CursorMode.Waveform ? Visibility.Visible : Visibility.Collapsed;
        _spinner.Visibility = mode == CursorMode.Spinner ? Visibility.Visible : Visibility.Collapsed;
    }

    /// <summary>Center the cursor group at a local DIU point.</summary>
    public void MoveToLocal(Point local)
    {
        Canvas.SetLeft(_cursorGroup, local.X - 20);
        Canvas.SetTop(_cursorGroup, local.Y - 20);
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
        // Profile gives the classic tall-center waveform.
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

    // ── Annotations (highlight + Phase 4 drawing) ───────────────────────────────

    /// <summary>Add an annotation element that auto-fades after <paramref name="ttl"/> (0 = permanent until cleared).</summary>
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

    public void AddHighlight(Rect local, TimeSpan ttl)
    {
        var r = new Rectangle
        {
            Width = local.Width,
            Height = local.Height,
            RadiusX = 6,
            RadiusY = 6,
            Fill = new SolidColorBrush(Color.FromArgb(40, 0x33, 0x80, 0xFF)),
            Stroke = new SolidColorBrush(CursorBlue),
            StrokeThickness = 2,
            Effect = new DropShadowEffect { Color = CursorBlue, BlurRadius = 14, ShadowDepth = 0, Opacity = 0.7 },
        };
        Canvas.SetLeft(r, local.X);
        Canvas.SetTop(r, local.Y);
        AddAnnotation(r, ttl);
    }

    public void ClearAnnotations() => AnnotationLayer.Children.Clear();

    // ── Drawing primitives (local DIU coords) ───────────────────────────────────
    private SolidColorBrush Blue() => new(CursorBlue);
    private DropShadowEffect Glow() => new() { Color = CursorBlue, BlurRadius = 10, ShadowDepth = 0, Opacity = 0.7 };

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
        var head = new Polygon
        {
            Points = new PointCollection { b, p1, p2 },
            Fill = Blue(),
            Effect = Glow(),
        };
        AddAnnotation(head, ttl);
    }

    public void DrawRectLocal(Rect r, TimeSpan ttl)
    {
        var rect = new Rectangle
        {
            Width = r.Width, Height = r.Height, RadiusX = 4, RadiusY = 4,
            Stroke = Blue(), StrokeThickness = 3, Fill = Brushes.Transparent,
            Effect = Glow(),
        };
        Canvas.SetLeft(rect, r.X);
        Canvas.SetTop(rect, r.Y);
        AddAnnotation(rect, ttl);
    }

    public void DrawEllipseLocal(Rect r, TimeSpan ttl)
    {
        var el = new Ellipse
        {
            Width = r.Width, Height = r.Height,
            Stroke = Blue(), StrokeThickness = 3, Fill = Brushes.Transparent,
            Effect = Glow(),
        };
        Canvas.SetLeft(el, r.X);
        Canvas.SetTop(el, r.Y);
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
            Data = pts.Count >= 3 ? SmoothGeometry(pts) : LineGeometry(pts),
            Effect = Glow(),
        };
        AddAnnotation(path, ttl);
    }

    private static Geometry LineGeometry(IList<Point> pts)
    {
        var fig = new PathFigure { StartPoint = pts[0] };
        for (int i = 1; i < pts.Count; i++) fig.Segments.Add(new LineSegment(pts[i], true));
        var g = new PathGeometry(); g.Figures.Add(fig); return g;
    }

    /// <summary>Catmull-Rom spline through the points, emitted as cubic beziers.</summary>
    private static Geometry SmoothGeometry(IList<Point> p)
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
        var g = new PathGeometry(); g.Figures.Add(fig); return g;
    }

    // ── internals ──────────────────────────────────────────────────────────────
    private void LayoutBars()
    {
        for (int i = 0; i < _bars.Length; i++)
        {
            _bars[i].Height = 6;
            Canvas.SetTop(_bars[i], 17);
        }
    }

    private void PositionBubble(Point cursorLocal)
    {
        _bubble.Measure(new Size(double.PositiveInfinity, double.PositiveInfinity));
        Canvas.SetLeft(_bubble, cursorLocal.X + 24);
        Canvas.SetTop(_bubble, cursorLocal.Y - 10);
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
        var g = new PathGeometry();
        g.Figures.Add(fig);
        return g;
    }
}
