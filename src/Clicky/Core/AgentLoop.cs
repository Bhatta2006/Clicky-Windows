using System.Text.RegularExpressions;
using Clicky.Actions;
using Clicky.Audio.Tts;
using Clicky.Llm;
using Clicky.Overlay;
using Clicky.Vision;
using UiaScan = Clicky.Vision.UiaScanner;
using DxgiChangeDetector = Clicky.Vision.DxgiChangeDetector;

namespace Clicky.Core;

/// <summary>
/// Result returned when the agent loop exits.
/// Summary  — what the agent accomplished (spoken status / overlay label).
/// Question — non-null when the agent emitted [ASK:...] and needs user input.
/// HitLimit — true if we exhausted MaxIterations without a terminal tag.
/// </summary>
public sealed record AgentResult(string Summary, string? Question, bool HitLimit);

/// <summary>
/// Drives the ReAct (Reason → Act → Observe) loop for multi-step tasks.
///
/// Each iteration:
///   1. Sends goal + accumulated observations + fresh screenshots to the LLM.
///   2. Streams the response through TTS (narration is spoken as it arrives).
///   3. Executes any action tags via ActionRegistry.
///   4. Checks for [DONE] / [ASK] / [STUCK] to decide whether to continue.
///   5. Re-captures the screen and injects an observation message for the next turn.
///
/// Simple one-shot responses (Q&amp;A, quick actions) are handled naturally: the
/// model speaks, acts, and immediately emits [DONE:] — the loop exits after one
/// iteration.  Multi-step tasks iterate autonomously until the goal is met.
/// </summary>
public sealed partial class AgentLoop
{
    private const int MaxIterations = 16;
    // Adaptive settle: fire re-capture when screen idle for SettleIdleMs; cap at SettleMaxMs.
    private const int SettleIdleMs = 80;
    private const int SettleMaxMs  = 2000;
    // Keep at most this many prior loop exchanges in context to bound token use.
    private const int MaxLoopHistoryPairs = 5;

    public async Task<AgentResult> RunAsync(
        string goal,
        List<CapturedScreen> initialScreens,
        IReadOnlyList<ChatMessage> conversationHistory,
        ILlmClient brainLlm,
        ILlmClient visionLlm,
        Func<bool, bool, string> buildPrompt,
        Func<bool, bool, string> buildVisionPrompt,
        ActionRegistry actions,
        ITextToSpeech tts,
        OverlayController? overlay,
        Action<Action> onUi,
        Action<string> onStatus,
        CancellationToken ct,
        Func<string, string>? startBackgroundTask = null,
        Action<bool>? setAgentMode = null,
        GroundingContext? grounding = null)
    {
        bool grounded = grounding != null;
        var loopMessages   = new List<ChatMessage>();
        var currentScreens = initialScreens;

        // Element state — Set-of-Mark badges + manifest the model uses for exact clicks.
        List<UiaElement> currentElements = [];
        string winTitle = "";
        Dictionary<int, (double X, double Y)> elementMap = [];

        // Pre-scan UIA BEFORE the first iteration so the very first action is element-based
        // (exact, badge-resolved) instead of a coordinate guess off the grid. The model
        // mis-clicking on step 1 — then correcting — is the single biggest accuracy problem,
        // and it happens precisely because step 1 had no badges. The scan has its own short
        // timeout; if it finds elements we recapture the screens with SoM badges drawn on.
        try
        {
            var initialScan = await Task.Run(() => UiaScan.Scan(), ct);
            if (initialScan.Elements.Count > 0)
            {
                currentElements = initialScan.Elements;
                winTitle        = initialScan.WindowTitle;
                elementMap      = BuildElementMap(currentElements);
                currentScreens  = ScreenCapture.CaptureAll(currentElements);
            }
        }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex) { Log.Error("initial UIA pre-scan failed", ex); }

        // Set when a click/drag action produced no visible screen change; prepended to the
        // next iteration's observation so the LLM can recover from missed clicks.
        string? pendingWarning = null;

        // Repeat-action detection: if the exact same action tag appears two consecutive
        // times we escalate; three times we force-exit to break infinite loops.
        string? lastActionFingerprint = null;
        int     repeatActionCount     = 0;

        for (int iter = 0; iter < MaxIterations; iter++)
        {
            ct.ThrowIfCancellationRequested();
            onStatus(iter == 0 ? "thinking…" : $"step {iter + 1}…");

            // Show overlay step indicator after the first iteration.
            if (iter > 0)
                onUi(() => overlay?.ShowMessage($"step {iter + 1}", 1));

            // Context = conversation history (prior sessions) + loop history (this task).
            var context = conversationHistory.Concat(loopMessages).ToList();

            bool hasSom = currentElements.Count > 0;
            string systemPrompt = buildPrompt(hasSom, grounded);

            // Point & Ask: crop the circled region fresh this iteration so it tracks the live screen.
            FocusedRegion? focus = grounding?.Capture();

            // Build the manifest text when SoM elements are present.
            string manifest = hasSom
                ? UiaScan.BuildManifest(currentElements, winTitle)
                : "";

            // Observation text injected as the user message for iterations 2+.
            // The goal is repeated every iteration so conversation history doesn't override it.
            // In SoM mode the manifest is appended so the LLM has element names alongside the image.
            string observationBase = iter == 0
                ? goal
                : $"{(pendingWarning != null ? pendingWarning + "\n" : "")}" +
                  $"observation: the screen has been updated after your last action. " +
                  $"the original goal was: \"{goal}\". " +
                  $"IMPORTANT: if the goal is ALREADY COMPLETE or was a simple question you already answered, " +
                  $"you MUST emit [DONE:brief summary] immediately — do NOT repeat your previous answer " +
                  $"and do NOT take another action unless something is genuinely unfinished. " +
                  $"only continue if there is a concrete next step that has not been done yet.";
            pendingWarning = null;

            string userText = hasSom
                ? $"{observationBase}\n\n{manifest}"
                : observationBase;

            // When the user circled a region, lead with its metadata so the model (and any future
            // action planning) knows exactly where it sits in screen space.
            if (focus is not null)
                userText = $"[focused region] {focus.BuildMetadata()}\n\n{userText}";

            var images = currentScreens
                .Select(s => new LlmImage(s.Jpeg, "image/jpeg", s.Label))
                .ToList();

            // The focused crop leads the image list so the vision model treats it as primary.
            if (focus is not null)
                images.Insert(0, new LlmImage(focus.Jpeg, "image/jpeg", focus.BuildLabel()));

            // --- NEW VISION STEP ---
            string visionResponse = "";
            try
            {
                onStatus(iter == 0 ? "looking…" : $"step {iter + 1} (looking)…");
                string visionSystemPrompt = buildVisionPrompt(hasSom, grounded);
                visionResponse = await visionLlm.StreamChatAsync(
                    userText, images, Array.Empty<ChatMessage>(), visionSystemPrompt,
                    onDelta: _ => { }, // Do not stream vision output to TTS
                    ct: ct);
                
                ct.ThrowIfCancellationRequested();
                string trunc = visionResponse.Length > 60 ? visionResponse[..60].Replace("\n", " ") + "..." : visionResponse.Replace("\n", " ");
                Log.Info($"[Loop {iter + 1}] Vision analysis: {trunc}");
            }
            catch (Exception ex)
            {
                Log.Warn($"Vision model failed: {ex.Message}");
                visionResponse = "[vision analysis failed - proceed with caution]";
            }

            // Prepare text for the brain model
            string brainUserText = $"{userText}\n\n--- Visual Grounding Analysis ---\n{visionResponse}\n--------------------------------";
            var emptyImages = new List<LlmImage>();

            onStatus(iter == 0 ? "thinking…" : $"step {iter + 1} (thinking)…");

            // Stream this iteration; TTS hears each chunk as it arrives.
            var chunker = new TtsChunker(tts);
            string fullResponse = await brainLlm.StreamChatAsync(
                brainUserText, emptyImages, context, systemPrompt,
                onDelta: d => chunker.Push(d),
                ct: ct);
            ct.ThrowIfCancellationRequested();
            chunker.Flush();

            // Wait for TTS to finish speaking the narration BEFORE executing actions.
            // Without this gate the actions race ahead while the user is still hearing
            // the previous sentence — after a few iterations TTS lags by multiple steps.
            await WaitForTtsIdleAsync(tts, ct);
            ct.ThrowIfCancellationRequested();

            Log.Info($"[Loop {iter + 1}/{MaxIterations}] {Trunc(fullResponse)}");

            // Check terminal tags before executing actions (execution still happens).
            var doneM  = DoneRx().Match(fullResponse);
            var askM   = AskRx().Match(fullResponse);
            var stuckM = StuckRx().Match(fullResponse);

            bool hasRealActions = HasAnyRealAction(fullResponse);

            // Pin the virtual cursor only while executing actions + settle wait.
            // This keeps the cursor freely following the mouse during thinking/speaking,
            // and only locks it when Clicky is actively clicking/typing on screen.
            if (hasRealActions)
                setAgentMode?.Invoke(true);

            // Execute real action tags (TYPE, KEY, CLICK, OPEN, …).
            // DONE/ASK/STUCK are registered as no-ops so ProcessAsync harmlessly visits them.
            var actx = new ActionContext
            {
                Screens    = currentScreens,
                Overlay    = overlay,
                OnUi       = onUi,
                ElementMap = elementMap.Count > 0 ? elementMap : null,
                StartBackgroundTask = startBackgroundTask,
            };
            await actions.ProcessAsync(fullResponse, actx);

            if (doneM.Success)
            {
                setAgentMode?.Invoke(false);
                return new AgentResult(doneM.Groups[1].Value.Trim(), null, false);
            }

            if (askM.Success)
            {
                setAgentMode?.Invoke(false);
                // Show the question in the overlay so the user can read it.
                var q = askM.Groups[1].Value.Trim();
                onUi(() => overlay?.ShowMessage(q, 8));
                return new AgentResult("", q, false);
            }

            if (stuckM.Success)
            {
                setAgentMode?.Invoke(false);
                return new AgentResult(stuckM.Groups[1].Value.Trim(), null, false);
            }

            // No-action-means-done: if the LLM responded with zero real action tags
            // AND no terminal tag, it was a pure conversational answer (Q&A, explanation).
            // Treat as implicit [DONE] — prevents the loop from re-asking the same question.
            if (!hasRealActions)
            {
                setAgentMode?.Invoke(false);
                // Use the full spoken text as the summary (strip any stray control tags).
                string implicitSummary = StripControlTags(fullResponse);
                if (implicitSummary.Length > 200)
                    implicitSummary = implicitSummary[..200] + "…";
                Log.Info($"[Loop {iter + 1}] No action tags — implicit DONE.");
                return new AgentResult(implicitSummary, null, false);
            }

            // Store this exchange as text-only loop history (images are always re-sent fresh).
            loopMessages.Add(new ChatMessage("user", userText));
            loopMessages.Add(new ChatMessage("assistant", StripControlTags(fullResponse)));

            // Trim to keep token budget manageable.
            if (loopMessages.Count > MaxLoopHistoryPairs * 2)
                loopMessages.RemoveRange(0, loopMessages.Count - MaxLoopHistoryPairs * 2);

            // Run UIA scan concurrently with the settle wait — typically done before settle fires.
            DxgiChangeDetector.ResetChangeDetection();
            var scanTask = Task.Run(() => UiaScan.Scan(), ct);
            await DxgiChangeDetector.WaitForSettleAsync(ct, SettleIdleMs, SettleMaxMs);

            // Unpin cursor after settle — it will smoothly drift back to the real mouse.
            setAgentMode?.Invoke(false);
            ct.ThrowIfCancellationRequested();

            var scanResult  = await scanTask;
            currentElements = scanResult.Elements;
            winTitle        = scanResult.WindowTitle;
            elementMap      = BuildElementMap(currentElements);

            // If a click/drag produced no visible screen change, warn the LLM next iteration.
            if (HasClickAction(fullResponse) && !DxgiChangeDetector.HasScreenChanged())
                pendingWarning =
                    "[no-effect warning: the previous click/drag produced no visible screen change. " +
                    "the target may have moved, been covered by another window, or the coordinates were off. " +
                    "inspect the fresh screenshot carefully and try a corrected approach — " +
                    "or emit [STUCK] if genuinely blocked.]";

            // Repeat-action detection: track the dominant action tag across iterations.
            // Two identical consecutive actions → escalate warning.
            // Three identical consecutive actions → force-exit (breaks infinite retry loops).
            string? fingerprint = ExtractActionFingerprint(fullResponse);
            if (fingerprint != null)
            {
                if (fingerprint == lastActionFingerprint)
                {
                    repeatActionCount++;
                    if (repeatActionCount >= 2)
                    {
                        Log.Warn($"Loop abort: same action repeated {repeatActionCount + 1}x: {fingerprint}");
                        return new AgentResult(
                            "i kept trying the same thing and it wasn't working — " +
                            "try rephrasing or telling me a different approach.",
                            null, false);
                    }
                    // First repeat: steer toward a genuinely different tactic next iteration.
                    pendingWarning = (pendingWarning is null ? "" : pendingWarning + "\n") +
                        $"[repeat warning: you've used the exact same action ({fingerprint}) " +
                        "twice in a row and it isn't working. do NOT repeat it again. switch " +
                        "tactics — different coordinates, a different element, a keyboard " +
                        "shortcut, scroll it into view, or reach it by another route entirely.]";
                }
                else
                {
                    lastActionFingerprint = fingerprint;
                    repeatActionCount     = 0;
                }
            }

            // Re-capture with SoM badges when UIA found elements; fall back to grid otherwise.
            currentScreens = currentElements.Count > 0
                ? ScreenCapture.CaptureAll(currentElements)
                : ScreenCapture.CaptureAll();
        }

        return new AgentResult(
            "i hit my step limit — press the button and tell me to keep going if you'd like.",
            null,
            HitLimit: true);
    }

    // ── Helpers ───────────────────────────────────────────────────────────────

    private static Dictionary<int, (double X, double Y)> BuildElementMap(List<UiaElement> elements) =>
        elements.ToDictionary(
            e => e.Id,
            e => ((e.Bounds.Left + e.Bounds.Right) / 2.0, (e.Bounds.Top + e.Bounds.Bottom) / 2.0));

    /// <summary>
    /// Returns immediately if TTS is already silent; otherwise awaits the next
    /// Idle event.  Guards against the race where IsBusy flips between the check
    /// and the subscription by re-checking after hooking the event.
    /// </summary>
    private static Task WaitForTtsIdleAsync(ITextToSpeech tts, CancellationToken ct)
    {
        if (!tts.IsBusy) return Task.CompletedTask;

        var tcs = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);

        void OnIdle()
        {
            tts.Idle -= OnIdle;
            tcs.TrySetResult();
        }

        tts.Idle += OnIdle;

        // Re-check after subscribing: Idle may have fired between the first IsBusy
        // check and the += above, meaning we'd wait forever without this guard.
        if (!tts.IsBusy)
        {
            tts.Idle -= OnIdle;
            return Task.CompletedTask;
        }

        ct.Register(() =>
        {
            tts.Idle -= OnIdle;
            tcs.TrySetCanceled(ct);
        });

        return tcs.Task;
    }

    private static string StripControlTags(string s) =>
        ControlTagRx().Replace(s, "").Trim();

    private static string Trunc(string s, int n = 120) =>
        s.Length <= n ? s : s[..n] + "…";

    [GeneratedRegex(@"\[DONE:([^\]]*)\]",  RegexOptions.IgnoreCase)]
    private static partial Regex DoneRx();

    [GeneratedRegex(@"\[ASK:([^\]]*)\]",   RegexOptions.IgnoreCase)]
    private static partial Regex AskRx();

    [GeneratedRegex(@"\[STUCK:([^\]]*)\]", RegexOptions.IgnoreCase)]
    private static partial Regex StuckRx();

    [GeneratedRegex(@"\[(DONE|ASK|STUCK):[^\]]*\]", RegexOptions.IgnoreCase)]
    private static partial Regex ControlTagRx();

    private static bool HasClickAction(string response) => ClickActionRx().IsMatch(response);

    // Matches [CLICK:], [RCLICK:], [DCLICK:], [CLICKID:], [RCLICKID:], [DCLICKID:], [DRAG:]
    [GeneratedRegex(@"\[((R|D)?CLICK(ID)?|DRAG):", RegexOptions.IgnoreCase)]
    private static partial Regex ClickActionRx();

    /// <summary>
    /// Returns true when the response contains ANY real (state-changing) action tag.
    /// Excludes annotation-only tags (DRAW, POINT, HIGHLIGHT, CLEAR) and terminal tags
    /// (DONE, ASK, STUCK) — those don't count as "real actions" for loop continuation.
    /// </summary>
    private static bool HasAnyRealAction(string response) => RealActionRx().IsMatch(response);

    [GeneratedRegex(
        @"\[(?:CLICKID|RCLICKID|DCLICKID|SCROLLID|CLICK|RCLICK|DCLICK|SCROLL|DRAG|TYPE|KEY|OPEN|WAIT|BG):",
        RegexOptions.IgnoreCase)]
    private static partial Regex RealActionRx();

    /// <summary>
    /// Extracts the first real action tag from a response as a fingerprint string.
    /// Annotation tags (DRAW/POINT/HIGHLIGHT/CLEAR) and exit tags (DONE/ASK/STUCK)
    /// are excluded — only state-changing actions count for repeat detection.
    /// </summary>
    private static string? ExtractActionFingerprint(string response)
    {
        var m = ActionFingerprintRx().Match(response);
        return m.Success ? m.Value : null;
    }

    // Ordered so longer names (CLICKID, RCLICKID, DCLICKID, SCROLLID) match before shorter prefixes.
    [GeneratedRegex(
        @"\[(?:CLICKID|RCLICKID|DCLICKID|SCROLLID|CLICK|RCLICK|DCLICK|SCROLL|DRAG|TYPE|KEY|OPEN|WAIT):[^\]]*\]",
        RegexOptions.IgnoreCase)]
    private static partial Regex ActionFingerprintRx();
}
