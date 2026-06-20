using System.Diagnostics;
using System.Runtime.InteropServices;
using Clicky.Core;

namespace Clicky.Input;

/// <summary>
/// Synthesizes real mouse input via Win32 SendInput. Used by the action system
/// to click / drag on the user's behalf (discrete actions — unlike the Python
/// port, the cursor is never continuously hijacked). Coordinates are physical px.
/// </summary>
public static class InputSynth
{
    public static void MoveCursor(int physX, int physY)
    {
        SendMouse(physX, physY, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE);
    }

    /// <summary>
    /// Glide the real cursor from its current position to (targetX, targetY) over
    /// <paramref name="durationMs"/> milliseconds using a cubic ease-out curve
    /// (t' = 1 − (1−t)³).  A Stopwatch drives timing so Windows scheduler jitter
    /// doesn't affect the total duration or curve shape.
    /// </summary>
    public static async Task MoveCursorSmoothlyAsync(int targetX, int targetY, int durationMs = 200)
    {
        GetCursorPos(out var origin);
        int startX = origin.X, startY = origin.Y;

        var sw = Stopwatch.StartNew();
        while (true)
        {
            double t = Math.Min(1.0, sw.Elapsed.TotalMilliseconds / durationMs);
            double eased = 1.0 - Math.Pow(1.0 - t, 3);   // cubic ease-out

            int x = startX + (int)Math.Round((targetX - startX) * eased);
            int y = startY + (int)Math.Round((targetY - startY) * eased);
            MoveCursor(x, y);

            if (t >= 1.0) break;
            await Task.Delay(8);   // ~120 Hz; Stopwatch corrects any scheduler overshoot
        }
    }

    public static async Task ClickAsync(int x, int y, MouseButton button = MouseButton.Left)
    {
        await MoveCursorSmoothlyAsync(x, y);
        await Task.Delay(30);
        Press(button, down: true);
        await Task.Delay(20);
        Press(button, down: false);
    }

    public static async Task DoubleClickAsync(int x, int y)
    {
        await MoveCursorSmoothlyAsync(x, y);
        await Task.Delay(30);
        Press(MouseButton.Left, true);
        await Task.Delay(20);
        Press(MouseButton.Left, false);
        await Task.Delay(60);
        Press(MouseButton.Left, true);
        await Task.Delay(20);
        Press(MouseButton.Left, false);
    }

    public static async Task DragAsync(int x1, int y1, int x2, int y2)
    {
        await MoveCursorSmoothlyAsync(x1, y1);
        await Task.Delay(60);
        Press(MouseButton.Left, true);
        await Task.Delay(60);

        // Ease-out drag from start to end — same Stopwatch approach as MoveCursorSmoothlyAsync.
        const int dragMs = 300;
        var sw = Stopwatch.StartNew();
        while (true)
        {
            double t     = Math.Min(1.0, sw.Elapsed.TotalMilliseconds / dragMs);
            double eased = 1.0 - Math.Pow(1.0 - t, 3);
            MoveCursor(x1 + (int)Math.Round((x2 - x1) * eased),
                       y1 + (int)Math.Round((y2 - y1) * eased));
            if (t >= 1.0) break;
            await Task.Delay(8);
        }

        await Task.Delay(40);
        Press(MouseButton.Left, false);
    }

    // ── internals ──────────────────────────────────────────────────────────────
    private static void Press(MouseButton button, bool down)
    {
        uint flag = button switch
        {
            MouseButton.Right => down ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_RIGHTUP,
            MouseButton.Middle => down ? MOUSEEVENTF_MIDDLEDOWN : MOUSEEVENTF_MIDDLEUP,
            _ => down ? MOUSEEVENTF_LEFTDOWN : MOUSEEVENTF_LEFTUP,
        };
        SendMouse(0, 0, flag);
    }

    private static void SendMouse(int physX, int physY, uint flags)
    {
        var inp = new INPUT { type = INPUT_MOUSE };
        if ((flags & MOUSEEVENTF_ABSOLUTE) != 0)
        {
            // Normalize to 0..65535 across the whole virtual desktop.
            int vsX = GetSystemMetrics(SM_XVIRTUALSCREEN);
            int vsY = GetSystemMetrics(SM_YVIRTUALSCREEN);
            int vsW = Math.Max(1, GetSystemMetrics(SM_CXVIRTUALSCREEN));
            int vsH = Math.Max(1, GetSystemMetrics(SM_CYVIRTUALSCREEN));
            inp.U.mi.dx = (int)Math.Round((physX - vsX) * 65535.0 / vsW);
            inp.U.mi.dy = (int)Math.Round((physY - vsY) * 65535.0 / vsH);
            flags |= MOUSEEVENTF_VIRTUALDESK;
        }
        inp.U.mi.dwFlags = flags;

        var arr = new[] { inp };
        if (SendInput(1, arr, Marshal.SizeOf<INPUT>()) == 0)
            Log.Warn($"SendInput failed (err {Marshal.GetLastWin32Error()})");
    }

    // ── Keyboard ──────────────────────────────────────────────────────────────

    /// <summary>Type a string via Unicode key events. \n = Enter, \t = Tab.</summary>
    public static async Task TypeTextAsync(string text)
    {
        foreach (char c in text)
        {
            if (c == '\n') { await PressVkAsync(VK_RETURN); continue; }
            if (c == '\t') { await PressVkAsync(VK_TAB);    continue; }
            SendUnicodeChar(c, up: false);
            await Task.Delay(12);
            SendUnicodeChar(c, up: true);
            await Task.Delay(12);
        }
    }

    /// <summary>Send a key combo like "ctrl+c", "ctrl+shift+t", "alt+f4", "enter".</summary>
    public static async Task SendKeyComboAsync(string combo)
    {
        var parts = combo.ToLowerInvariant().Split('+', StringSplitOptions.RemoveEmptyEntries);
        var modifiers = new List<ushort>();
        ushort mainKey = 0;

        foreach (var part in parts)
        {
            ushort vk = part.Trim() switch
            {
                "ctrl" or "control" => VK_CONTROL,
                "alt"               => VK_MENU,
                "shift"             => VK_SHIFT,
                "win" or "windows"  => VK_LWIN,
                _                   => ResolveKey(part.Trim()),
            };
            if (vk is VK_CONTROL or VK_MENU or VK_SHIFT or VK_LWIN) modifiers.Add(vk);
            else mainKey = vk;
        }

        foreach (var m in modifiers) PressVk(m, up: false);
        await Task.Delay(20);
        if (mainKey != 0) { PressVk(mainKey, false); await Task.Delay(20); PressVk(mainKey, true); }
        await Task.Delay(20);
        modifiers.Reverse();
        foreach (var m in modifiers) PressVk(m, up: true);
        await Task.Delay(30);
    }

    /// <summary>Scroll at physical coordinates. delta = notches (positive = up).</summary>
    public static async Task ScrollAsync(int physX, int physY, int delta)
    {
        await MoveCursorSmoothlyAsync(physX, physY);
        await Task.Delay(30);
        var inp = new INPUT { type = INPUT_MOUSE };
        inp.U.mi.mouseData = (uint)(delta * 120);
        inp.U.mi.dwFlags   = MOUSEEVENTF_WHEEL;
        var arr = new[] { inp };
        if (SendInput(1, arr, Marshal.SizeOf<INPUT>()) == 0)
            Log.Warn($"SendInput scroll failed (err {Marshal.GetLastWin32Error()})");
    }

    // ── Direct input (instant cursor placement + real SendInput) ─────────────
    // Use these after FlyToAsync has already provided visual feedback.
    // Unlike VirtualClickAsync (PostMessage), these work in every app — Chrome,
    // Edge, Electron, UWP, elevated win32, etc.

    public static async Task DirectClickAsync(int x, int y, MouseButton button = MouseButton.Left)
    {
        MoveCursor(x, y);
        await Task.Delay(40);
        Press(button, down: true);
        await Task.Delay(20);
        Press(button, down: false);
    }

    public static async Task DirectDoubleClickAsync(int x, int y)
    {
        MoveCursor(x, y);
        await Task.Delay(40);
        Press(MouseButton.Left, down: true);
        await Task.Delay(20);
        Press(MouseButton.Left, down: false);
        await Task.Delay(60);
        Press(MouseButton.Left, down: true);
        await Task.Delay(20);
        Press(MouseButton.Left, down: false);
    }

    public static async Task DirectScrollAsync(int physX, int physY, int delta)
    {
        MoveCursor(physX, physY);
        await Task.Delay(30);
        var inp = new INPUT { type = INPUT_MOUSE };
        inp.U.mi.mouseData = (uint)(delta * 120);
        inp.U.mi.dwFlags   = MOUSEEVENTF_WHEEL;
        var arr = new[] { inp };
        if (SendInput(1, arr, Marshal.SizeOf<INPUT>()) == 0)
            Log.Warn($"SendInput scroll failed (err {Marshal.GetLastWin32Error()})");
    }

    // ── Virtual input (PostMessage — kept for callers that need no cursor move) ─

    /// <summary>
    /// Click at physical coordinates using PostMessage — the real system cursor
    /// is never moved.  Falls back to <see cref="ClickAsync"/> if no HWND is
    /// found at the target position.
    /// </summary>
    public static async Task VirtualClickAsync(int physX, int physY, MouseButton button = MouseButton.Left)
    {
        var hwnd = WindowFromPoint(new CURSORPOINT { X = physX, Y = physY });
        if (hwnd == IntPtr.Zero)
        {
            await ClickAsync(physX, physY, button);
            return;
        }

        var pt = new CURSORPOINT { X = physX, Y = physY };
        ScreenToClient(hwnd, ref pt);
        IntPtr lParam = MakeLParam(pt.X, pt.Y);

        var (down, up, wParam) = button switch
        {
            MouseButton.Right  => (WM_RBUTTONDOWN, WM_RBUTTONUP,  (IntPtr)MK_RBUTTON),
            MouseButton.Middle => (WM_MBUTTONDOWN, WM_MBUTTONUP,  (IntPtr)MK_MBUTTON),
            _                  => (WM_LBUTTONDOWN, WM_LBUTTONUP,  (IntPtr)MK_LBUTTON),
        };

        PostMessage(hwnd, down, wParam, lParam);
        await Task.Delay(30);
        PostMessage(hwnd, up, IntPtr.Zero, lParam);
    }

    /// <summary>Double-click without moving the real cursor.</summary>
    public static async Task VirtualDoubleClickAsync(int physX, int physY)
    {
        var hwnd = WindowFromPoint(new CURSORPOINT { X = physX, Y = physY });
        if (hwnd == IntPtr.Zero)
        {
            await DoubleClickAsync(physX, physY);
            return;
        }

        var pt = new CURSORPOINT { X = physX, Y = physY };
        ScreenToClient(hwnd, ref pt);
        IntPtr lParam = MakeLParam(pt.X, pt.Y);
        IntPtr wParam = (IntPtr)MK_LBUTTON;

        PostMessage(hwnd, WM_LBUTTONDOWN,   wParam,         lParam);
        await Task.Delay(20);
        PostMessage(hwnd, WM_LBUTTONUP,     IntPtr.Zero,    lParam);
        await Task.Delay(50);
        PostMessage(hwnd, WM_LBUTTONDBLCLK, wParam,         lParam);
        await Task.Delay(20);
        PostMessage(hwnd, WM_LBUTTONUP,     IntPtr.Zero,    lParam);
    }

    /// <summary>Scroll at physical coordinates without moving the real cursor.</summary>
    public static Task VirtualScrollAsync(int physX, int physY, int delta)
    {
        var hwnd = WindowFromPoint(new CURSORPOINT { X = physX, Y = physY });
        if (hwnd == IntPtr.Zero) return ScrollAsync(physX, physY, delta);

        // WM_MOUSEWHEEL lParam carries screen coordinates (not client).
        IntPtr lParam = MakeLParam(physX, physY);
        IntPtr wParam = (IntPtr)((delta * 120) << 16);
        PostMessage(hwnd, WM_MOUSEWHEEL, wParam, lParam);
        return Task.CompletedTask;
    }

    private static IntPtr MakeLParam(int lo, int hi) =>
        (IntPtr)(unchecked((uint)((hi << 16) | (lo & 0xFFFF))));

    private static ushort ResolveKey(string key) => key switch
    {
        "enter" or "return" => VK_RETURN,
        "tab"               => VK_TAB,
        "esc" or "escape"   => VK_ESCAPE,
        "backspace"         => VK_BACK,
        "delete" or "del"   => VK_DELETE,
        "home"              => VK_HOME,
        "end"               => VK_END,
        "pageup" or "pgup"  => VK_PRIOR,
        "pagedown" or "pgdn"=> VK_NEXT,
        "up"                => VK_UP,
        "down"              => VK_DOWN,
        "left"              => VK_LEFT,
        "right"             => VK_RIGHT,
        "space"             => VK_SPACE,
        "f1"  => 0x70, "f2"  => 0x71, "f3"  => 0x72, "f4"  => 0x73,
        "f5"  => 0x74, "f6"  => 0x75, "f7"  => 0x76, "f8"  => 0x77,
        "f9"  => 0x78, "f10" => 0x79, "f11" => 0x7A, "f12" => 0x7B,
        _ when key.Length == 1 => (ushort)char.ToUpperInvariant(key[0]),
        _ => 0,
    };

    private static async Task PressVkAsync(ushort vk)
    {
        PressVk(vk, false); await Task.Delay(20);
        PressVk(vk, true);  await Task.Delay(20);
    }

    private static void PressVk(ushort vk, bool up)
    {
        var inp = new INPUT { type = INPUT_KEYBOARD };
        inp.U.ki.wVk    = vk;
        inp.U.ki.dwFlags = up ? KEYEVENTF_KEYUP : 0u;
        var arr = new[] { inp };
        SendInput(1, arr, Marshal.SizeOf<INPUT>());
    }

    private static void SendUnicodeChar(char c, bool up)
    {
        var inp = new INPUT { type = INPUT_KEYBOARD };
        inp.U.ki.wScan   = (ushort)c;
        inp.U.ki.dwFlags = KEYEVENTF_UNICODE | (up ? KEYEVENTF_KEYUP : 0u);
        var arr = new[] { inp };
        SendInput(1, arr, Marshal.SizeOf<INPUT>());
    }

    // ── Constants ─────────────────────────────────────────────────────────────
    private const int INPUT_MOUSE    = 0;
    private const int INPUT_KEYBOARD = 1;

    private const uint MOUSEEVENTF_MOVE       = 0x0001;
    private const uint MOUSEEVENTF_LEFTDOWN   = 0x0002;
    private const uint MOUSEEVENTF_LEFTUP     = 0x0004;
    private const uint MOUSEEVENTF_RIGHTDOWN  = 0x0008;
    private const uint MOUSEEVENTF_RIGHTUP    = 0x0010;
    private const uint MOUSEEVENTF_MIDDLEDOWN = 0x0020;
    private const uint MOUSEEVENTF_MIDDLEUP   = 0x0040;
    private const uint MOUSEEVENTF_WHEEL      = 0x0800;
    private const uint MOUSEEVENTF_ABSOLUTE   = 0x8000;
    private const uint MOUSEEVENTF_VIRTUALDESK= 0x4000;

    private const uint   KEYEVENTF_KEYUP   = 0x0002;
    private const uint   KEYEVENTF_UNICODE = 0x0004;

    private const ushort VK_BACK    = 0x08;
    private const ushort VK_TAB     = 0x09;
    private const ushort VK_RETURN  = 0x0D;
    private const ushort VK_SHIFT   = 0x10;
    private const ushort VK_CONTROL = 0x11;
    private const ushort VK_MENU    = 0x12; // Alt
    private const ushort VK_ESCAPE  = 0x1B;
    private const ushort VK_SPACE   = 0x20;
    private const ushort VK_PRIOR   = 0x21; // Page Up
    private const ushort VK_NEXT    = 0x22; // Page Down
    private const ushort VK_END     = 0x23;
    private const ushort VK_HOME    = 0x24;
    private const ushort VK_LEFT    = 0x25;
    private const ushort VK_UP      = 0x26;
    private const ushort VK_RIGHT   = 0x27;
    private const ushort VK_DOWN    = 0x28;
    private const ushort VK_DELETE  = 0x2E;
    private const ushort VK_LWIN    = 0x5B;

    private const int SM_XVIRTUALSCREEN = 76;
    private const int SM_YVIRTUALSCREEN = 77;
    private const int SM_CXVIRTUALSCREEN = 78;
    private const int SM_CYVIRTUALSCREEN = 79;

    [StructLayout(LayoutKind.Sequential)]
    private struct MOUSEINPUT { public int dx, dy; public uint mouseData, dwFlags, time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)]
    private struct KEYBDINPUT { public ushort wVk, wScan; public uint dwFlags, time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Explicit)]
    private struct InputUnion
    {
        [FieldOffset(0)] public MOUSEINPUT mi;
        [FieldOffset(0)] public KEYBDINPUT ki;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct INPUT { public int type; public InputUnion U; }

    [DllImport("user32.dll", SetLastError = true)]
    private static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);

    [DllImport("user32.dll")]
    private static extern int GetSystemMetrics(int nIndex);

    [DllImport("user32.dll")]
    private static extern bool GetCursorPos(out CURSORPOINT lpPoint);

    [StructLayout(LayoutKind.Sequential)]
    private struct CURSORPOINT { public int X, Y; }

    // PostMessage-based virtual input
    private const uint WM_LBUTTONDOWN   = 0x0201;
    private const uint WM_LBUTTONUP     = 0x0202;
    private const uint WM_LBUTTONDBLCLK = 0x0203;
    private const uint WM_RBUTTONDOWN   = 0x0204;
    private const uint WM_RBUTTONUP     = 0x0205;
    private const uint WM_MBUTTONDOWN   = 0x0207;
    private const uint WM_MBUTTONUP     = 0x0208;
    private const uint WM_MOUSEWHEEL    = 0x020A;
    private const uint MK_LBUTTON       = 0x0001;
    private const uint MK_RBUTTON       = 0x0002;
    private const uint MK_MBUTTON       = 0x0010;

    [DllImport("user32.dll")]
    private static extern IntPtr WindowFromPoint(CURSORPOINT pt);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool ScreenToClient(IntPtr hWnd, ref CURSORPOINT lpPoint);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
}

public enum MouseButton { Left, Right, Middle }
