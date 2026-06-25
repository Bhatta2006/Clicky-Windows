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
using ComboBox = System.Windows.Controls.ComboBox;
using ComboBoxItem = System.Windows.Controls.ComboBoxItem;
using TextBox = System.Windows.Controls.TextBox;
using FontFamily = System.Windows.Media.FontFamily;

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
    private ComboBox _modelCombo = null!;
    private readonly List<Button> _eyesButtons = new();
    private ComboBox _eyesModelCombo = null!;
    private bool _suppressModelEvent;
    private Button _logToggle = null!;
    private Border _logSection = null!;
    private TextBox _logBox = null!;
    private bool _logVisible;

    // Custom provider config section (visible only when "Custom" brain is selected).
    private Border _customSection = null!;
    private TextBox _customUrlBox = null!;
    private TextBox _customModelBox = null!;
    private TextBox _customKeyBox = null!;

    // The brain pill the user has selected in the panel. Usually mirrors
    // Settings.SelectedBrain, but lets the user click "Custom" to reveal its config
    // section BEFORE it has a key/url — otherwise the active brain never becomes custom
    // (ResolveBrain bounces away from an unconfigured brain) and the section can't show.
    private string _panelBrain = Settings.SelectedBrain;

    // Always offer Custom so it can be configured from the panel, even when no key is
    // set yet. Other brains are listed only when they have an API key.
    private static (string Label, string Brain)[] Brains()
    {
        var brains = AppConfig.AvailableBrains().ToList();
        if (!brains.Contains("custom")) brains.Add("custom");
        return brains.Select(b => (Friendly(b), b)).ToArray();
    }

    private static bool CustomConfigured =>
        !string.IsNullOrEmpty(AppConfig.CustomApiKey) && !string.IsNullOrEmpty(AppConfig.CustomBaseUrl);

    private static string Friendly(string b) => b switch
    {
        "openrouter" => "OpenRouter",
        "gemini" => "Gemini",
        "nvidia" => "Nvidia",
        "nebius" => "Nebius",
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
        Log.LineAppended += OnLogLine;
        Deactivated += (_, _) => Hide();           // click-outside dismiss
        Closed += (_, _) =>
        {
            _manager.StatusChanged -= OnStatusChanged;
            Log.LineAppended -= OnLogLine;
        };
        // Keep panel pinned to bottom-right when the log section expands/collapses.
        SizeChanged += (_, _) =>
        {
            var wa = SystemParameters.WorkArea;
            Left = wa.Right - ActualWidth;
            Top = wa.Bottom - ActualHeight;
        };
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

        // EYES (Visual Grounding) picker
        stack.Children.Add(new TextBlock
        {
            Text = "EYES (Visual Grounding)", FontSize = 10, FontWeight = FontWeights.SemiBold,
            Foreground = new SolidColorBrush(TextSecondary), Margin = new Thickness(0, 0, 0, 6),
        });
        var eyesRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 10) };
        foreach (var (label, eyes) in Brains())
        {
            var btn = PillButton(label, eyes == Settings.SelectedEyes);
            btn.Click += (_, _) => SelectEyes(eyes);
            btn.Tag = eyes;
            _eyesButtons.Add(btn);
            eyesRow.Children.Add(btn);
        }
        stack.Children.Add(eyesRow);

        _eyesModelCombo = BuildEyesModelCombo();
        stack.Children.Add(_eyesModelCombo);
        
        stack.Children.Add(Separator());

        // BRAIN (Reasoning) picker
        stack.Children.Add(new TextBlock
        {
            Text = "BRAIN (Reasoning)", FontSize = 10, FontWeight = FontWeights.SemiBold,
            Foreground = new SolidColorBrush(TextSecondary), Margin = new Thickness(0, 0, 0, 6),
        });
        var brainRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 10) };
        foreach (var (label, brain) in Brains())
        {
            var btn = PillButton(label, brain == _panelBrain);
            btn.Click += (_, _) => SelectBrain(brain);
            btn.Tag = brain;
            _brainButtons.Add(btn);
            brainRow.Children.Add(btn);
        }
        stack.Children.Add(brainRow);

        _modelCombo = BuildModelCombo();
        stack.Children.Add(_modelCombo);
        
        PopulateModels();

        // Custom provider config (visible only when "Custom" brain is active).
        _customSection = BuildCustomSection();
        stack.Children.Add(_customSection);
        SyncCustomSection();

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

        stack.Children.Add(Separator());

        // Debug log section — collapsible console-style panel.
        var logHeaderGrid = new Grid { Margin = new Thickness(0, 0, 0, 4) };
        logHeaderGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        logHeaderGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        var logLabel = new TextBlock
        {
            Text = "DEBUG LOGS", FontSize = 10, FontWeight = FontWeights.SemiBold,
            Foreground = new SolidColorBrush(TextSecondary), VerticalAlignment = VerticalAlignment.Center,
        };
        Grid.SetColumn(logLabel, 0);
        logHeaderGrid.Children.Add(logLabel);

        _logToggle = TextButton("▶ Show", ToggleLog);
        _logToggle.HorizontalAlignment = HorizontalAlignment.Right;
        ((TextBlock)_logToggle.Content).FontSize = 11;
        ((TextBlock)_logToggle.Content).Foreground = new SolidColorBrush(TextSecondary);
        Grid.SetColumn(_logToggle, 1);
        logHeaderGrid.Children.Add(_logToggle);
        stack.Children.Add(logHeaderGrid);

        _logBox = new TextBox
        {
            IsReadOnly = true,
            FontFamily = new FontFamily("Consolas"),
            FontSize = 10,
            Foreground = new SolidColorBrush(Rgb(0x7E, 0xC8, 0xC0)),
            Background = new SolidColorBrush(Rgb(0x08, 0x0A, 0x09)),
            BorderThickness = new Thickness(0),
            Padding = new Thickness(6),
            HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            TextWrapping = TextWrapping.NoWrap,
            Height = 200,
            AcceptsReturn = true,
        };
        _logSection = new Border
        {
            Child = _logBox,
            Visibility = Visibility.Collapsed,
            BorderBrush = new SolidColorBrush(BorderSubtle),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(4),
        };
        stack.Children.Add(_logSection);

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
        _panelBrain = Settings.SelectedBrain;
        SyncBrainButtons();
        PopulateModels();
        SyncCustomSection();
    }

    private void SelectBrain(string brain)
    {
        _panelBrain = brain;
        // Selecting Custom before it's configured just reveals its config section — don't
        // switch the active brain yet (it would bounce back via ResolveBrain). Saving the
        // custom config (ApplyCustomProvider) is what actually activates it.
        if (brain != "custom" || CustomConfigured)
            _manager.SetBrain(brain);
        SyncBrainButtons();
        PopulateModels();
        SyncCustomSection();
    }

    private void SelectEyes(string eyes)
    {
        _manager.SetEyes(eyes);
        SyncBrainButtons();
        PopulateModels();
    }

    private ComboBox BuildModelCombo()
    {
        var cb = new ComboBox
        {
            Margin = new Thickness(0, 0, 0, 12),
            Foreground = new SolidColorBrush(TextPrimary),
            Background = new SolidColorBrush(Rgb(0x17, 0x19, 0x18)),
            BorderBrush = new SolidColorBrush(BorderSubtle),
            FontSize = 12,
            Padding = new Thickness(8, 4, 8, 4),
        };

        var itemStyle = new Style(typeof(ComboBoxItem));
        itemStyle.Setters.Add(new Setter(ComboBoxItem.BackgroundProperty, new SolidColorBrush(PanelBg)));
        itemStyle.Setters.Add(new Setter(ComboBoxItem.ForegroundProperty, new SolidColorBrush(TextPrimary)));
        itemStyle.Setters.Add(new Setter(ComboBoxItem.PaddingProperty, new Thickness(8, 5, 8, 5)));
        cb.ItemContainerStyle = itemStyle;

        cb.SelectionChanged += (_, _) =>
        {
            if (_suppressModelEvent) return;
            if (cb.SelectedItem is string m) _manager.SetModel(m);
        };
        return cb;
    }

    private ComboBox BuildEyesModelCombo()
    {
        var cb = new ComboBox
        {
            Margin = new Thickness(0, 0, 0, 12),
            Foreground = new SolidColorBrush(TextPrimary),
            Background = new SolidColorBrush(Rgb(0x17, 0x19, 0x18)),
            BorderBrush = new SolidColorBrush(BorderSubtle),
            FontSize = 12,
            Padding = new Thickness(8, 4, 8, 4),
        };

        var itemStyle = new Style(typeof(ComboBoxItem));
        itemStyle.Setters.Add(new Setter(ComboBoxItem.BackgroundProperty, new SolidColorBrush(PanelBg)));
        itemStyle.Setters.Add(new Setter(ComboBoxItem.ForegroundProperty, new SolidColorBrush(TextPrimary)));
        itemStyle.Setters.Add(new Setter(ComboBoxItem.PaddingProperty, new Thickness(8, 5, 8, 5)));
        cb.ItemContainerStyle = itemStyle;

        cb.SelectionChanged += (_, _) =>
        {
            if (_suppressModelEvent) return;
            if (cb.SelectedItem is string m) _manager.SetEyesModel(m);
        };
        return cb;
    }

    // Fill the model picker with the current brain's models and select the active one.
    private void PopulateModels()
    {
        _suppressModelEvent = true;

        // Brain
        var brainModels = AppConfig.ModelsFor(_manager.CurrentBrain).ToList();
        var currentBrain = _manager.CurrentModel;
        if (!string.IsNullOrEmpty(currentBrain) && !brainModels.Contains(currentBrain))
            brainModels.Insert(0, currentBrain);

        _modelCombo.Items.Clear();
        foreach (var m in brainModels) _modelCombo.Items.Add(m);
        _modelCombo.SelectedItem = currentBrain;
        if (_modelCombo.SelectedIndex < 0 && _modelCombo.Items.Count > 0)
            _modelCombo.SelectedIndex = 0;
        _modelCombo.IsEnabled = _modelCombo.Items.Count > 0;

        // Eyes
        var eyesModels = AppConfig.ModelsFor(_manager.CurrentEyes).ToList();
        var currentEyes = _manager.CurrentEyesModel;
        if (!string.IsNullOrEmpty(currentEyes) && !eyesModels.Contains(currentEyes))
            eyesModels.Insert(0, currentEyes);

        _eyesModelCombo.Items.Clear();
        foreach (var m in eyesModels) _eyesModelCombo.Items.Add(m);
        _eyesModelCombo.SelectedItem = currentEyes;
        if (_eyesModelCombo.SelectedIndex < 0 && _eyesModelCombo.Items.Count > 0)
            _eyesModelCombo.SelectedIndex = 0;
        _eyesModelCombo.IsEnabled = _eyesModelCombo.Items.Count > 0;

        _suppressModelEvent = false;
    }

    private void SyncBrainButtons()
    {
        foreach (var b in _brainButtons)
        {
            bool sel = (string)b.Tag == _panelBrain;
            b.Background = new SolidColorBrush(sel ? Accent : Rgb(0x17, 0x19, 0x18));
            b.Foreground = new SolidColorBrush(sel ? Colors.White : TextSecondary);
        }

        foreach (var b in _eyesButtons)
        {
            bool sel = (string)b.Tag == Settings.SelectedEyes;
            b.Background = new SolidColorBrush(sel ? Accent : Rgb(0x17, 0x19, 0x18));
            b.Foreground = new SolidColorBrush(sel ? Colors.White : TextSecondary);
        }
    }

    // ── Custom provider section ──────────────────────────────────────────────

    private Border BuildCustomSection()
    {
        var stack = new StackPanel { Margin = new Thickness(0, 0, 0, 6) };

        stack.Children.Add(new TextBlock
        {
            Text = "CUSTOM PROVIDER", FontSize = 10, FontWeight = FontWeights.SemiBold,
            Foreground = new SolidColorBrush(TextSecondary), Margin = new Thickness(0, 0, 0, 6),
        });

        // Base URL
        stack.Children.Add(ConfigLabel("Base URL"));
        _customUrlBox = ConfigTextBox(AppConfig.CustomBaseUrl);
        stack.Children.Add(_customUrlBox);

        // Model
        stack.Children.Add(ConfigLabel("Model"));
        _customModelBox = ConfigTextBox(AppConfig.CustomModel);
        stack.Children.Add(_customModelBox);

        // API Key (masked)
        stack.Children.Add(ConfigLabel("API Key"));
        _customKeyBox = ConfigTextBox(MaskKey(AppConfig.CustomApiKey));
        _customKeyBox.GotFocus += (_, _) =>
        {
            // Unmask on focus so the user can edit.
            if (_customKeyBox.Text == MaskKey(AppConfig.CustomApiKey))
                _customKeyBox.Text = AppConfig.CustomApiKey;
            _customKeyBox.SelectAll();
        };
        _customKeyBox.LostFocus += (_, _) =>
        {
            // Re-mask if unchanged or blank.
            var raw = _customKeyBox.Text.Trim();
            if (string.IsNullOrEmpty(raw))
                _customKeyBox.Text = MaskKey(AppConfig.CustomApiKey);
            else if (raw != AppConfig.CustomApiKey)
                _customKeyBox.Text = MaskKey(raw);
            else
                _customKeyBox.Text = MaskKey(raw);
        };
        stack.Children.Add(_customKeyBox);

        // Apply button
        var apply = new Button
        {
            Content = "Apply",
            Foreground = new SolidColorBrush(Colors.White),
            Background = new SolidColorBrush(Accent),
            BorderThickness = new Thickness(0),
            Padding = new Thickness(14, 5, 14, 5),
            Margin = new Thickness(0, 8, 0, 0),
            Cursor = System.Windows.Input.Cursors.Hand,
            FontSize = 12,
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        apply.Click += (_, _) => ApplyCustomProvider();
        stack.Children.Add(apply);

        return new Border
        {
            Child = stack,
            Visibility = Visibility.Collapsed,
            Background = new SolidColorBrush(Rgb(0x14, 0x16, 0x15)),
            BorderBrush = new SolidColorBrush(BorderSubtle),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(6),
            Padding = new Thickness(10),
            Margin = new Thickness(0, 0, 0, 10),
        };
    }

    private void SyncCustomSection()
    {
        bool isCustom = _panelBrain == "custom";
        _customSection.Visibility = isCustom ? Visibility.Visible : Visibility.Collapsed;
        if (isCustom)
        {
            _customUrlBox.Text = AppConfig.CustomBaseUrl;
            _customModelBox.Text = AppConfig.CustomModel;
            _customKeyBox.Text = MaskKey(AppConfig.CustomApiKey);
        }
    }

    private void ApplyCustomProvider()
    {
        var url = _customUrlBox.Text.Trim();
        var model = _customModelBox.Text.Trim();
        // Only update the key if the user actually changed it (not masked).
        var keyText = _customKeyBox.Text.Trim();
        if (!string.IsNullOrEmpty(keyText) && !keyText.Contains('•'))
            AppConfig.Set("API_KEY_FROM_CUSTOM_PROVIDER", keyText);

        if (!string.IsNullOrEmpty(url)) AppConfig.Set("CUSTOM_PROVIDER_BASE_URL", url);
        if (!string.IsNullOrEmpty(model)) AppConfig.Set("CUSTOM_PROVIDER_MODEL", model);

        // Recreate the LLM client with the updated config.
        _panelBrain = "custom";
        _manager.SetBrain("custom");
        SyncBrainButtons();
        PopulateModels();
        SyncCustomSection();
    }

    private static TextBlock ConfigLabel(string text) => new()
    {
        Text = text, FontSize = 11,
        Foreground = new SolidColorBrush(TextSecondary),
        Margin = new Thickness(0, 4, 0, 3),
    };

    private static TextBox ConfigTextBox(string initialValue) => new()
    {
        Text = initialValue,
        FontSize = 12,
        FontFamily = new FontFamily("Consolas"),
        Foreground = new SolidColorBrush(TextPrimary),
        Background = new SolidColorBrush(Rgb(0x0C, 0x0E, 0x0D)),
        BorderBrush = new SolidColorBrush(BorderSubtle),
        BorderThickness = new Thickness(1),
        Padding = new Thickness(6, 4, 6, 4),
        Margin = new Thickness(0, 0, 0, 2),
    };

    private static string MaskKey(string key)
    {
        if (string.IsNullOrEmpty(key)) return "";
        if (key.Length <= 8) return new string('•', key.Length);
        return key[..4] + new string('•', Math.Min(key.Length - 8, 20)) + key[^4..];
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

    private void ToggleLog()
    {
        _logVisible = !_logVisible;
        _logSection.Visibility = _logVisible ? Visibility.Visible : Visibility.Collapsed;
        ((TextBlock)_logToggle.Content).Text = _logVisible ? "▼ Hide" : "▶ Show";
        if (_logVisible && _logBox.Text.Length == 0)
            _logBox.Text = string.Join("\n", Log.RecentLines) + "\n";
        if (_logVisible)
            Dispatcher.InvokeAsync(ScrollLogToEnd, System.Windows.Threading.DispatcherPriority.Loaded);
    }

    private void OnLogLine(string line)
    {
        Dispatcher.InvokeAsync(() =>
        {
            if (!_logVisible) return;
            _logBox.AppendText(line + "\n");
            // Trim if content exceeds ~50 KB to prevent unbounded growth.
            if (_logBox.Text.Length > 51200)
            {
                var text = _logBox.Text;
                var cut = text.IndexOf('\n', 25600);
                if (cut >= 0) _logBox.Text = text[(cut + 1)..];
            }
            ScrollLogToEnd();
        }, System.Windows.Threading.DispatcherPriority.Background);
    }

    private void ScrollLogToEnd()
    {
        _logBox.CaretIndex = _logBox.Text.Length;
        _logBox.ScrollToEnd();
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
