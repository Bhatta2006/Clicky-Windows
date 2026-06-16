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

    public static async Task ClickAsync(int x, int y, MouseButton button = MouseButton.Left)
    {
        MoveCursor(x, y);
        await Task.Delay(60);
        Press(button, down: true);
        await Task.Delay(20);
        Press(button, down: false);
    }

    public static async Task DoubleClickAsync(int x, int y)
    {
        await ClickAsync(x, y);
        await Task.Delay(60);
        Press(MouseButton.Left, true);
        await Task.Delay(20);
        Press(MouseButton.Left, false);
    }

    public static async Task DragAsync(int x1, int y1, int x2, int y2)
    {
        MoveCursor(x1, y1);
        await Task.Delay(80);
        Press(MouseButton.Left, true);
        await Task.Delay(80);

        // Step the move so apps register a real drag.
        const int steps = 24;
        for (int i = 1; i <= steps; i++)
        {
            int ix = x1 + (x2 - x1) * i / steps;
            int iy = y1 + (y2 - y1) * i / steps;
            MoveCursor(ix, iy);
            await Task.Delay(12);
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

    private const int INPUT_MOUSE = 0;
    private const uint MOUSEEVENTF_MOVE = 0x0001;
    private const uint MOUSEEVENTF_LEFTDOWN = 0x0002;
    private const uint MOUSEEVENTF_LEFTUP = 0x0004;
    private const uint MOUSEEVENTF_RIGHTDOWN = 0x0008;
    private const uint MOUSEEVENTF_RIGHTUP = 0x0010;
    private const uint MOUSEEVENTF_MIDDLEDOWN = 0x0020;
    private const uint MOUSEEVENTF_MIDDLEUP = 0x0040;
    private const uint MOUSEEVENTF_ABSOLUTE = 0x8000;
    private const uint MOUSEEVENTF_VIRTUALDESK = 0x4000;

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
}

public enum MouseButton { Left, Right, Middle }
