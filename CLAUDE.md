# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Project Is

**Clicky for Windows** — a native C# tray application that acts as an always-on AI companion. It:
- Listens when the user holds **Ctrl+Alt** (push-to-talk)
- Lets the user **circle a region with the mouse while talking** ("Point & Ask") to ground the answer on one object
- Takes multi-monitor screenshots and scans UI elements via Windows UI Automation
- Runs a **ReAct loop** (Reason → Act → Observe) using a vision-capable LLM
- Speaks responses via TTS and performs actions (clicks, keyboard input, drawing) autonomously
- Delegates complex building/coding jobs to a **headless background agent fleet**

**Stack:** C# / .NET 10 / WPF, NAudio, Whisper.net, Vortice (DXGI/D3D11), Windows UI Automation

---

## Build & Run

**Prerequisites:** Windows 10/11, .NET 10 SDK

```bash
# Build
dotnet build src/Clicky/Clicky.csproj -c Debug

# Run (tray-only — no console window; blue triangle appears in system tray)
dotnet run --project src/Clicky/Clicky.csproj

# Release build
dotnet build src/Clicky/Clicky.csproj -c Release
```

**Configuration:** Copy `.env.example` → `.env` in the repo root and fill in API keys. The app searches for `.env` starting next to the binary, walking up 8 directory levels.

Key `.env` variables:
```
LLM_PROVIDER=openrouter|gemini|custom|nvidia|nebius
OPENROUTER_API_KEY=sk-...
GEMINI_API_KEY=AIz...
NVIDIA_API_KEY=nvapi-...
NEBIUS_API_KEY=...
GROQ_API_KEY=gsk_...
SARVAM_API_KEY=...
TTS_PROVIDER=sarvam|sapi          # sapi = offline Windows TTS
STT_PROVIDER=groq|whisper         # whisper = local offline Whisper.net
MAX_HISTORY_EXCHANGES=10
CLICKY_WORKSPACE_DIR=...          # default: Documents\ClickyWorkspace
CLICKY_BG_MAX_PARALLEL=3          # max workers per wave
CLICKY_BG_MAX_STEPS=24            # max steps per worker
CLICKY_BG_CONFIRM_RISKY=true      # confirm risky shell commands
```

There is no test suite. `dotnet build` is the only verification step and treats warnings as errors.

---

## Architecture

### Orchestration Flow

```
Ctrl+Alt held → GlobalHotkey (WH_KEYBOARD_LL)
                    ↓
             CompanionManager          ← state machine + history
               ├── AudioCapture        ← WASAPI mic, 16 kHz PCM16
               │     └── ITranscriber  ← Groq API or local Whisper.net
               ├── ScreenCapture       ← multi-monitor JPEG + SoM badge overlay
               │     └── UiaScanner   ← Windows UI Automation tree walk
               ├── AgentLoop           ← ReAct multi-step loop (max 16 iterations)
               │     ├── ILlmClient   ← Gemini / OpenRouter / Nvidia / Nebius / Custom (streaming SSE)
               │     ├── ActionRegistry + IAction  ← 30+ actions dispatched by text order
               │     ├── ITextToSpeech ← SAPI or Sarvam (sentence-chunked streaming)
               │     ├── DxgiChangeDetector ← GPU dirty-rect settle detection + change tracking
               │     └── Repeat/No-effect detection ← loop safety guards
               ├── BackgroundTaskManager ← headless builder fleet
               │     ├── BackgroundOrchestrator ← planner → parallel workers → assessor
               │     ├── WorkerAgent   ← MAF ChatClientAgent + structured file/shell/web tools
               │     └── SkillLibrary  ← loads skills/*/SKILL.md guidance
               └── OverlayController   ← per-monitor transparent WPF windows, virtual cursor
```

**Per-interaction pipeline (parallel):**
1. Transcribe audio (Groq or Whisper.net)
2. Capture all monitors (JPEG, downscaled)
3. Pre-scan UIA → numbered yellow badges on screenshot
4. If the user circled a region while talking → crop it as a "FOCUSED REGION" image (Point & Ask)

**Agent loop per iteration:**
1. Build system prompt (persona + action specs + SoM guide if badges visible)
2. Stream response from LLM (with images)
3. Chunk to TTS — speaking starts before generation ends
4. Wait for TTS idle, then parse and execute action tags
5. DXGI settle-wait (GPU dirty-rect idle for 80 ms, fallback 400 ms hard sleep)
6. If no screen change detected after action → inject no-effect warning into next observation
7. If same action repeated → inject repeat warning; 3x repeats → force-exit loop
8. Re-scan UIA, re-capture, loop until `[DONE]` / `[ASK]` / `[STUCK]` / implicit done / iteration limit

### Key Architectural Patterns

**Set-of-Mark (SoM) element grounding**
`UiaScanner.Scan()` walks the foreground window's accessibility tree (~80 elements). `ScreenCapture.CaptureAll(elements)` draws numbered yellow badges on the screenshot. `BuildManifest()` produces a text list like `[3] Button "OK"`. The LLM emits `[CLICKID:3]` instead of coordinate guesses. Coordinate grid fallback is used when no UIA elements are available (games, canvas apps).

**Interactive visual grounding (Point & Ask)**
While holding Ctrl+Alt to talk, the user can **hold the left mouse button and circle a region** ("what is this?", "explain this chart"). A transient `MouseHook` (WH_MOUSE_LL, armed only during push-to-talk → zero idle overhead) swallows the left button so the drag never reaches the app underneath, while letting mouse-moves through so the cursor still tracks. `SelectionManager` accumulates the points, drives a live lasso on the capture-excluded `OverlayController` (so the outline never bleeds into screenshots), and on mouse-up builds a `UserSelection` (bounding box clamped to one monitor, resolved screen number, DPI; sub-8px drags discarded as stray clicks). On push-to-talk release `CompanionManager` wraps it in a `GroundingContext` and threads it into `AgentLoop`. Each iteration the loop crops that region fresh via `ScreenCapture.CaptureRegion` (one small `CopyFromScreen`, no full re-capture) into a `FocusedRegion`, prepends it as the first **vision** image labeled "FOCUSED REGION", appends a grounding instruction to the Eyes + Brain system prompts (`SystemPrompt.Build(..., grounded)`), and leads the observation with the region's coordinate metadata. The crop flows through every provider unchanged because both LLM clients already loop over `images`. It is fully opt-in: draw nothing and the pipeline is byte-for-byte identical to before. `GroundingContext`/`UserSelection` are deliberately generic so future actions (click-this, OCR-this, translate-this) can reuse the same region.

**Extensible action system**
Every ability is an `IAction` implementation with: `Name`, `PromptSpec` (injected into system prompt), `Pattern` (regex), and `ExecuteAsync(ActionContext)`. `ActionRegistry` discovers all registered actions, builds the system prompt section, and dispatches from parsed response text in appearance order. Adding a new capability = one `IAction` class + one `.Register()` call.

**Streaming TTS**
`TtsChunker` buffers LLM token deltas and fires a sentence to TTS the moment punctuation is detected. This keeps perceived latency low — speaking starts mid-generation. The agent loop waits for TTS to go idle before executing any actions to avoid races.

**Adaptive DXGI settle detection**
`DxgiChangeDetector.WaitForSettleAsync()` polls GPU dirty-rects every 50 ms and fires re-capture when the screen has been idle for 80 ms, saving 100–300 ms per step over a hard sleep. Falls back to `Thread.Sleep(400)` on DXGI failure (VMs, UAC prompts, exclusive full-screen).

**No-effect warning**
After each settle wait, `HasScreenChanged()` checks whether any dirty rectangles appeared since the action fired. If a click/drag action was executed but the screen did not change, a warning is injected into the next iteration's observation so the LLM can try a different approach.

**Repeat-action detection**
`ExtractActionFingerprint()` tracks the dominant action tag across iterations. Two identical consecutive actions → escalation warning steering toward a different tactic. Three identical → force-exit the loop to break infinite retries.

**Implicit DONE**
If the LLM responds with zero real action tags AND no terminal tag, it was a pure conversational answer (Q&A, explanation). Treated as implicit `[DONE]` — prevents the loop from re-asking the same question.

**Provider factory with fallback**
`Providers.CreateLlm()`, `CreateStt()`, `CreateTts()` select provider from config. Missing API key → automatic fallback (e.g. Groq → local Whisper, Sarvam → SAPI). Users can switch "brains" live from the tray panel. Five LLM providers are supported: OpenRouter, Gemini, Nvidia NIM, Nebius AI Studio, and any custom OpenAI-compatible endpoint.

**Threading**
The WPF Dispatcher (UI thread) owns all windows and overlay. The hotkey callback arrives on the UI thread via message pump. All heavy pipeline work (transcribe, LLM, actions) runs on background Tasks and marshals UI updates through `OnUi()`. No background thread touches a window directly.

**Conversation history**
`CompanionManager._history` stores `ChatMessage` list trimmed to `MaxHistoryExchanges * 2` (default 20 messages). Each exchange: user utterance + agent summary. Fresh screenshots are sent every iteration regardless of history.

**Single-instance enforcement**
Named mutex `"Clicky.Windows.SingleInstance.v1"` at startup — second launch exits silently.

**Background agent fleet (headless builders)**
For long/complex coding jobs ("build a react todo webapp") the foreground agent emits `[BG:task]` instead of clicking through it. `Core/Background/` runs a separate **headless** fleet built on the **Microsoft Agent Framework** (`Microsoft.Agents.AI`) over `Microsoft.Extensions.AI`: `BackgroundTaskManager` spawns a job in a sandboxed workspace (`Documents/ClickyWorkspace/<slug>-<id>`); `BackgroundOrchestrator` does **planner → parallel worker waves → assessor**, where each role is a `ChatClientAgent`. The planner returns a **structured** subtask plan (`WorkerPlan` typed JSON via `RunAsync<T>`, with a single-subtask fallback if a model lacks structured output). Each `WorkerAgent` is a `ChatClientAgent` that does real work by **calling structured tools** — `write_file`, `append_file`, `read_file`, `list_dir`, `run_shell`, `fetch_url`, `web_search` (defined in `WorkerTools.cs` via `AIFunctionFactory.Create`, wrapping the reused `Workspace`/`ShellRunner`/`WebTools`). The reason→act→observe loop is driven by MEAI's `FunctionInvokingChatClient` and bounded per run by `MaximumIterationsPerRequest` (mapped from `CLICKY_BG_MAX_STEPS`), so workers can't spin forever. `SkillLibrary` injects relevant `skills/*/SKILL.md` guidance into worker prompts. Risky shell commands are gated **inside** `run_shell` via `ShellRunner.IsRisky()` → the UI confirm dialog (`CompanionManager.ConfirmRiskyCommand`). Status is injected into the foreground prompt (`BuildCapabilities`) so Clicky can answer "how's it going?", and the final summary is spoken via TTS when the job finishes (`OnBackgroundTaskCompleted` → `FlushBackgroundAnnouncements`). Config: `CLICKY_WORKSPACE_DIR`, `CLICKY_BG_MAX_PARALLEL`, `CLICKY_BG_MAX_STEPS`, `CLICKY_BG_CONFIRM_RISKY`. All five brains (OpenRouter/Gemini/Nvidia/Nebius/custom) are reached for background work through one OpenAI-compatible `IChatClient` (`BackgroundLlm.Create`) — **requires a tool-calling-capable model** — never the single-threaded foreground `_llm`.

**Global Escape key**
`GlobalHotkey` hooks the Escape key. When pressed: cancels any in-flight pipeline, stops TTS, clears all drawings/highlights, and returns to idle. Provides a universal interrupt at any point during operation.

---

## Key Files

| File | Role |
|------|------|
| `src/Clicky/App.xaml.cs` | WPF entry point, lifecycle, global exception handlers |
| `src/Clicky/Core/CompanionManager.cs` | Top-level orchestrator; hotkey → pipeline coordinator + background fleet |
| `src/Clicky/Core/AgentLoop.cs` | ReAct loop; SoM, DXGI settle, no-effect warnings, repeat detection |
| `src/Clicky/Core/SystemPrompt.cs` | LLM persona + operating manual; rebuilt each iteration (SoM/grid-aware) |
| `src/Clicky/Core/AppConfig.cs` | `.env` parser, typed config accessors, provider resolution, runtime `Set()` |
| `src/Clicky/Core/Providers.cs` | Factory with fallback for LLM (5 providers), STT, TTS |
| `src/Clicky/Core/Settings.cs` | User preferences (selected brain, model per brain, onboarding) |
| `src/Clicky/Core/Log.cs` | File logger + in-memory ring buffer + panel feed |
| `src/Clicky/Core/Background/BackgroundTaskManager.cs` | Background job lifecycle, status reporting, TTS announcements |
| `src/Clicky/Core/Background/BackgroundOrchestrator.cs` | Planner → parallel worker waves → assessor orchestration |
| `src/Clicky/Core/Background/WorkerAgent.cs` | Headless MAF `ChatClientAgent` worker with structured file/shell/web tools |
| `src/Clicky/Core/Background/WorkerTools.cs` | `AIFunction` tool defs (write_file/run_shell/…) wrapping Workspace/ShellRunner/WebTools |
| `src/Clicky/Core/Background/BackgroundLlm.cs` | OpenAI-compatible `IChatClient` factory for the fleet (function-invoking, all 5 brains) |
| `src/Clicky/Core/Background/SkillLibrary.cs` | Loads `skills/*/SKILL.md` guidance into worker prompts |
| `src/Clicky/Core/Background/ShellRunner.cs` | Safe process execution with timeout for background workers |
| `src/Clicky/Core/Background/WebTools.cs` | Fetch/search for background workers |
| `src/Clicky/Core/Background/Workspace.cs` | Sandboxed directory management for background jobs |
| `src/Clicky/Core/SelectionManager.cs` | Point & Ask lasso lifecycle: hook events → live overlay → `UserSelection` |
| `src/Clicky/Core/GroundingContext.cs` | Wraps a `UserSelection`; crops it fresh per iteration into a `FocusedRegion` |
| `src/Clicky/Input/MouseHook.cs` | WH_MOUSE_LL hook, armed only during push-to-talk; swallows LMB drag |
| `src/Clicky/Vision/UserSelection.cs` | Circled region geometry + metadata (bounds, center, screen, DPI, relative position) |
| `src/Clicky/Vision/FocusedRegion.cs` | The cropped region JPEG + its grounding label/metadata builders |
| `src/Clicky/Vision/ScreenCapture.cs` | Multi-monitor capture + SoM badge drawing; `CaptureRegion` for Point & Ask crops |
| `src/Clicky/Vision/UiaScanner.cs` | Windows UI Automation tree walk → `UiaElement` records |
| `src/Clicky/Vision/DxgiChangeDetector.cs` | GPU dirty-rect polling for adaptive settle + change tracking |
| `src/Clicky/Vision/CoordinateMapper.cs` | Screenshot pixel → physical screen pixel (DPI-aware) |
| `src/Clicky/Llm/GeminiClient.cs` | Vision-capable Gemini streaming SSE client |
| `src/Clicky/Llm/OpenAiCompatibleClient.cs` | OpenRouter / Nvidia / Nebius / Custom streaming client |
| `src/Clicky/Actions/ActionRegistry.cs` | Action discovery, prompt building, dispatch |
| `src/Clicky/Actions/ClickIdActions.cs` | CLICKID, RCLICKID, DCLICKID, SCROLLID (SoM element-based) |
| `src/Clicky/Actions/MouseActions.cs` | CLICK, RCLICK, DCLICK, DRAG (coordinate-based) |
| `src/Clicky/Actions/InputActions.cs` | TYPE, KEY, SCROLL, WAIT |
| `src/Clicky/Actions/OpenActions.cs` | OPEN (50+ app aliases), OPENURL |
| `src/Clicky/Actions/DrawActions.cs` | LINE, ARROW, RECT, ELLIPSE, CURVE, NODE, CLEAR |
| `src/Clicky/Actions/BackgroundActions.cs` | BG (delegate to headless fleet) |
| `src/Clicky/Input/GlobalHotkey.cs` | WH_KEYBOARD_LL hook for Ctrl+Alt chord + Esc stop |
| `src/Clicky/Overlay/OverlayController.cs` | Virtual cursor, animations, per-monitor overlay windows |
| `src/Clicky/Tray/TrayIcon.cs` | System tray icon and context menu |
| `src/Clicky/Tray/PanelWindow.cs` | Dark-theme control panel (brain/model picker, custom config, debug logs) |

---

## All Registered Actions (30+)

Registered in `CompanionManager.BuildActions()`:

| # | Action Class | Tag(s) | Category |
|---|---|---|---|
| 1 | `ClickIdAction` | `[CLICKID:n]` | SoM element |
| 2 | `RightClickIdAction` | `[RCLICKID:n]` | SoM element |
| 3 | `DoubleClickIdAction` | `[DCLICKID:n]` | SoM element |
| 4 | `ScrollIdAction` | `[SCROLLID:n:dir:steps]` | SoM element |
| 5 | `ClickAction` | `[CLICK:x,y]` | Coordinate mouse |
| 6 | `RightClickAction` | `[RCLICK:x,y]` | Coordinate mouse |
| 7 | `DoubleClickAction` | `[DCLICK:x,y]` | Coordinate mouse |
| 8 | `DragAction` | `[DRAG:x1,y1,x2,y2]` | Coordinate mouse |
| 9 | `OpenAppAction` | `[OPEN:name]` | Apps & web |
| 10 | `OpenUrlAction` | `[OPENURL:url]` | Apps & web |
| 11 | `HighlightAction` | `[HIGHLIGHT:x,y,w,h]` | Overlay |
| 12 | `DrawLineAction` | `[DRAW:LINE:…]` | Drawing |
| 13 | `DrawArrowAction` | `[DRAW:ARROW:…]` | Drawing |
| 14 | `DrawRectAction` | `[DRAW:RECT:…]` | Drawing |
| 15 | `DrawEllipseAction` | `[DRAW:ELLIPSE:…]` | Drawing |
| 16 | `DrawCurveAction` | `[DRAW:CURVE:…]` | Drawing |
| 17 | `DrawNodeAction` | `[DRAW:NODE:cx,cy,r:label]` | Drawing |
| 18 | `ClearAction` | `[CLEAR]` | Drawing |
| 19 | `TypeAction` | `[TYPE:text]` | Keyboard |
| 20 | `KeyAction` | `[KEY:combo]` | Keyboard |
| 21 | `ScrollAction` | `[SCROLL:x,y:dir:n]` | Keyboard |
| 22 | `WaitAction` | `[WAIT:ms]` | Timing |
| 23 | `PointAction` | `[POINT:x,y:label]` | Pointing |
| 24 | `DelegateAction` | `[BG:task]` | Background |
| 25 | `DoneAction` | `[DONE:summary]` | Loop control |
| 26 | `AskAction` | `[ASK:question]` | Loop control |
| 27 | `StuckAction` | `[STUCK:reason]` | Loop control |

---

## Adding a New Action

1. Create a class in `src/Clicky/Actions/` implementing `IAction`
2. Set `Name` (display), `PromptSpec` (what the LLM is told), `Pattern` (regex to match response text)
3. Implement `ExecuteAsync(ActionContext ctx)` — `ctx` provides overlay, input synth, screen capture, config
4. Register it in `CompanionManager.BuildActions()` (wherever other actions are registered)

The system prompt section listing available actions is auto-generated from all registered `IAction.PromptSpec` values.

---

## NuGet Dependencies

| Package | Version | Purpose |
|---|---|---|
| NAudio | 2.3.0 | WASAPI microphone capture (16 kHz PCM16) |
| System.Speech | 10.0.9 | Windows SAPI offline TTS |
| Whisper.net | 1.9.1 | Local offline speech-to-text (Whisper GGML) |
| Whisper.net.Runtime | 1.9.1 | Native runtime for Whisper.net |
| Vortice.DXGI | 3.8.3 | Desktop Duplication API (dirty-rect settle) |
| Vortice.Direct3D11 | 3.8.3 | D3D11 device for DXGI duplication |
| Microsoft.Agents.AI | 1.11.0 | Agent Framework — background fleet agents + structured output |
| Microsoft.Extensions.AI.OpenAI | 10.7.0 | OpenAI-compatible `IChatClient` + function invocation for background workers |
