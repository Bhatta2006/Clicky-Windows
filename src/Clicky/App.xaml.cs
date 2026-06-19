using System.Threading;
using System.Windows;
using Clicky.Core;
using Clicky.Tray;

namespace Clicky;

/// <summary>
/// Application entry point. Tray-only: no main window is ever shown.
/// The process stays alive via ShutdownMode=OnExplicitShutdown until the
/// user quits from the tray. A named mutex enforces a single instance.
/// </summary>
public partial class App
{
    private const string SingleInstanceMutexName = "Clicky.Windows.SingleInstance.v1";

    private Mutex? _singleInstanceMutex;
    private TrayIcon? _tray;
    private CompanionManager? _companion;

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);

        // ── Crash logging ──────────────────────────────────────────────────
        // Catch anything that escapes so it lands in the log file instead of
        // silently killing the tray app.
        InstallGlobalExceptionHandlers();
        Log.Info($"=== Clicky starting === log: {Log.FilePath}");

        // ── Single instance ───────────────────────────────────────────────
        _singleInstanceMutex = new Mutex(initiallyOwned: true, SingleInstanceMutexName, out bool isNew);
        if (!isNew)
        {
            // Another Clicky is already running — exit quietly.
            Shutdown();
            return;
        }

        // ── Config ────────────────────────────────────────────────────────
        AppConfig.Load();

        // ── Companion (subsystem orchestrator) ────────────────────────────
        _companion = new CompanionManager(Dispatcher);
        _companion.QuitRequested = RequestQuit;
        _companion.Start();

        // ── System tray ───────────────────────────────────────────────────
        _tray = new TrayIcon(_companion, RequestQuit);

        Log.Info("Clicky is running in the background. Hold Ctrl+Alt to talk. Right-click the tray icon for options.");
    }

    private void InstallGlobalExceptionHandlers()
    {
        // Unhandled exceptions on the UI dispatcher — log and keep running.
        DispatcherUnhandledException += (_, args) =>
        {
            Log.Error("Unhandled UI exception", args.Exception);
            args.Handled = true;
        };

        // Fatal exceptions on any thread (logged just before the process dies).
        AppDomain.CurrentDomain.UnhandledException += (_, args) =>
            Log.Error("Fatal unhandled exception",
                args.ExceptionObject as Exception
                ?? new Exception(args.ExceptionObject?.ToString() ?? "unknown"));

        // Exceptions in background Tasks that were never awaited.
        System.Threading.Tasks.TaskScheduler.UnobservedTaskException += (_, args) =>
        {
            Log.Error("Unobserved task exception", args.Exception);
            args.SetObserved();
        };
    }

    /// <summary>Graceful shutdown invoked from the tray "Quit" item.</summary>
    public void RequestQuit()
    {
        Dispatcher.InvokeAsync(() =>
        {
            _companion?.Stop();
            _tray?.Dispose();
            Shutdown();
        });
    }

    protected override void OnExit(ExitEventArgs e)
    {
        _companion?.Stop();
        _tray?.Dispose();
        _singleInstanceMutex?.Dispose();
        base.OnExit(e);
    }
}
