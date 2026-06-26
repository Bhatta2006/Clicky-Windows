using System.Collections.Concurrent;
using System.Windows.Threading;
using Clicky.Actions;
using Clicky.Audio;
using Clicky.Audio.Stt;
using Clicky.Audio.Tts;
using Clicky.Core.Background;
using Clicky.Input;
using Clicky.Llm;
using Clicky.Overlay;
using Clicky.Tray;
using Clicky.Vision;

namespace Clicky.Core;

/// <summary>
/// Central orchestrator + voice state machine. Owns the hotkey, audio capture,
/// STT, vision LLM, and TTS, and runs the push-to-talk pipeline.
///
/// Threading: the UI Dispatcher owns all UI. The global hotkey callback arrives
/// on the UI thread (it pumps messages). The heavy pipeline runs on a Task and
/// marshals UI/status updates back through <see cref="OnUi"/>. No background
/// thread touches a window directly — the fix for the Python port's freezes.
/// </summary>
public sealed class CompanionManager
{
    private readonly Dispatcher _ui;

    private readonly GlobalHotkey _hotkey = new();
    private readonly MouseHook _mouseHook = new();
    private readonly AudioCapture _audio = new();
    private readonly ITranscriber _stt;
    private ILlmClient _llm;
    private ILlmClient _visionLlm;
    private readonly ITextToSpeech _tts;

    private readonly List<ChatMessage> _history = new();
    private readonly ActionRegistry _actions = BuildActions();

    // Background agent fleet (headless builders) + queued spoken announcements
    // for tasks that finish while we're busy with a foreground interaction.
    private readonly BackgroundTaskManager _background;
    private readonly ConcurrentQueue<BackgroundTask> _bgAnnounce = new();

    private OverlayController? _overlay;
    private SelectionManager? _selection;   // "Point & Ask" lasso during push-to-talk
    private PanelWindow? _panel;
    private ChatInputWindow? _chatWindow;
    private CancellationTokenSource? _pipelineCts;

    // Esc-to-quit: three physical Escape presses within EscQuitWindowMs quits Clicky.
    private long _lastEscTick;
    private int _escStreak;
    private const long EscQuitWindowMs = 1200;
    // True while AgentLoop is running; prevents OnTtsIdle from resetting state
    // to Idle between iterations (TTS goes silent after every step).
    private bool _loopRunning;

    public event Action<string>? StatusChanged;

    /// <summary>Raised on the UI thread when the pipeline fails, with the error detail.</summary>
    public event Action<string>? ErrorOccurred;

    /// <summary>Set by App; invoked when the user chooses Quit from the panel/tray.</summary>
    public Action? QuitRequested;

    public VoiceState State { get; private set; } = VoiceState.Idle;

    public CompanionManager(Dispatcher uiDispatcher)
    {
        _ui = uiDispatcher;
        _stt = Providers.CreateStt();
        _tts = Providers.CreateTts();
        _llm = Providers.CreateLlm(Settings.SelectedBrain);
        _visionLlm = Providers.CreateLlm(Settings.SelectedEyes);
        ApplySavedModel();

        // Background fleet gets its OWN fresh LLM client per worker (the foreground
        // _llm is single-threaded against the on-screen loop). Workers ask before
        // running risky shell commands; completions are spoken when we're free.
        _background = new BackgroundTaskManager(MakeBackgroundLlm)
        {
            ConfirmRisky = ConfirmRiskyCommand,
        };
        _background.TaskCompleted += OnBackgroundTaskCompleted;
    }

    // A function-invoking IChatClient for the background fleet, on the active brain + the
    // user's saved model, with the worker iteration cap (CLICKY_BG_MAX_STEPS) applied.
    private Microsoft.Extensions.AI.IChatClient MakeBackgroundLlm()
    {
        var saved = Settings.GetModel("Brain", CurrentBrain, "");
        return BackgroundLlm.Create(CurrentBrain, saved, AppConfig.BgMaxSteps);
    }

    /// <summary>The active brain (resolved to one that actually has a key).</summary>
    public string CurrentBrain => Providers.ResolveBrain(Settings.SelectedBrain);

    /// <summary>The model id the active brain is currently using.</summary>
    public string CurrentModel => _llm.Model;

    public string CurrentEyes => Providers.ResolveBrain(Settings.SelectedEyes);
    public string CurrentEyesModel => _visionLlm.Model;

    // Restore the user's last model choice for the active brain (if any).
    private void ApplySavedModel()
    {
        var savedBrain = Settings.GetModel("Brain", CurrentBrain, _llm.Model);
        if (!string.IsNullOrWhiteSpace(savedBrain)) _llm.Model = savedBrain;

        var savedEyes = Settings.GetModel("Eyes", CurrentEyes, _visionLlm.Model);
        if (!string.IsNullOrWhiteSpace(savedEyes)) _visionLlm.Model = savedEyes;
    }

    private static ActionRegistry BuildActions() =>
        new ActionRegistry()
            // element-id actions (SoM mode — preferred when badges are visible)
            .Register(new ClickIdAction())
            .Register(new RightClickIdAction())
            .Register(new DoubleClickIdAction())
            .Register(new ScrollIdAction())
            // coordinate-based mouse (fallback / grid mode)
            .Register(new ClickAction())
            .Register(new RightClickAction())
            .Register(new DoubleClickAction())
            .Register(new Clicky.Actions.DragAction())
            // apps & web
            .Register(new OpenAppAction())
            .Register(new OpenUrlAction())
            // overlay
            .Register(new HighlightAction())
            .Register(new DrawLineAction())
            .Register(new DrawArrowAction())
            .Register(new DrawRectAction())
            .Register(new DrawEllipseAction())
            .Register(new DrawCurveAction())
            .Register(new DrawNodeAction())
            .Register(new ClearAction())
            // keyboard & timing (Phase 1 agent)
            .Register(new TypeAction())
            .Register(new KeyAction())
            .Register(new ScrollAction())
            .Register(new WaitAction())
            // pointing (fly-to overlay animation)
            .Register(new PointAction())
            // delegate long/complex builds to the headless background fleet
            .Register(new DelegateAction())
            // agent loop control (no-ops; exist only to appear in system prompt)
            .Register(new DoneAction())
            .Register(new AskAction())
            .Register(new StuckAction());

    public void Start()
    {
        Log.Info("CompanionManager starting…");

        _overlay = new OverlayController();
        _selection = new SelectionManager(_mouseHook, _overlay);

        _hotkey.Pressed  += OnHotkeyPressed;
        _hotkey.Released += OnHotkeyReleased;
        _hotkey.EscapePressed += OnEscapePressed;
        _hotkey.ChatHotkeyPressed += OnChatHotkey;
        _hotkey.ActivateHotkeyPressed += OnActivateHotkey;
        _hotkey.Start();

        _audio.PowerLevel += level => OnUi(() => _overlay?.SetPower(level));
        _tts.Idle += OnTtsIdle;

        // Warm up the local model off the UI thread so the first utterance is fast.
        _ = Task.Run(async () =>
        {
            try { await _stt.WarmupAsync(); }
            catch (Exception ex) { Log.Error("STT warmup failed", ex); }
        });

        SetState(VoiceState.Idle);
        SetStatus("Ready");

        // First-run welcome bubble next to the cursor.
        if (!Settings.Onboarded)
        {
            Settings.Onboarded = true;
            _ = Task.Run(async () =>
            {
                await Task.Delay(1200);
                OnUi(() => _overlay?.ShowMessage("hey! i'm clicky", 4));
            });
        }
    }

    public void Stop()
    {
        Log.Info("CompanionManager stopping…");
        try { _pipelineCts?.Cancel(); } catch { }
        try { _background.CancelAll(); } catch { }
        _hotkey.Pressed  -= OnHotkeyPressed;
        _hotkey.Released -= OnHotkeyReleased;
        _hotkey.EscapePressed -= OnEscapePressed;
        _hotkey.ChatHotkeyPressed -= OnChatHotkey;
        _hotkey.ActivateHotkeyPressed -= OnActivateHotkey;
        _hotkey.Dispose();
        _mouseHook.Dispose();
        try { _chatWindow?.Close(); } catch { }
        _audio.Dispose();
        _overlay?.Stop();
        _tts.Idle -= OnTtsIdle;
        (_tts as IDisposable)?.Dispose();
        (_stt as IDisposable)?.Dispose();
    }

    public void ShowPanel() => OnUi(() =>
    {
        _panel ??= new PanelWindow(this);
        _panel.ShowNearTray();
    });

    public void SetModel(string model)
    {
        _llm.Model = model;
        Settings.SetModel("Brain", CurrentBrain, model);
        Log.Info($"Brain Model → {model}");
    }

    public void SetEyesModel(string model)
    {
        _visionLlm.Model = model;
        Settings.SetModel("Eyes", CurrentEyes, model);
        Log.Info($"Eyes Model → {model}");
    }

    /// <summary>Switch the brain (LLM provider) at runtime from the panel.</summary>
    public void SetBrain(string brain)
    {
        _llm = Providers.CreateLlm(brain);
        Settings.SelectedBrain = Providers.ResolveBrain(brain);
        ApplySavedModel();
        Log.Info($"Brain → {Settings.SelectedBrain} ({_llm.Model})");
    }

    public void SetEyes(string eyes)
    {
        _visionLlm = Providers.CreateLlm(eyes);
        Settings.SelectedEyes = Providers.ResolveBrain(eyes);
        ApplySavedModel();
        Log.Info($"Eyes → {Settings.SelectedEyes} ({_visionLlm.Model})");
    }

    /// <summary>Invoked from the panel/tray Quit; App handles actual shutdown.</summary>
    public void RequestQuit() => QuitRequested?.Invoke();

    // ── Hotkey (UI thread) ────────────────────────────────────────────────────
    private void OnHotkeyPressed()
    {
        // Interrupt any in-flight response — a new utterance always wins.
        try { _pipelineCts?.Cancel(); } catch { }
        _tts.Stop();

        _audio.StartRecording();
        _selection?.Arm();   // start watching for a "Point & Ask" lasso
        SetState(VoiceState.Listening);
        SetStatus("Listening…");
    }

    private void OnHotkeyReleased()
    {
        var pcm = _audio.StopRecording();

        // Take whatever region the user circled while talking (null if they drew nothing).
        _selection?.Disarm();
        var selected = _selection?.Take();
        var grounding = selected is null ? null : new GroundingContext(selected);

        SetState(VoiceState.Processing);
        SetStatus("Thinking…");

        var cts = new CancellationTokenSource();
        _pipelineCts = cts;
        _ = Task.Run(() => RunPipelineAsync(pcm, grounding, cts.Token));
    }

    private void OnEscapePressed()
    {
        // If the chat box is open, Escape just dismisses it — it must NOT cancel the
        // pipeline or count toward the quit streak.
        if (_chatWindow?.IsOpen == true)
        {
            _chatWindow.Hide();
            _escStreak = 0;
            return;
        }

        // Global stop: cancel any in-flight pipeline, silence TTS, wipe drawings, go idle.
        try { _pipelineCts?.Cancel(); } catch { }
        _tts.Stop();
        _selection?.Cancel();        // drop any in-progress / pending lasso
        _overlay?.ClearAnnotations();
        BackToIdle();

        // Count rapid consecutive presses → quit on the third within the window.
        long now = Environment.TickCount64;
        _escStreak = (now - _lastEscTick <= EscQuitWindowMs) ? _escStreak + 1 : 1;
        _lastEscTick = now;

        if (_escStreak >= 3)
        {
            _escStreak = 0;
            Log.Info("Esc ×3 — quitting Clicky.");
            RequestQuit();
        }
        else if (_escStreak == 2)
        {
            _overlay?.ShowMessage("press esc again to quit", 1.2);
        }
    }

    // ── Activate hotkey (Ctrl+Shift+S) ──────────────────────────────────────────
    // Toggle push-to-talk: first press starts listening, second press (or Esc)
    // stops recording and processes. Mirrors the Ctrl+Alt hold, but as a toggle.
    private void OnActivateHotkey()
    {
        if (State == VoiceState.Listening)
        {
            // Already listening — stop recording and process (same as releasing Ctrl+Alt).
            OnHotkeyReleased();
        }
        else
        {
            // Start listening (same as pressing Ctrl+Alt).
            OnHotkeyPressed();
        }
    }

    // ── Chat box (Ctrl+Shift+C) ────────────────────────────────────────────────
    // Toggle a focusable text box near the virtual cursor. Typed queries run the
    // full agent pipeline (capture → act → speak), identical to a spoken request.
    private void OnChatHotkey() => OnUi(() =>
    {
        if (_chatWindow?.IsOpen == true) { _chatWindow.Hide(); return; }

        _chatWindow ??= new ChatInputWindow();
        var (x, y) = _overlay?.VirtualCursorPosition ?? (0, 0);
        _chatWindow.ShowNear(x, y, StartTextQuery);
    });

    // Kick off the agent pipeline for a typed query (no audio / STT).
    private void StartTextQuery(string text)
    {
        if (string.IsNullOrWhiteSpace(text)) return;

        // A new request always wins — interrupt anything in flight.
        try { _pipelineCts?.Cancel(); } catch { }
        _tts.Stop();
        SetState(VoiceState.Processing);
        SetStatus("Thinking…");
        Log.Info($"Typed: {text}");

        var cts = new CancellationTokenSource();
        _pipelineCts = cts;
        _ = Task.Run(() => RunTextPipelineAsync(text, cts.Token));
    }

    // ── Pipeline (background) ──────────────────────────────────────────────────
    // Spoken input: transcribe + capture concurrently, then run the shared agent core.
    private async Task RunPipelineAsync(byte[] pcm, GroundingContext? grounding, CancellationToken ct)
    {
        try
        {
            // 1+2. Transcribe and capture screens concurrently.
            var capTask  = Task.Run(ScreenCapture.CaptureAll, ct);
            var userText = await _stt.TranscribeAsync(pcm, ct);
            ct.ThrowIfCancellationRequested();

            if (string.IsNullOrWhiteSpace(userText))
            {
                Log.Info("Empty transcript — back to idle.");
                OnUi(() => _overlay?.ClearAnnotations());   // drop any lasso left from this turn
                BackToIdle();
                return;
            }
            Log.Info($"Heard: {userText}");

            var screens = await capTask;
            ct.ThrowIfCancellationRequested();

            await RunAgentCoreAsync(userText, screens, grounding, ct);
        }
        catch (OperationCanceledException) { Log.Info("Pipeline cancelled."); }
        catch (Exception ex) { OnPipelineError(ex); }
    }
    // Typed input (Ctrl+Shift+C): capture screens, then run the same agent core.
    private async Task RunTextPipelineAsync(string userText, CancellationToken ct)
    {
        try
        {
            var screens = await Task.Run(ScreenCapture.CaptureAll, ct);
            ct.ThrowIfCancellationRequested();

            // Typed queries (Ctrl+Shift+C) have no lasso — full-screen grounding as before.
            await RunAgentCoreAsync(userText, screens, grounding: null, ct);
        }
        catch (OperationCanceledException) { Log.Info("Pipeline cancelled."); }
        catch (Exception ex) { OnPipelineError(ex); }
    }

    // Shared core: reason → act → observe until done, then update history + speak.
    // Used identically by spoken and typed input so they behave the same.
    private async Task RunAgentCoreAsync(string userText, List<CapturedScreen> screens, GroundingContext? grounding, CancellationToken ct)
    {
        OnUi(() =>
        {
            SetState(VoiceState.Responding);
            SetStatus("thinking…");
            _overlay?.ClearAnnotations(); // wipe drawings/highlights from the previous task
        });

        // Run the agent loop: model reasons → acts → observes, until [DONE].
        // _loopRunning suppresses the OnTtsIdle→BackToIdle path for the duration.
        _loopRunning = true;
        AgentResult result;
        try
        {
            result = await new AgentLoop().RunAsync(
                goal:                userText,
                initialScreens:      screens,
                conversationHistory: _history,
                brainLlm:            _llm,
                visionLlm:           _visionLlm,
                buildPrompt:         (hasSom, grounded) => SystemPrompt.Build(BuildCapabilities(), hasSom, grounded),
                buildVisionPrompt:   (hasSom, grounded) => SystemPrompt.BuildVisionPrompt(hasSom, grounded),
                actions:             _actions,
                tts:                 _tts,
                overlay:             _overlay,
                onUi:                OnUi,
                onStatus:            s => OnUi(() => SetStatus(s)),
                ct:                  ct,
                startBackgroundTask: req => _background.Start(req).Title,
                setAgentMode:        pin => OnUi(() => _overlay?.SetAgentMode(pin)),
                grounding:           grounding);
        }
        finally
        {
            _loopRunning = false;
        }

        ct.ThrowIfCancellationRequested();

        // Update conversation history with goal + agent summary.
        _history.Add(new ChatMessage("user", userText));
        _history.Add(new ChatMessage("assistant", result.Summary));
        int max = AppConfig.MaxHistoryExchanges * 2;
        if (_history.Count > max) _history.RemoveRange(0, _history.Count - max);

        Log.Info($"Agent done — {result.Summary}");

        if (!_tts.IsBusy) BackToIdle();
    }

    private void OnPipelineError(Exception ex)
    {
        Log.Error("Pipeline error", ex);
        OnUi(() =>
        {
            SetStatus("Error — try again");
            ErrorOccurred?.Invoke(ex.Message);
        });
        BackToIdle();
    }

    private void OnTtsIdle()
    {
        // Only go idle when the agent loop is not running — during the loop, TTS
        // goes quiet after every step and we must NOT reset state to Idle mid-task.
        if (State == VoiceState.Responding && !_loopRunning) BackToIdle();
    }

    private void BackToIdle() => OnUi(() =>
    {
        SetState(VoiceState.Idle);
        SetStatus("Ready");
        // A background task may have finished while we were busy — speak it now.
        FlushBackgroundAnnouncements();
    });

    // ── Background agents ───────────────────────────────────────────────────────

    // The live action list + a status block so the model can both delegate ([BG:])
    // and report on running jobs when asked.
    private string BuildCapabilities()
    {
        var caps = _actions.BuildPromptSection();
        var status = _background.StatusReport();
        return string.IsNullOrEmpty(status) ? caps : $"{caps}\n\n{status}";
    }

    // Fires on a background thread when a task finishes; queue it and try to speak.
    private void OnBackgroundTaskCompleted(BackgroundTask task)
    {
        _bgAnnounce.Enqueue(task);
        OnUi(FlushBackgroundAnnouncements);
    }

    // Speak any finished-task summaries — but only when we're idle and the voice is
    // free, so we never talk over an in-progress on-screen response.
    private void FlushBackgroundAnnouncements()
    {
        if (State != VoiceState.Idle || _tts.IsBusy) return;

        bool spoke = false;
        while (_bgAnnounce.TryDequeue(out var task))
        {
            string lead = task.Status == BgStatus.Done
                ? $"heads up — your background task, {task.Title}, is done. "
                : $"heads up — your background task, {task.Title}, didn't finish. ";
            _tts.Enqueue(lead + task.Summary);
            spoke = true;
        }

        // Animate the cursor while it speaks; OnTtsIdle resets us to Idle after.
        if (spoke) SetState(VoiceState.Responding);
    }

    // Asked from a worker thread before a risky shell command runs.
    private bool ConfirmRiskyCommand(string command)
    {
        if (!AppConfig.BgConfirmRisky) return true; // confirmation disabled → allow
        return OnUiResult(() => System.Windows.MessageBox.Show(
            $"A background task wants to run a potentially risky command:\n\n{command}\n\nAllow it?",
            "Clicky — confirm command",
            System.Windows.MessageBoxButton.YesNo,
            System.Windows.MessageBoxImage.Warning) == System.Windows.MessageBoxResult.Yes);
    }

    private T OnUiResult<T>(Func<T> func) =>
        _ui.CheckAccess() ? func() : _ui.Invoke(func);

    // ── State / status ─────────────────────────────────────────────────────────
    private void SetState(VoiceState state)
    {
        State = state;
        OnUi(() =>
        {
            _overlay?.SetVoiceState(state);
            // NOTE: cursor pinning (SetAgentMode) is now handled surgically inside
            // AgentLoop — only during action execution + settle, not the entire
            // Responding phase. This keeps the cursor free-flowing while thinking.
        });
    }

    internal void SetStatus(string status) => OnUi(() => StatusChanged?.Invoke(status));

    internal void OnUi(Action action)
    {
        if (_ui.CheckAccess()) action();
        else _ui.InvokeAsync(action);
    }

    private static string Trunc(string s, int n = 80) => s.Length <= n ? s : s[..n] + "…";
}
