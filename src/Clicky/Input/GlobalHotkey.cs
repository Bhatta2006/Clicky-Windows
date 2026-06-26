using System.Runtime.InteropServices;
using System.Windows.Threading;
using Clicky.Core;

namespace Clicky.Input;

/// <summary>
/// Global push-to-talk hotkey using a low-level keyboard hook (WH_KEYBOARD_LL).
/// Mirrors Hey Clicky's modifier-only push-to-talk: the chord is <b>Ctrl + Alt</b>
/// (macOS Control+Option). The hook is listen-only — it never swallows the keys,
/// so other apps still receive Ctrl/Alt normally.
///
///   Press Ctrl AND Alt together  -> <see cref="Pressed"/>  (start recording)
///   Release either of them       -> <see cref="Released"/> (stop + process)
///
/// Hook callbacks arrive on the thread that installed the hook (the UI thread,
/// which pumps messages). Events are raised on that same thread; consumers should
/// keep handlers light and offload heavy work to a Task.
/// </summary>
public sealed class GlobalHotkey : IDisposable
{
    public event Action? Pressed;
    public event Action? Released;

    /// <summary>
    /// Fired once per physical Escape press (auto-repeat is ignored). Clicky uses this as a global
    /// stop/clear button, and counts rapid repeats to quit (Esc ×3).
    /// </summary>
    public event Action? EscapePressed;

    /// <summary>Fired once when the chat chord (Ctrl+Shift+C) is pressed. Toggles the chat box.</summary>
    public event Action? ChatHotkeyPressed;

    /// <summary>Fired once when the activate chord (Ctrl+Shift+S) is pressed. Starts Clicky listening.</summary>
    public event Action? ActivateHotkeyPressed;

    private const int WH_KEYBOARD_LL = 13;
    private const int WM_KEYDOWN = 0x0100;
    private const int WM_KEYUP = 0x0101;
    private const int WM_SYSKEYDOWN = 0x0104;
    private const int WM_SYSKEYUP = 0x0105;

    private const int VK_LCONTROL = 0xA2;
    private const int VK_RCONTROL = 0xA3;
    private const int VK_LMENU = 0xA4;   // left Alt
    private const int VK_RMENU = 0xA5;   // right Alt
    private const int VK_CONTROL = 0x11;
    private const int VK_MENU = 0x12;    // Alt
    private const int VK_LSHIFT = 0xA0;
    private const int VK_RSHIFT = 0xA1;
    private const int VK_SHIFT = 0x10;
    private const int VK_C = 0x43;
    private const int VK_S = 0x53;
    private const int VK_ESCAPE = 0x1B;

    private readonly LowLevelKeyboardProc _proc;  // kept alive to avoid GC of the delegate
    private IntPtr _hookId = IntPtr.Zero;

    private bool _ctrlDown;
    private bool _altDown;
    private bool _shiftDown;
    private bool _chordActive;
    private bool _escDown;       // edge latch — ignore Escape key-repeat
    private bool _chatChordLatch; // edge latch — ignore Space key-repeat while the chord is held
    private bool _activateChordLatch; // edge latch — Ctrl+Shift+S activate chord

    public GlobalHotkey()
    {
        _proc = HookCallback;
    }

    public void Start()
    {
        if (_hookId != IntPtr.Zero) return;
        // A null module handle works for a managed delegate in-process.
        _hookId = SetWindowsHookEx(WH_KEYBOARD_LL, _proc, IntPtr.Zero, 0);
        if (_hookId == IntPtr.Zero)
            Log.Error($"Failed to install keyboard hook (err {Marshal.GetLastWin32Error()})");
        else
            Log.Info("Global hotkey installed: hold Ctrl+Alt to talk.");
    }

    public void Stop()
    {
        if (_hookId == IntPtr.Zero) return;
        UnhookWindowsHookEx(_hookId);
        _hookId = IntPtr.Zero;
        _ctrlDown = _altDown = _shiftDown = _chordActive = false;
        _escDown = _chatChordLatch = _activateChordLatch = false;
        EscapePressed = null;
        ChatHotkeyPressed = null;
        ActivateHotkeyPressed = null;
    }

    private IntPtr HookCallback(int nCode, IntPtr wParam, IntPtr lParam)
    {
        if (nCode >= 0)
        {
            int msg = (int)wParam;
            int vk = Marshal.ReadInt32(lParam); // KBDLLHOOKSTRUCT.vkCode is the first field

            bool isDown = msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN;
            bool isUp = msg == WM_KEYUP || msg == WM_SYSKEYUP;

            if (isDown || isUp)
            {
                if (IsCtrl(vk)) _ctrlDown = isDown;
                else if (IsAlt(vk)) _altDown = isDown;
                else if (IsShift(vk)) _shiftDown = isDown;

                EvaluateChord();

                // Escape: fire once per physical press (ignore auto-repeat key-downs).
                if (vk == VK_ESCAPE)
                {
                    if (isDown && !_escDown) { _escDown = true; EscapePressed?.Invoke(); }
                    else if (isUp) _escDown = false;
                }

                // Chat chord: Ctrl+Shift+C, fired once on the C edge while both modifiers are held.
                if (vk == VK_C)
                {
                    if (isDown && !_chatChordLatch && _ctrlDown && _shiftDown)
                    {
                        _chatChordLatch = true;
                        ChatHotkeyPressed?.Invoke();
                    }
                    else if (isUp) _chatChordLatch = false;
                }

                // Activate chord: Ctrl+Shift+S, fired once on the S edge while both modifiers are held.
                if (vk == VK_S)
                {
                    if (isDown && !_activateChordLatch && _ctrlDown && _shiftDown)
                    {
                        _activateChordLatch = true;
                        ActivateHotkeyPressed?.Invoke();
                    }
                    else if (isUp) _activateChordLatch = false;
                }
            }
        }
        return CallNextHookEx(_hookId, nCode, wParam, lParam);
    }

    private void EvaluateChord()
    {
        bool nowActive = _ctrlDown && _altDown;
        if (nowActive && !_chordActive)
        {
            _chordActive = true;
            Pressed?.Invoke();
        }
        else if (!nowActive && _chordActive)
        {
            _chordActive = false;
            Released?.Invoke();
        }
    }

    private static bool IsCtrl(int vk) => vk == VK_LCONTROL || vk == VK_RCONTROL || vk == VK_CONTROL;
    private static bool IsAlt(int vk) => vk == VK_LMENU || vk == VK_RMENU || vk == VK_MENU;
    private static bool IsShift(int vk) => vk == VK_LSHIFT || vk == VK_RSHIFT || vk == VK_SHIFT;

    public void Dispose() => Stop();

    // ── Win32 ────────────────────────────────────────────────────────────────
    private delegate IntPtr LowLevelKeyboardProc(int nCode, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    private static extern IntPtr SetWindowsHookEx(int idHook, LowLevelKeyboardProc lpfn, IntPtr hMod, uint dwThreadId);

    [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool UnhookWindowsHookEx(IntPtr hhk);

    [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    private static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);
}
