using System.Windows.Threading;
using Clicky.Actions;
using Clicky.Audio;
using Clicky.Audio.Stt;
using Clicky.Audio.Tts;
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
    private readonly AudioCapture _audio = new();
    private readonly ITranscriber _stt;
    private ILlmClient _llm;
    private readonly ITextToSpeech _tts;

    private readonly List<ChatMessage> _history = new();
    private readonly ActionRegistry _actions = BuildActions();
    private readonly string _systemPrompt;

    private OverlayController? _overlay;
    private PanelWindow? _panel;
    private CancellationTokenSource? _pipelineCts;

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
        ApplySavedModel();
        _systemPrompt = SystemPrompt.Build(_actions.BuildPromptSection());
    }

    /// <summary>The active brain (resolved to one that actually has a key).</summary>
    public string CurrentBrain => Providers.ResolveBrain(Settings.SelectedBrain);

    /// <summary>The model id the active brain is currently using.</summary>
    public string CurrentModel => _llm.Model;

    // Restore the user's last model choice for the active brain (if any).
    private void ApplySavedModel()
    {
        var saved = Settings.GetModel(CurrentBrain, _llm.Model);
        if (!string.IsNullOrWhiteSpace(saved)) _llm.Model = saved;
    }

    private static ActionRegistry BuildActions() =>
        new ActionRegistry()
            .Register(new ClickAction())
            .Register(new RightClickAction())
            .Register(new DoubleClickAction())
            .Register(new Clicky.Actions.DragAction())
            .Register(new OpenAppAction())
            .Register(new OpenUrlAction())
            .Register(new HighlightAction())
            .Register(new DrawLineAction())
            .Register(new DrawArrowAction())
            .Register(new DrawRectAction())
            .Register(new DrawEllipseAction())
            .Register(new DrawCurveAction())
            .Register(new ClearAction());

    public void Start()
    {
        Log.Info("CompanionManager starting…");

        _overlay = new OverlayController();

        _hotkey.Pressed += OnHotkeyPressed;
        _hotkey.Released += OnHotkeyReleased;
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
        _hotkey.Pressed -= OnHotkeyPressed;
        _hotkey.Released -= OnHotkeyReleased;
        _hotkey.Dispose();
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
        Settings.SetModel(CurrentBrain, model);
        Log.Info($"Model → {model}");
    }

    /// <summary>Switch the brain (LLM provider) at runtime from the panel.</summary>
    public void SetBrain(string brain)
    {
        _llm = Providers.CreateLlm(brain);
        Settings.SelectedBrain = Providers.ResolveBrain(brain);
        ApplySavedModel();
        Log.Info($"Brain → {Settings.SelectedBrain} ({_llm.Model})");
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
        SetState(VoiceState.Listening);
        SetStatus("Listening…");
    }

    private void OnHotkeyReleased()
    {
        var pcm = _audio.StopRecording();
        SetState(VoiceState.Processing);
        SetStatus("Thinking…");

        var cts = new CancellationTokenSource();
        _pipelineCts = cts;
        _ = Task.Run(() => RunPipelineAsync(pcm, cts.Token));
    }

    // ── Pipeline (background) ──────────────────────────────────────────────────
    private async Task RunPipelineAsync(byte[] pcm, CancellationToken ct)
    {
        try
        {
            // 1+2. Transcribe and capture screens CONCURRENTLY (latency: overlap
            // the STT network round-trip with GDI screen capture).
            var capTask = Task.Run(ScreenCapture.CaptureAll, ct);
            var userText = await _stt.TranscribeAsync(pcm, ct);
            ct.ThrowIfCancellationRequested();

            if (string.IsNullOrWhiteSpace(userText))
            {
                Log.Info("Empty transcript — back to idle.");
                BackToIdle();
                return;
            }
            Log.Info($"Heard: {userText}");

            var screens = await capTask;
            var images = screens
                .Select(s => new LlmImage(s.Jpeg, "image/jpeg", s.Label))
                .ToList();
            ct.ThrowIfCancellationRequested();

            // 3. Stream the model → speak sentences as they arrive.
            var chunker = new TtsChunker(_tts);
            OnUi(() => { SetState(VoiceState.Responding); SetStatus("Speaking…"); });

            string full = await _llm.StreamChatAsync(
                userText, images, _history, _systemPrompt,
                onDelta: d => chunker.Push(d),
                ct: ct);

            ct.ThrowIfCancellationRequested();
            chunker.Flush();

            // 4. Parse pointing (the fly-to-element animation lands in Phase 2).
            var result = PointingParser.Parse(full);
            Log.Info($"Said: {Trunc(result.SpokenText)}" +
                     (result.Coordinate is { } c ? $"  [POINT {c.X},{c.Y} '{result.Label}']" : ""));

            // 4b. If the model pointed at something, fly the tutor cursor there.
            if (result.Coordinate is { } coord)
            {
                var pt = CoordinateMapper.ToPhysical(coord.X, coord.Y, result.ScreenNumber, screens);
                if (pt is { } p)
                    OnUi(() => _overlay?.FlyToAsync(p.X, p.Y, result.Label));
            }

            // 4c. Execute any action tags (click/drag/open/highlight/draw…), in order.
            var actx = new ActionContext { Screens = screens, Overlay = _overlay, OnUi = OnUi };
            await _actions.ProcessAsync(full, actx);

            // 5. Update history (cap to N exchanges).
            _history.Add(new ChatMessage("user", userText));
            _history.Add(new ChatMessage("assistant", result.SpokenText));
            int max = AppConfig.MaxHistoryExchanges * 2;
            if (_history.Count > max) _history.RemoveRange(0, _history.Count - max);

            // If nothing is being spoken, return to idle now; otherwise OnTtsIdle will.
            if (!_tts.IsBusy) BackToIdle();
        }
        catch (OperationCanceledException)
        {
            Log.Info("Pipeline cancelled.");
        }
        catch (Exception ex)
        {
            Log.Error("Pipeline error", ex);
            OnUi(() =>
            {
                SetStatus("Error — try again");
                ErrorOccurred?.Invoke(ex.Message);
            });
            BackToIdle();
        }
    }

    private void OnTtsIdle()
    {
        // TTS finished speaking the full response.
        if (State == VoiceState.Responding) BackToIdle();
    }

    private void BackToIdle() => OnUi(() => { SetState(VoiceState.Idle); SetStatus("Ready"); });

    // ── State / status ─────────────────────────────────────────────────────────
    private void SetState(VoiceState state)
    {
        State = state;
        OnUi(() => _overlay?.SetVoiceState(state));
    }

    internal void SetStatus(string status) => OnUi(() => StatusChanged?.Invoke(status));

    internal void OnUi(Action action)
    {
        if (_ui.CheckAccess()) action();
        else _ui.InvokeAsync(action);
    }

    private static string Trunc(string s, int n = 80) => s.Length <= n ? s : s[..n] + "…";
}
