using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using WinForms = System.Windows.Forms;
using Clicky.Core;

namespace Clicky.Vision;

/// <summary>One captured monitor: JPEG bytes + geometry for coordinate mapping.</summary>
public sealed record CapturedScreen(
    byte[] Jpeg,
    int JpegWidth,
    int JpegHeight,
    Rectangle Bounds,      // physical pixel bounds on the virtual desktop
    int Number,            // 1-based, cursor screen first
    bool IsCursorScreen,
    string Label);

/// <summary>
/// Captures every monitor as a downscaled JPEG, labels each, and sorts the
/// cursor's screen first (matching Hey Clicky's CompanionScreenCaptureUtility).
/// Used both to feed the vision model and to map its pixel coordinates back to
/// real screen positions.
/// </summary>
public static class ScreenCapture
{
    // Balance of detail (small buttons/logos stay legible) vs. tokens/latency.
    // Coordinates are reported relative to these dimensions, so any size maps back.
    private const int MaxDimension = 1280;
    private const long JpegQuality = 82L;

    // Spacing (in image pixels) of the coordinate grid overlaid on each screenshot.
    // Fine grid (GridMini) helps interpolate for small targets; coarse grid (GridStep)
    // carries the labeled numbers. Vision models guess raw pixel positions badly;
    // a labeled grid lets them read coordinates off the nearest gridlines instead.
    private const int GridStep = 100;
    private const int GridMini = 50; // unlabeled mid-point line between each pair

    public static List<CapturedScreen> CaptureAll() => CaptureAll(null);

    /// <summary>
    /// Capture all screens. When <paramref name="elements"/> is non-empty, each
    /// screen gets a faint coordinate grid (halved alpha) PLUS numbered SoM
    /// badges drawn over the matching UIA elements. When null or empty, the full
    /// grid is drawn as usual (fallback path for games / unautomatable apps).
    /// </summary>
    public static List<CapturedScreen> CaptureAll(IReadOnlyList<UiaElement>? elements)
    {
        var result = new List<CapturedScreen>();
        var cursor = WinForms.Cursor.Position;

        bool hasSom = elements is { Count: > 0 };

        // Order screens with the cursor's screen first.
        var screens = WinForms.Screen.AllScreens
            .OrderByDescending(s => s.Bounds.Contains(cursor))
            .ToList();

        int total = screens.Count;
        for (int i = 0; i < total; i++)
        {
            var screen = screens[i];
            bool isCursor = screen.Bounds.Contains(cursor);
            int number = i + 1;

            // Filter elements whose center falls on this physical screen.
            var screenElements = hasSom
                ? elements!.Where(e =>
                {
                    double cx = (e.Bounds.Left + e.Bounds.Right) / 2;
                    double cy = (e.Bounds.Top  + e.Bounds.Bottom) / 2;
                    return screen.Bounds.Contains((int)cx, (int)cy);
                }).ToList()
                : null;

            try
            {
                var (jpeg, jw, jh) = CaptureScreen(screen.Bounds, screenElements);
                string label = BuildLabel(number, total, isCursor, jw, jh, hasSom);
                result.Add(new CapturedScreen(jpeg, jw, jh, screen.Bounds, number, isCursor, label));
            }
            catch (Exception ex)
            {
                Log.Error($"Failed to capture screen {number}", ex);
            }
        }

        return result;
    }

    /// <summary>
    /// Grab a single rectangular region of the desktop (physical pixels) as a clean JPEG —
    /// no coordinate grid, no badges, no downscale. Used for "Point &amp; Ask" focused crops:
    /// one small <see cref="Graphics.CopyFromScreen(int,int,int,int,System.Drawing.Size)"/> of
    /// just the region, so we never re-capture or recompress the whole screen. The overlay's
    /// selection stroke is capture-excluded, so it never bleeds into the crop.
    /// </summary>
    public static (byte[] jpeg, int w, int h) CaptureRegion(Rectangle physical)
    {
        int w = Math.Max(1, physical.Width);
        int h = Math.Max(1, physical.Height);

        using var bmp = new Bitmap(w, h, PixelFormat.Format24bppRgb);
        using (var g = Graphics.FromImage(bmp))
            g.CopyFromScreen(physical.X, physical.Y, 0, 0, new Size(w, h), CopyPixelOperation.SourceCopy);

        using var ms = new MemoryStream();
        bmp.Save(ms, JpegEncoder(), JpegParams());
        return (ms.ToArray(), w, h);
    }

    private static (byte[] jpeg, int w, int h) CaptureScreen(
        Rectangle bounds,
        IReadOnlyList<UiaElement>? elements)
    {
        using var full = new Bitmap(bounds.Width, bounds.Height, PixelFormat.Format24bppRgb);
        using (var g = Graphics.FromImage(full))
            g.CopyFromScreen(bounds.X, bounds.Y, 0, 0, bounds.Size, CopyPixelOperation.SourceCopy);

        // Downscale so the longest edge is <= MaxDimension (keeps tokens/latency down).
        double scale = Math.Min(1.0, MaxDimension / (double)Math.Max(bounds.Width, bounds.Height));
        int w = Math.Max(1, (int)Math.Round(bounds.Width * scale));
        int h = Math.Max(1, (int)Math.Round(bounds.Height * scale));

        Bitmap? scaled = null;
        if (scale < 1.0)
        {
            scaled = new Bitmap(w, h, PixelFormat.Format24bppRgb);
            using var sg = Graphics.FromImage(scaled);
            sg.InterpolationMode = InterpolationMode.HighQualityBicubic;
            sg.PixelOffsetMode = PixelOffsetMode.HighQuality;
            sg.DrawImage(full, 0, 0, w, h);
        }
        var toEncode = scaled ?? full;

        bool hasSom = elements is { Count: > 0 };

        // In SoM mode the grid uses halved alpha so badges stand out.
        DrawCoordinateGrid(toEncode, alphaMult: hasSom ? 0.45f : 1.0f);

        if (hasSom)
        {
            double scaleX = toEncode.Width  / (double)bounds.Width;
            double scaleY = toEncode.Height / (double)bounds.Height;
            DrawSomBadges(toEncode, elements!, bounds, scaleX, scaleY);
        }

        try
        {
            using var ms = new MemoryStream();
            toEncode.Save(ms, JpegEncoder(), JpegParams());
            return (ms.ToArray(), toEncode.Width, toEncode.Height);
        }
        finally { scaled?.Dispose(); }
    }

    /// <summary>
    /// Draws a coordinate grid on the bitmap so the model can read pixel positions
    /// from the nearest gridlines instead of guessing.
    ///
    /// Three tiers:
    ///   - 50 px  — very faint tick (helps interpolate small targets)
    ///   - 100 px — faint labeled line
    ///   - 500 px — bold labeled line with a larger font
    /// Labels appear on all four edges so the model always has a reference nearby.
    ///
    /// <paramref name="alphaMult"/> scales all alpha values — use 0.45 in SoM mode
    /// so the grid is a faint backdrop behind the element badges.
    /// </summary>
    private static void DrawCoordinateGrid(Bitmap bmp, float alphaMult = 1f)
    {
        int A(int a) => Math.Clamp((int)(a * alphaMult), 0, 255);

        using var g = Graphics.FromImage(bmp);
        g.SmoothingMode = SmoothingMode.None;
        g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;

        using var mini   = new Pen(Color.FromArgb(A(28),  255, 30, 30));  // 50 px — barely visible tick
        using var thin   = new Pen(Color.FromArgb(A(60),  255, 30, 30));  // 100 px
        using var bold   = new Pen(Color.FromArgb(A(115), 255, 30, 30));  // 500 px
        using var fontSm = new Font("Consolas", 11f, FontStyle.Bold, GraphicsUnit.Pixel);
        using var fontLg = new Font("Consolas", 14f, FontStyle.Bold, GraphicsUnit.Pixel);
        using var bg     = new SolidBrush(Color.FromArgb(160, 0, 0, 0));
        using var fg     = new SolidBrush(Color.FromArgb(240, 255, 235, 40));

        // Vertical lines (constant x)
        for (int x = GridMini; x < bmp.Width; x += GridMini)
        {
            bool isMajor  = x % GridStep == 0;
            bool is500    = x % 500 == 0;
            var pen  = is500 ? bold : isMajor ? thin : mini;
            var font = is500 ? fontLg : fontSm;
            g.DrawLine(pen, x, 0, x, bmp.Height);
            if (isMajor)
            {
                var label = x.ToString();
                DrawLabel(g, font, bg, fg, label, x + 2, 1);
                var sz = g.MeasureString(label, font);
                DrawLabel(g, font, bg, fg, label, x + 2, bmp.Height - sz.Height - 1);
            }
        }

        // Horizontal lines (constant y)
        for (int y = GridMini; y < bmp.Height; y += GridMini)
        {
            bool isMajor  = y % GridStep == 0;
            bool is500    = y % 500 == 0;
            var pen  = is500 ? bold : isMajor ? thin : mini;
            var font = is500 ? fontLg : fontSm;
            g.DrawLine(pen, 0, y, bmp.Width, y);
            if (isMajor)
            {
                var label = y.ToString();
                DrawLabel(g, font, bg, fg, label, 1, y + 2);
                var sz = g.MeasureString(label, font);
                DrawLabel(g, font, bg, fg, label, bmp.Width - sz.Width - 1, y + 2);
            }
        }
    }

    private static void DrawLabel(Graphics g, Font font, Brush bg, Brush fg, string text, float x, float y)
    {
        var size = g.MeasureString(text, font);
        g.FillRectangle(bg, x, y, size.Width, size.Height);
        g.DrawString(text, font, fg, x, y);
    }

    /// <summary>
    /// Draws numbered yellow badges over each UIA element bounding box.
    /// Badge numbers match the IDs in the element manifest so the LLM can
    /// resolve an element by name without needing pixel coordinates.
    /// </summary>
    private static void DrawSomBadges(
        Bitmap bmp,
        IReadOnlyList<UiaElement> elements,
        Rectangle screen,
        double scaleX,
        double scaleY)
    {
        using var g           = Graphics.FromImage(bmp);
        using var outlinePen  = new Pen(Color.FromArgb(190, 255, 220, 0), 1.5f);
        using var badgeBg     = new SolidBrush(Color.FromArgb(210, 20, 20, 20));
        using var badgeText   = new SolidBrush(Color.FromArgb(255, 255, 230, 60));
        using var font        = new Font("Consolas", 10f, FontStyle.Bold, GraphicsUnit.Pixel);

        g.SmoothingMode     = SmoothingMode.None;
        g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;

        foreach (var el in elements)
        {
            float imgLeft = (float)((el.Bounds.Left - screen.X) * scaleX);
            float imgTop  = (float)((el.Bounds.Top  - screen.Y) * scaleY);
            float imgW    = (float)(el.Bounds.Width  * scaleX);
            float imgH    = (float)(el.Bounds.Height * scaleY);

            // Skip elements fully outside the image.
            if (imgLeft + imgW < 0 || imgLeft > bmp.Width ||
                imgTop  + imgH < 0 || imgTop  > bmp.Height) continue;

            // Translucent yellow outline around the element.
            g.DrawRectangle(outlinePen, imgLeft, imgTop, imgW, imgH);

            // Badge label: " N "
            string label = $" {el.Id} ";
            var textSize = g.MeasureString(label, font);
            float bx = Math.Clamp(imgLeft, 0, bmp.Width  - textSize.Width);
            // Place badge above the element if there's room; otherwise inside.
            float by = imgTop - textSize.Height >= 0
                ? imgTop - textSize.Height
                : imgTop;

            g.FillRectangle(badgeBg, bx, by, textSize.Width, textSize.Height);
            g.DrawString(label, font, badgeText, bx, by);
        }
    }

    private static string BuildLabel(int number, int total, bool isCursor, int w, int h, bool hasSom = false)
    {
        string dims = hasSom
            ? $" (image dimensions: {w}x{h} pixels; numbered badges mark interactable elements — " +
              "use [CLICKID:n] to click them; faint red grid is a fallback for unlabelled targets)"
            : $" (image dimensions: {w}x{h} pixels; a red coordinate grid is " +
              "overlaid with pixel numbers labeled along every edge — read target " +
              "coordinates from the nearest gridlines)";
        if (total == 1)
            return $"the user's screen (cursor is here){dims}";
        return isCursor
            ? $"screen {number} of {total} — cursor is on this screen (primary focus){dims}"
            : $"screen {number} of {total} — secondary screen{dims}";
    }

    private static ImageCodecInfo JpegEncoder() =>
        ImageCodecInfo.GetImageEncoders().First(c => c.FormatID == ImageFormat.Jpeg.Guid);

    private static EncoderParameters JpegParams()
    {
        var p = new EncoderParameters(1);
        p.Param[0] = new EncoderParameter(Encoder.Quality, JpegQuality);
        return p;
    }
}
