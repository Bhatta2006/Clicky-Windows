# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Project Is

**Clicky for Windows** — a native C# tray application that acts as an always-on AI companion. It:
- Listens when the user holds **Ctrl+Alt** (push-to-talk)
- Takes multi-monitor screenshots and scans UI elements via Windows UI Automation
- Runs a **ReAct loop** (Reason → Act → Observe) using a vision-capable LLM
- Speaks responses via TTS and performs actions (clicks, keyboard input, drawing) autonomously

**Stack:** C# / .NET 10 / WPF, NAudio, Whisper.net, Vortice (DXGI/D3D11), Windows UI Automation

**Current branch:** `Well-built-but-not-working-as-expected` — active development, known issues.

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
GROQ_API_KEY=gsk_...
SARVAM_API_KEY=...
TTS_PROVIDER=sarvam|sapi          # sapi = offline Windows TTS
STT_PROVIDER=groq|whisper         # whisper = local offline Whisper.net
MAX_HISTORY_EXCHANGES=10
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
               │     ├── ILlmClient   ← Gemini / OpenRouter / OpenAI-compat (streaming SSE)
               │     ├── ActionRegistry + IAction  ← 30+ actions dispatched by text order
               │     ├── ITextToSpeech ← SAPI or Sarvam (sentence-chunked streaming)
               │     └── DxgiChangeDetector ← GPU dirty-rect settle detection
               └── OverlayController   ← per-monitor transparent WPF windows, virtual cursor
```

**Per-interaction pipeline (parallel):**
1. Transcribe audio (Groq or Whisper.net)
2. Capture all monitors (JPEG, downscaled)
3. Pre-scan UIA → numbered yellow badges on screenshot

**Agent loop per iteration:**
1. Build system prompt (persona + action specs + SoM guide if badges visible)
2. Stream response from LLM (with images)
3. Chunk to TTS — speaking starts before generation ends
4. Wait for TTS idle, then parse and execute action tags
5. DXGI settle-wait (GPU dirty-rect idle for 80 ms, fallback 400 ms hard sleep)
6. If no screen change detected after action → inject no-effect warning into next observation
7. Re-scan UIA, re-capture, loop until `[DONE]` / `[ASK]` / `[STUCK]` / iteration limit

### Key Architectural Patterns

**Set-of-Mark (SoM) element grounding**
`UiaScanner.Scan()` walks the foreground window's accessibility tree (~80 elements). `ScreenCapture.CaptureAll(elements)` draws numbered yellow badges on the screenshot. `BuildManifest()` produces a text list like `[3] Button "OK"`. The LLM emits `[CLICKID:3]` instead of coordinate guesses. Coordinate grid fallback is used when no UIA elements are available (games, canvas apps).

**Extensible action system**
Every ability is an `IAction` implementation with: `Name`, `PromptSpec` (injected into system prompt), `Pattern` (regex), and `ExecuteAsync(ActionContext)`. `ActionRegistry` discovers all registered actions, builds the system prompt section, and dispatches from parsed response text in appearance order. Adding a new capability = one `IAction` class + one `.Register()` call.

**Streaming TTS**
`TtsChunker` buffers LLM token deltas and fires a sentence to TTS the moment punctuation is detected. This keeps perceived latency low — speaking starts mid-generation. The agent loop waits for TTS to go idle before executing any actions to avoid races.

**Adaptive DXGI settle detection**
`DxgiChangeDetector.WaitForSettleAsync()` polls GPU dirty-rects every 50 ms and fires re-capture when the screen has been idle for 80 ms, saving 100–300 ms per step over a hard sleep. Falls back to `Thread.Sleep(400)` on DXGI failure (VMs, UAC prompts, exclusive full-screen).

**Provider factory with fallback**
`Providers.CreateLlm()`, `CreateStt()`, `CreateTts()` select provider from config. Missing API key → automatic fallback (e.g. Groq → local Whisper, Sarvam → SAPI). Users can switch "brains" live from the tray panel.

**Threading**
The WPF Dispatcher (UI thread) owns all windows and overlay. The hotkey callback arrives on the UI thread via message pump. All heavy pipeline work (transcribe, LLM, actions) runs on background Tasks and marshals UI updates through `OnUi()`. No background thread touches a window directly.

**Conversation history**
`CompanionManager._history` stores `ChatMessage` list trimmed to `MaxHistoryExchanges * 2` (default 20 messages). Each exchange: user utterance + agent summary. Fresh screenshots are sent every iteration regardless of history.

**Single-instance enforcement**
Named mutex `"Clicky.Windows.SingleInstance.v1"` at startup — second launch exits silently.

**Background agent fleet (headless builders)**
For long/complex coding jobs ("build a react todo webapp") the foreground agent emits `[BG:task]` instead of clicking through it. `Core/Background/` runs a separate **headless** ReAct system: `BackgroundTaskManager` spawns a job in a sandboxed workspace (`Documents/ClickyWorkspace/<slug>-<id>`); `BackgroundOrchestrator` does **planner → parallel worker waves → assessor**; each `WorkerAgent` loops with file/shell/web **tool tags** (`[WRITE]`, `[RUN]`, `[FETCH]`, `[SEARCH]`, `[FINISH]`) rather than screen actions. `SkillLibrary` injects relevant `skills/*/SKILL.md` guidance into worker prompts. Risky shell commands are gated through a UI confirm dialog (`CompanionManager.ConfirmRiskyCommand`). Status is injected into the foreground prompt (`BuildCapabilities`) so Clicky can answer "how's it going?", and the final summary is spoken via TTS when the job finishes (`OnBackgroundTaskCompleted` → `FlushBackgroundAnnouncements`). Config: `CLICKY_WORKSPACE_DIR`, `CLICKY_BG_MAX_PARALLEL`, `CLICKY_BG_MAX_STEPS`, `CLICKY_BG_CONFIRM_RISKY`. Workers use their own LLM clients (`MakeBackgroundLlm`) — never the single-threaded foreground `_llm`.

---

## Key Files

| File | Role |
|------|------|
| `src/Clicky/App.xaml.cs` | WPF entry point, lifecycle, global exception handlers |
| `src/Clicky/Core/CompanionManager.cs` | Top-level orchestrator; hotkey → pipeline coordinator |
| `src/Clicky/Core/AgentLoop.cs` | ReAct loop; all multi-step task logic lives here |
| `src/Clicky/Core/SystemPrompt.cs` | LLM persona + operating manual; rebuilt each iteration |
| `src/Clicky/Core/AppConfig.cs` | `.env` parser, typed config accessors, provider resolution |
| `src/Clicky/Vision/ScreenCapture.cs` | Multi-monitor capture + SoM badge drawing |
| `src/Clicky/Vision/UiaScanner.cs` | Windows UI Automation tree walk → `UiaElement` records |
| `src/Clicky/Vision/DxgiChangeDetector.cs` | GPU dirty-rect polling for adaptive settle |
| `src/Clicky/Llm/GeminiClient.cs` | Vision-capable Gemini streaming SSE client |
| `src/Clicky/Llm/OpenAiCompatibleClient.cs` | OpenRouter / OpenAI / Nebius streaming client |
| `src/Clicky/Actions/ActionRegistry.cs` | Action discovery, prompt building, dispatch |
| `src/Clicky/Input/GlobalHotkey.cs` | WH_KEYBOARD_LL hook for Ctrl+Alt chord |
| `src/Clicky/Overlay/OverlayController.cs` | Virtual cursor, animations, per-monitor overlay windows |
| `src/Clicky/Tray/TrayIcon.cs` | System tray icon and control panel |

---

## Adding a New Action

1. Create a class in `src/Clicky/Actions/` implementing `IAction`
2. Set `Name` (display), `PromptSpec` (what the LLM is told), `Pattern` (regex to match response text)
3. Implement `ExecuteAsync(ActionContext ctx)` — `ctx` provides overlay, input synth, screen capture, config
4. Register it in `ActionRegistry` (wherever other actions are registered)

The system prompt section listing available actions is auto-generated from all registered `IAction.PromptSpec` values.
