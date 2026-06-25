using System.Runtime.InteropServices;
using System.Windows.Interop;

namespace Clicky.Overlay;

/// <summary>
/// Win32 helpers for the overlay windows: click-through + no-activate + tool-window
/// extended styles, exclusion from screen capture, exact physical-pixel placement,
/// per-window DPI, and reading the global cursor position.
/// </summary>
internal static class NativeOverlay
{
    public const int GWL_EXSTYLE = -20;
    public const int WS_EX_TRANSPARENT = 0x00000020;
    public const int WS_EX_LAYERED = 0x00080000;
    public const int WS_EX_TOOLWINDOW = 0x00000080;
    public const int WS_EX_NOACTIVATE = 0x08000000;
    public const int WS_EX_TOPMOST = 0x00000008;

    public const uint WDA_NONE = 0x00;
    public const uint WDA_EXCLUDEFROMCAPTURE = 0x11;

    private static readonly IntPtr HWND_TOPMOST = new(-1);
    private const uint SWP_NOACTIVATE = 0x0010;
    private const uint SWP_SHOWWINDOW = 0x0040;
    private const uint SWP_NOOWNERZORDER = 0x0200;

    public static IntPtr GetHwnd(System.Windows.Window w) =>
        new WindowInteropHelper(w).Handle;

    /// <summary>Make the window click-through, non-activating, hidden from Alt-Tab, and capture-excluded.</summary>
    public static void MakeOverlay(IntPtr hwnd)
    {
        int ex = GetWindowLong(hwnd, GWL_EXSTYLE);
        ex |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST;
        SetWindowLong(hwnd, GWL_EXSTYLE, ex);

        ApplyCaptureExclusion(hwnd);
    }

    /// <summary>Make a focusable Clicky popup hidden from capture without making it click-through.</summary>
    public static void MakeCaptureExcludedPopup(IntPtr hwnd)
    {
        int ex = GetWindowLong(hwnd, GWL_EXSTYLE);
        ex |= WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST;
        SetWindowLong(hwnd, GWL_EXSTYLE, ex);
        ApplyCaptureExclusion(hwnd);
    }

    /// <summary>Keep Clicky's own windows out of screenshots and screen sharing.</summary>
    public static void ApplyCaptureExclusion(IntPtr hwnd)
    {
        try { SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE); } catch { }
    }

    /// <summary>Place the window to cover exactly one monitor (physical pixels).</summary>
    public static void PlaceAt(IntPtr hwnd, int x, int y, int w, int h) =>
        SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h,
            SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_NOOWNERZORDER);

    public static void BringToTop(IntPtr hwnd) =>
        SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
            0x0001 /*SWP_NOSIZE*/ | 0x0002 /*SWP_NOMOVE*/ | SWP_NOACTIVATE | SWP_NOOWNERZORDER);

    public static double DpiScaleFor(IntPtr hwnd)
    {
        try { return GetDpiForWindow(hwnd) / 96.0; }
        catch { return 1.0; }
    }

    public static (int X, int Y) CursorPos()
    {
        GetCursorPos(out POINT p);
        return (p.X, p.Y);
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct POINT { public int X; public int Y; }

    [DllImport("user32.dll", SetLastError = true)]
    private static extern int GetWindowLong(IntPtr hWnd, int nIndex);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern int SetWindowLong(IntPtr hWnd, int nIndex, int dwNewLong);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter,
        int X, int Y, int cx, int cy, uint uFlags);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool SetWindowDisplayAffinity(IntPtr hWnd, uint dwAffinity);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetCursorPos(out POINT lpPoint);

    [DllImport("user32.dll")]
    private static extern uint GetDpiForWindow(IntPtr hWnd);
}
