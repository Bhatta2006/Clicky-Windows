using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Effects;
using Clicky.Core;
using Brushes = System.Windows.Media.Brushes;
using Color = System.Windows.Media.Color;
using FontFamily = System.Windows.Media.FontFamily;
using KeyEventArgs = System.Windows.Input.KeyEventArgs;
using TextBox = System.Windows.Controls.TextBox;

namespace Clicky.Overlay;

/// <summary>
/// A small focusable text box, styled like Clicky's blue "step 1 / step 2" speech
/// bubble, that pops up next to the virtual cursor when the user presses Ctrl+Shift+C.
/// The user types a request and presses Enter; the text is handed to the pipeline so
/// Clicky runs its full agent loop (capture → act → speak) exactly as if spoken.
///
/// Unlike <see cref="OverlayWindow"/> this window is NOT click-through — it activates
/// and takes keyboard focus so the user can type into it.
/// </summary>
public sealed class ChatInputWindow : Window
{
    private static readonly Color CursorBlue = Color.FromRgb(0x33, 0x80, 0xFF);

    private readonly TextBox _input;
    private IntPtr _hwnd;
    private Action<string>? _onSubmit;

    public ChatInputWindow()
    {
        WindowStyle = WindowStyle.None;
        AllowsTransparency = true;
        Background = Brushes.Transparent;
        ShowInTaskbar = false;
        Topmost = true;
        ResizeMode = ResizeMode.NoResize;
        SizeToContent = SizeToContent.WidthAndHeight;
        WindowStartupLocation = WindowStartupLocation.Manual;

        _input = new TextBox
        {
            Width = 280,
            MinHeight = 22,
            Background = Brushes.Transparent,
            BorderThickness = new Thickness(0),
            Foreground = Brushes.White,
            CaretBrush = Brushes.White,
            FontSize = 13,
            FontFamily = new FontFamily("Segoe UI"),
            FontWeight = FontWeights.Medium,
            VerticalContentAlignment = VerticalAlignment.Center,
        };
        _input.PreviewKeyDown += OnInputKeyDown;

        Content = new Border
        {
            Background = new SolidColorBrush(CursorBlue),
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(12, 8, 12, 8),
            Child = _input,
            Effect = new DropShadowEffect { Color = CursorBlue, BlurRadius = 16, ShadowDepth = 0, Opacity = 0.6 },
        };

        Deactivated += (_, _) => Hide();   // click-outside dismiss
        SourceInitialized += OnSourceInitialized;
    }

    private void OnSourceInitialized(object? sender, EventArgs e)
    {
        _hwnd = NativeOverlay.GetHwnd(this);
        NativeOverlay.MakeCaptureExcludedPopup(_hwnd);
    }

    /// <summary>True while the chat box is on screen.</summary>
    public bool IsOpen => IsVisible;

    /// <summary>
    /// Show the box anchored near (<paramref name="physX"/>, <paramref name="physY"/>) — the virtual
    /// cursor's physical-pixel position — and focus the input. <paramref name="onSubmit"/> is invoked
    /// with the typed text when the user presses Enter.
    /// </summary>
    public void ShowNear(double physX, double physY, Action<string> onSubmit)
    {
        _onSubmit = onSubmit;
        _input.Clear();

        Show();   // realizes the HWND so DPI + size are available

        if (_hwnd == IntPtr.Zero) _hwnd = NativeOverlay.GetHwnd(this);
        NativeOverlay.MakeCaptureExcludedPopup(_hwnd);
        NativeOverlay.BringToTop(_hwnd);

        double dpi = NativeOverlay.DpiScaleFor(_hwnd);
        if (dpi <= 0) dpi = 1.0;

        // Anchor just below-right of the cursor, like the speech bubble.
        Left = physX / dpi + 24;
        Top  = physY / dpi + 12;

        Activate();
        _input.Focus();
        Keyboard.Focus(_input);
    }

    private void OnInputKeyDown(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Enter)
        {
            e.Handled = true;
            string text = _input.Text.Trim();
            Hide();
            if (!string.IsNullOrEmpty(text)) _onSubmit?.Invoke(text);
        }
        else if (e.Key == Key.Escape)
        {
            e.Handled = true;
            Hide();
        }
    }
}
