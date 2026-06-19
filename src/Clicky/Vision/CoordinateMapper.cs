namespace Clicky.Vision;

/// <summary>
/// Maps model pixel coordinates (in screenshot/JPEG space) to physical desktop
/// points. Shared by pointing (fly-to) and the action system (click/drag/draw).
/// No Y-flip needed on Windows — screenshot and desktop are both top-left origin.
/// </summary>
public static class CoordinateMapper
{
    public static (double X, double Y)? ToPhysical(
        int x, int y, int? screenNumber, IReadOnlyList<CapturedScreen> screens)
    {
        if (screens.Count == 0) return null;

        CapturedScreen cap;
        if (screenNumber is int n && n >= 1 && n <= screens.Count)
            cap = screens[n - 1];
        else
            cap = screens.FirstOrDefault(s => s.IsCursorScreen) ?? screens[0];

        double cx = Math.Clamp(x, 0, cap.JpegWidth - 1);
        double cy = Math.Clamp(y, 0, cap.JpegHeight - 1);

        double physX = cap.Bounds.X + (cx / cap.JpegWidth) * cap.Bounds.Width;
        double physY = cap.Bounds.Y + (cy / cap.JpegHeight) * cap.Bounds.Height;
        return (physX, physY);
    }

    /// <summary>Map a screenshot-space rectangle to a physical desktop rectangle.</summary>
    public static (double X, double Y, double W, double H)? RectToPhysical(
        int x, int y, int w, int h, int? screenNumber, IReadOnlyList<CapturedScreen> screens)
    {
        var tl = ToPhysical(x, y, screenNumber, screens);
        if (tl is not { } p) return null;

        CapturedScreen cap;
        if (screenNumber is int n && n >= 1 && n <= screens.Count) cap = screens[n - 1];
        else cap = screens.FirstOrDefault(s => s.IsCursorScreen) ?? screens[0];

        double sx = cap.Bounds.Width / (double)cap.JpegWidth;
        double sy = cap.Bounds.Height / (double)cap.JpegHeight;
        return (p.X, p.Y, w * sx, h * sy);
    }
}
