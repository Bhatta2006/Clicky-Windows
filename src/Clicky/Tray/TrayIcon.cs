using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;
using Clicky.Core;
using Clicky.Startup;

namespace Clicky.Tray;

/// <summary>
/// System-tray presence (WinForms NotifyIcon hosted inside the WPF app).
/// The tray icon is the Clicky triangle; right-click exposes options and a
/// "Start with Windows" toggle. Mirrors the macOS NSStatusItem menu.
/// </summary>
public sealed class TrayIcon : IDisposable
{
    private readonly NotifyIcon _icon;
    private readonly CompanionManager _companion;
    private readonly Action _onQuit;
    private readonly ToolStripMenuItem _autoStartItem;
    private readonly ToolStripMenuItem _statusItem;
    private Icon? _generatedIcon;

    public TrayIcon(CompanionManager companion, Action onQuit)
    {
        _companion = companion;
        _onQuit = onQuit;

        _generatedIcon = BuildTriangleIcon();

        var menu = new ContextMenuStrip();

        _statusItem = new ToolStripMenuItem("Clicky — Ready") { Enabled = false };
        menu.Items.Add(_statusItem);
        menu.Items.Add(new ToolStripSeparator());

        var openPanel = new ToolStripMenuItem("Open Panel", null, (_, _) => _companion.ShowPanel());
        menu.Items.Add(openPanel);

        var openLogs = new ToolStripMenuItem("Open Logs", null, (_, _) => Log.Open());
        menu.Items.Add(openLogs);

        _autoStartItem = new ToolStripMenuItem("Start with Windows", null, OnToggleAutoStart)
        {
            Checked = AutoStart.IsEnabled(),
            CheckOnClick = true,
        };
        menu.Items.Add(_autoStartItem);

        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add(new ToolStripMenuItem("Quit Clicky", null, (_, _) => _onQuit()));

        _icon = new NotifyIcon
        {
            Icon = _generatedIcon,
            Text = "Clicky — hold Ctrl+Alt to talk",
            Visible = true,
            ContextMenuStrip = menu,
        };

        // Left-click opens the panel, matching the Mac menu-bar behavior.
        _icon.MouseClick += (_, e) =>
        {
            if (e.Button == MouseButtons.Left) _companion.ShowPanel();
        };

        // Reflect companion status text in the menu header + tooltip.
        _companion.StatusChanged += OnStatusChanged;
        // Surface pipeline errors as a balloon so they're visible without the log.
        _companion.ErrorOccurred += OnError;
    }

    private void OnError(string message)
    {
        try
        {
            var text = message.Length > 220 ? message[..220] + "…" : message;
            _icon.ShowBalloonTip(6000, "Clicky — something went wrong", text, ToolTipIcon.Error);
        }
        catch (Exception ex) { Log.Error("Tray balloon failed", ex); }
    }

    private void OnStatusChanged(string status)
    {
        try
        {
            _statusItem.Text = $"Clicky — {status}";
            // NotifyIcon tooltip is capped at 63 chars.
            var tip = $"Clicky — {status}";
            _icon.Text = tip.Length > 63 ? tip[..63] : tip;
        }
        catch (Exception ex) { Log.Error("Tray status update failed", ex); }
    }

    private void OnToggleAutoStart(object? sender, EventArgs e)
    {
        if (_autoStartItem.Checked) AutoStart.Enable();
        else AutoStart.Disable();
    }

    /// <summary>Draws the #3380FF tutor triangle into a 32x32 tray icon.</summary>
    private static Icon BuildTriangleIcon()
    {
        const int size = 32;
        using var bmp = new Bitmap(size, size);
        using (var g = Graphics.FromImage(bmp))
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.Clear(Color.Transparent);

            var blue = Color.FromArgb(0x33, 0x80, 0xFF);
            using var brush = new SolidBrush(blue);

            // Equilateral triangle, rotated ~35deg to match the cursor look.
            var center = new PointF(size / 2f, size / 2f);
            float r = 11f;
            var pts = new PointF[3];
            double rot = -35 * Math.PI / 180.0;
            for (int i = 0; i < 3; i++)
            {
                double a = rot + i * (2 * Math.PI / 3) - Math.PI / 2;
                pts[i] = new PointF(
                    center.X + r * (float)Math.Cos(a),
                    center.Y + r * (float)Math.Sin(a));
            }
            g.FillPolygon(brush, pts);
        }

        var hicon = bmp.GetHicon();
        // Clone to a managed Icon so we can destroy the GDI handle safely.
        using var tmp = Icon.FromHandle(hicon);
        var managed = (Icon)tmp.Clone();
        NativeMethods.DestroyIcon(hicon);
        return managed;
    }

    public void Dispose()
    {
        try
        {
            _companion.StatusChanged -= OnStatusChanged;
            _companion.ErrorOccurred -= OnError;
            _icon.Visible = false;
            _icon.Dispose();
            _generatedIcon?.Dispose();
        }
        catch (Exception ex) { Log.Error("Tray dispose failed", ex); }
    }

    private static class NativeMethods
    {
        [System.Runtime.InteropServices.DllImport("user32.dll")]
        public static extern bool DestroyIcon(IntPtr handle);
    }
}
