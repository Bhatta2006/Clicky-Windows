using System.Runtime.InteropServices;
using Clicky.Core;

namespace Clicky.Input;

/// <summary>
/// Low-level mouse hook (WH_MOUSE_LL) used for "Point &amp; Ask" lasso selection during
/// push-to-talk. It is <b>armed only while Ctrl+Alt is held</b> (<see cref="Arm"/> installs the
/// hook, <see cref="Disarm"/> removes it) so there is zero global mouse overhead at idle.
///
/// While armed it repurposes the left mouse button as an annotation tool:
///   • left button DOWN / UP are <b>swallowed</b> (the callback returns non-zero) so the app
///     underneath never receives the click — the drag can't select text, move a window, or
///     press a button.
///   • mouse MOVE is passed through, so the real cursor keeps moving and the user sees where
///     they are tracing; the underlying app gets only hover moves (no button state), so it
///     never enters a drag of its own.
///
/// Callbacks arrive on the thread that installed the hook. <see cref="Arm"/> is called from the
/// Ctrl+Alt key handler, which runs on the UI thread, so all events are raised there and may
/// touch the overlay directly. Coordinates are physical desktop pixels.
/// </summary>
public sealed class MouseHook : IDisposable
{
    public event Action<int, int>? LeftDown;
    public event Action<int, int>? Moved;
    public event Action<int, int>? LeftUp;

    private const int WH_MOUSE_LL    = 14;
    private const int WM_MOUSEMOVE   = 0x0200;
    private const int WM_LBUTTONDOWN = 0x0201;
    private const int WM_LBUTTONUP   = 0x0202;

    private readonly LowLevelMouseProc _proc;  // kept alive to avoid GC of the delegate
    private IntPtr _hookId = IntPtr.Zero;

    public MouseHook() => _proc = HookCallback;

    /// <summary>Install the hook (idempotent). Call when push-to-talk starts.</summary>
    public void Arm()
    {
        if (_hookId != IntPtr.Zero) return;
        _hookId = SetWindowsHookEx(WH_MOUSE_LL, _proc, IntPtr.Zero, 0);
        if (_hookId == IntPtr.Zero)
            Log.Error($"Failed to install mouse hook (err {Marshal.GetLastWin32Error()})");
    }

    /// <summary>Remove the hook (idempotent). Call when push-to-talk ends.</summary>
    public void Disarm()
    {
        if (_hookId == IntPtr.Zero) return;
        UnhookWindowsHookEx(_hookId);
        _hookId = IntPtr.Zero;
    }

    private IntPtr HookCallback(int nCode, IntPtr wParam, IntPtr lParam)
    {
        if (nCode >= 0)
        {
            int msg = (int)wParam;
            // MSLLHOOKSTRUCT begins with POINT pt { int x; int y; } — read directly.
            int x = Marshal.ReadInt32(lParam, 0);
            int y = Marshal.ReadInt32(lParam, 4);

            switch (msg)
            {
                case WM_LBUTTONDOWN:
                    LeftDown?.Invoke(x, y);
                    return new IntPtr(1);          // swallow: app never sees the press
                case WM_LBUTTONUP:
                    LeftUp?.Invoke(x, y);
                    return new IntPtr(1);          // swallow: app never sees the release
                case WM_MOUSEMOVE:
                    Moved?.Invoke(x, y);
                    break;                          // pass through: cursor keeps moving
            }
        }
        return CallNextHookEx(_hookId, nCode, wParam, lParam);
    }

    public void Dispose() => Disarm();

    // ── Win32 ────────────────────────────────────────────────────────────────
    private delegate IntPtr LowLevelMouseProc(int nCode, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    private static extern IntPtr SetWindowsHookEx(int idHook, LowLevelMouseProc lpfn, IntPtr hMod, uint dwThreadId);

    [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool UnhookWindowsHookEx(IntPtr hhk);

    [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    private static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);
}
