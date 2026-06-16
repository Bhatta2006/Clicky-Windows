using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Shapes;
using Clicky.Core;
using Clicky.Startup;
using Brushes = System.Windows.Media.Brushes;
using Color = System.Windows.Media.Color;
using HorizontalAlignment = System.Windows.HorizontalAlignment;
using VerticalAlignment = System.Windows.VerticalAlignment;
using Orientation = System.Windows.Controls.Orientation;
using Button = System.Windows.Controls.Button;
using CheckBox = System.Windows.Controls.CheckBox;

namespace Clicky.Tray;

/// <summary>
/// The Hey-Clicky-style control panel: a small dark popup near the tray showing
/// status, the talk hint, a model picker, the start-with-Windows toggle, and Quit.
/// Code-only WPF (no XAML) using the Hey Clicky design tokens.
/// </summary>
public sealed class PanelWindow : Window
{
    // Design tokens (from Hey Clicky DesignSystem).
    private static readonly Color PanelBg = Rgb(0x10, 0x12, 0x11);
    private static readonly Color BorderSubtle = Rgb(0x37, 0x3B, 0x39);
    private static readonly Color TextPrimary = Rgb(0xEC, 0xEE, 0xED);
    private static readonly Color TextSecondary = Rgb(0xAD, 0xB5, 0xB2);
    private static readonly Color Accent = Rgb(0x25, 0x63, 0xEB);
    private static readonly Color CursorBlue = Rgb(0x33, 0x80, 0xFF);
    private static readonly Color Success = Rgb(0x34, 0xD3, 0x99);

    private readonly CompanionManager _manager;
    private TextBlock _statusText = null!;
    private Ellipse _statusDot = null!;
    private readonly List<Button> _brainButtons = new();

    private static (string Label, string Brain)[] Brains() =>
        AppConfig.AvailableBrains().Select(b => (Friendly(b), b)).ToArray();

    private static string Friendly(string b) => b switch
    {
        "openrouter" => "OpenRouter",
        "gemini" => "Gemini",
        "custom" => "Custom",
        _ => b,
    };

    public PanelWindow(CompanionManager manager)
    {
        _manager = manager;

        WindowStyle = WindowStyle.None;
        AllowsTransparency = true;
        Background = Brushes.Transparent;
        ShowInTaskbar = false;
        Topmost = true;
        ResizeMode = ResizeMode.NoResize;
        SizeToContent = SizeToContent.WidthAndHeight;
        WindowStartupLocation = WindowStartupLocation.Manual;

        Content = BuildContent();

        _manager.StatusChanged += OnStatusChanged;
        Deactivated += (_, _) => Hide();           // click-outside dismiss
        Closed += (_, _) => _manager.StatusChanged -= OnStatusChanged;
    }

    private UIElement BuildContent()
    {
        var stack = new StackPanel { Width = 300 };

        // Header: dot + "Clicky" + close.
        var header = new Grid();
        header.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        header.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        _statusDot = new Ellipse
        {
            Width = 9, Height = 9, Fill = new SolidColorBrush(Success),
            VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 0),
            Effect = new DropShadowEffect { Color = Success, BlurRadius = 8, ShadowDepth = 0, Opacity = 0.8 },
        };
        var title = new TextBlock
        {
            Text = "Clicky", FontSize = 14, FontWeight = FontWeights.SemiBold,
            Foreground = new SolidColorBrush(TextPrimary), VerticalAlignment = VerticalAlignment.Center,
        };
        var left = new StackPanel { Orientation = Orientation.Horizontal };
        left.Children.Add(_statusDot);
        left.Children.Add(title);
        Grid.SetColumn(left, 0);
        header.Children.Add(left);

        var close = TextButton("✕", () => Hide());
        close.HorizontalAlignment = HorizontalAlignment.Right;
        Grid.SetColumn(close, 2);
        header.Children.Add(close);
        stack.Children.Add(header);

        _statusText = new TextBlock
        {
            Text = "Ready", FontSize = 12, Foreground = new SolidColorBrush(TextSecondary),
            Margin = new Thickness(0, 6, 0, 0),
        };
        stack.Children.Add(_statusText);

        stack.Children.Add(Separator());

        stack.Children.Add(new TextBlock
        {
            Text = "Hold  Ctrl + Alt  to talk.",
            FontSize = 13, Foreground = new SolidColorBrush(TextPrimary),
            Margin = new Thickness(0, 0, 0, 10),
        });

        // Brain (LLM provider) picker — lists providers that have an API key.
        stack.Children.Add(new TextBlock
        {
            Text = "BRAIN", FontSize = 10, FontWeight = FontWeights.SemiBold,
            Foreground = new SolidColorBrush(TextSecondary), Margin = new Thickness(0, 0, 0, 6),
        });
        var brainRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 10) };
        foreach (var (label, brain) in Brains())
        {
            var btn = PillButton(label, brain == Settings.SelectedBrain);
            btn.Click += (_, _) => SelectBrain(brain);
            btn.Tag = brain;
            _brainButtons.Add(btn);
            brainRow.Children.Add(btn);
        }
        stack.Children.Add(brainRow);

        // Start with Windows.
        var autoStart = new CheckBox
        {
            Content = "Start with Windows",
            Foreground = new SolidColorBrush(TextPrimary),
            IsChecked = AutoStart.IsEnabled(),
            Margin = new Thickness(0, 0, 0, 12),
        };
        autoStart.Checked += (_, _) => AutoStart.Enable();
        autoStart.Unchecked += (_, _) => AutoStart.Disable();
        stack.Children.Add(autoStart);

        stack.Children.Add(Separator());

        var quit = TextButton("Quit Clicky", () => _manager.RequestQuit());
        quit.HorizontalAlignment = HorizontalAlignment.Left;
        ((TextBlock)quit.Content).Foreground = new SolidColorBrush(TextSecondary);
        stack.Children.Add(quit);

        var root = new Border
        {
            Background = new SolidColorBrush(PanelBg),
            BorderBrush = new SolidColorBrush(BorderSubtle),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(12),
            Padding = new Thickness(16),
            Child = stack,
            Effect = new DropShadowEffect { Color = Colors.Black, BlurRadius = 24, ShadowDepth = 4, Opacity = 0.5 },
            Margin = new Thickness(12),
        };
        return root;
    }

    public void ShowNearTray()
    {
        Show();
        Activate();
        // Bottom-right of the primary work area (where the tray lives).
        var wa = SystemParameters.WorkArea;
        Left = wa.Right - ActualWidth;
        Top = wa.Bottom - ActualHeight;
        SyncBrainButtons();
    }

    private void SelectBrain(string brain)
    {
        _manager.SetBrain(brain);
        SyncBrainButtons();
    }

    private void SyncBrainButtons()
    {
        foreach (var b in _brainButtons)
        {
            bool sel = (string)b.Tag == Settings.SelectedBrain;
            b.Background = new SolidColorBrush(sel ? Accent : Rgb(0x17, 0x19, 0x18));
            b.Foreground = new SolidColorBrush(sel ? Colors.White : TextSecondary);
        }
    }

    private void OnStatusChanged(string status)
    {
        if (!Dispatcher.CheckAccess()) { Dispatcher.InvokeAsync(() => OnStatusChanged(status)); return; }
        _statusText.Text = status;
        var color = status switch
        {
            "Listening…" => CursorBlue,
            "Thinking…" or "Speaking…" => Rgb(0x60, 0xa5, 0xfa),
            _ => Success,
        };
        _statusDot.Fill = new SolidColorBrush(color);
        if (_statusDot.Effect is DropShadowEffect ds) ds.Color = color;
    }

    // ── small UI builders ───────────────────────────────────────────────────────
    private Border Separator() => new()
    {
        Height = 1, Background = new SolidColorBrush(BorderSubtle),
        Margin = new Thickness(0, 10, 0, 10),
    };

    private Button TextButton(string text, Action onClick)
    {
        var b = new Button
        {
            Content = new TextBlock { Text = text, Foreground = new SolidColorBrush(TextPrimary), FontSize = 13 },
            Background = Brushes.Transparent, BorderThickness = new Thickness(0),
            Cursor = System.Windows.Input.Cursors.Hand, Padding = new Thickness(2),
        };
        b.Click += (_, _) => onClick();
        return b;
    }

    private Button PillButton(string text, bool selected)
    {
        return new Button
        {
            Content = text,
            Foreground = new SolidColorBrush(selected ? Colors.White : TextSecondary),
            Background = new SolidColorBrush(selected ? Accent : Rgb(0x17, 0x19, 0x18)),
            BorderThickness = new Thickness(0),
            Padding = new Thickness(12, 5, 12, 5),
            Margin = new Thickness(0, 0, 6, 0),
            Cursor = System.Windows.Input.Cursors.Hand,
            FontSize = 12,
        };
    }

    private static Color Rgb(byte r, byte g, byte b) => Color.FromRgb(r, g, b);
}
