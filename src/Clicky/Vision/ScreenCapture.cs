using System.Drawing;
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
    // Smaller, lighter screenshots → fewer image tokens → faster model prefill.
    // Still legible enough for pointing/clicking. Coordinates are reported relative
    // to these dimensions, so any size maps back correctly.
    private const int MaxDimension = 1024;
    private const long JpegQuality = 72L;

    public static List<CapturedScreen> CaptureAll()
    {
        var result = new List<CapturedScreen>();
        var cursor = WinForms.Cursor.Position;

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

            try
            {
                var (jpeg, jw, jh) = CaptureScreen(screen.Bounds);
                string label = BuildLabel(number, total, isCursor, jw, jh);
                result.Add(new CapturedScreen(jpeg, jw, jh, screen.Bounds, number, isCursor, label));
            }
            catch (Exception ex)
            {
                Log.Error($"Failed to capture screen {number}", ex);
            }
        }

        return result;
    }

    private static (byte[] jpeg, int w, int h) CaptureScreen(Rectangle bounds)
    {
        using var full = new Bitmap(bounds.Width, bounds.Height, PixelFormat.Format24bppRgb);
        using (var g = Graphics.FromImage(full))
            g.CopyFromScreen(bounds.X, bounds.Y, 0, 0, bounds.Size, CopyPixelOperation.SourceCopy);

        // Downscale so the longest edge is <= MaxDimension (keeps tokens/latency down).
        double scale = Math.Min(1.0, MaxDimension / (double)Math.Max(bounds.Width, bounds.Height));
        int w = Math.Max(1, (int)Math.Round(bounds.Width * scale));
        int h = Math.Max(1, (int)Math.Round(bounds.Height * scale));

        using var scaled = (scale < 1.0) ? new Bitmap(full, w, h) : null;
        var toEncode = scaled ?? full;

        using var ms = new MemoryStream();
        toEncode.Save(ms, JpegEncoder(), JpegParams());
        return (ms.ToArray(), toEncode.Width, toEncode.Height);
    }

    private static string BuildLabel(int number, int total, bool isCursor, int w, int h)
    {
        string dims = $" (image dimensions: {w}x{h} pixels)";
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
