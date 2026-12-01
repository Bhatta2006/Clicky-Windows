using System.Drawing;

namespace Clicky.Vision;

/// <summary>
/// One region the user circled with the mouse during push-to-talk ("Point &amp; Ask").
/// Pure geometry + metadata in <b>physical desktop pixels</b> — no bitmap. This is the
/// reusable grounding primitive: <see cref="GroundingContext"/> crops it for the LLM, and
/// future actions (click-this, OCR-this, translate-this) can map it back through
/// <see cref="CoordinateMapper"/> using <see cref="ScreenNumber"/> + <see cref="Bounds"/>.
/// </summary>
public sealed record UserSelection(
    IReadOnlyList<(double X, double Y)> Points,
    Rectangle Bounds,        // axis-aligned bounding box, physical pixels, clamped to one monitor
    int ScreenNumber,        // 1-based, matching CapturedScreen.Number (cursor screen first)
    Rectangle ScreenBounds,  // physical bounds of the monitor the selection lives on
    double DpiScale)
{
    public Point Center => new(Bounds.X + Bounds.Width / 2, Bounds.Y + Bounds.Height / 2);
    public int Width  => Bounds.Width;
    public int Height => Bounds.Height;

    /// <summary>Coarse human description of where on its monitor the selection sits
    /// (e.g. "upper-left", "center", "lower-right") — handy context for the model.</summary>
    public string RelativePosition
    {
        get
        {
            if (ScreenBounds.Width <= 0 || ScreenBounds.Height <= 0) return "center";
            double fx = (Center.X - ScreenBounds.X) / (double)ScreenBounds.Width;
            double fy = (Center.Y - ScreenBounds.Y) / (double)ScreenBounds.Height;
            string h = fx < 0.34 ? "left"   : fx > 0.66 ? "right"  : "center";
            string v = fy < 0.34 ? "upper"  : fy > 0.66 ? "lower"  : "middle";
            if (h == "center" && v == "middle") return "center";
            return $"{v}-{h}";
        }
    }
}
