# Clicky for Windows (native)

A native Windows port of **Hey Clicky** — an always-on AI desktop companion that
lives next to your cursor, listens when you hold **Ctrl + Alt**, sees your screen,
talks back, and autonomously clicks, types, drags, draws, opens apps, and builds
entire projects in the background.

Built with **C# / .NET 10 / WPF**. Tray-only, starts with Windows, no console.

## Features

### Core Pipeline
- **Push-to-talk** — hold **Ctrl+Alt**, speak, release. Audio captured via WASAPI (16 kHz PCM16).
- **Speech-to-text** — Groq cloud (default, `whisper-large-v3-turbo`) or local offline Whisper.net.
- **Vision** — multi-monitor screenshot capture (JPEG, downscaled) with DPI-aware coordinate mapping.
- **ReAct agent loop** — Reason → Act → Observe, up to 16 iterations per task.
- **Streaming TTS** — sentence-chunked: speaking starts _before_ LLM generation finishes.
- **Global Escape** — press **Esc** at any time to cancel the pipeline, silence TTS, clear drawings, and go idle.

### Set-of-Mark (SoM) Element Grounding
- Windows UI Automation (UIA) scans the foreground window and collects up to 80 interactable elements.
- Numbered yellow badges `[1]` `[2]` `[3]` … are drawn directly on screenshots.
- A text manifest (`[N] ControlType "Name"`) accompanies every observation.
- The LLM clicks by element ID (`[CLICKID:3]`) instead of guessing pixel coordinates — near-perfect accuracy.
- When UIA finds no elements (games, canvases, UAC prompts), falls back to the coordinate grid seamlessly.

### DXGI Adaptive Settle Detection
- Uses the GPU's dirty-rectangle stream (Desktop Duplication API) to detect when the screen has finished rendering.
- Re-captures the moment the screen has been idle for 80 ms — saving 100–300 ms per step vs. a hard 400 ms sleep.
- Falls back to `Thread.Sleep(400)` on DXGI failure (VMs, elevated windows, full-screen exclusive).

### No-Effect Warning & Repeat Detection
- If a click/drag produced no visible screen change (DXGI dirty rects empty), a warning is injected into the next turn so the LLM can recover.
- If the exact same action fires twice in a row, an escalation warning steers toward a different tactic.
- Three identical consecutive actions force-exit the loop to break infinite retries.

### Background Agent Fleet (Headless Builders)
- For large building/coding jobs, the foreground agent emits `[BG:task]` to delegate work.
- `BackgroundOrchestrator` runs **planner → parallel worker waves → assessor** headlessly in a sandboxed workspace (`Documents/ClickyWorkspace/<slug>-<id>`).
- Workers use file/shell/web tool tags (`[WRITE]`, `[RUN]`, `[FETCH]`, `[SEARCH]`, `[FINISH]`).
- `SkillLibrary` injects relevant skill guidance from `skills/*/SKILL.md` into worker prompts.
- Risky shell commands are gated through a UI confirm dialog.
- Status is injected into the foreground prompt so Clicky can answer "how's it going?".
- The final summary is spoken via TTS when the job finishes.

### 5 LLM Providers (Switchable Live)
| Provider | Type | Default Model |
|---|---|---|
| **OpenRouter** | OpenAI-compatible | `google/gemini-2.0-flash-001` |
| **Gemini** | Native Gemini SSE | `gemini-2.0-flash` |
| **Nvidia NIM** | OpenAI-compatible | `moonshotai/kimi-k2.6` |
| **Nebius AI Studio** | OpenAI-compatible | configurable |
| **Custom** | Any OpenAI-compatible endpoint | configurable |

Each provider falls back gracefully if its key is missing. Brain and model are switchable live from the panel.

### 30+ Action Tags
| Category | Tags |
|---|---|
| **Element-based (SoM)** | `[CLICKID:n]` `[RCLICKID:n]` `[DCLICKID:n]` `[SCROLLID:n:dir:steps]` |
| **Coordinate-based** | `[CLICK:x,y]` `[RCLICK:x,y]` `[DCLICK:x,y]` `[DRAG:x1,y1,x2,y2]` `[SCROLL:x,y:dir:n]` |
| **Keyboard** | `[TYPE:text]` `[KEY:combo]` |
| **Apps & Web** | `[OPEN:name]` `[OPENURL:url]` |
| **Timing** | `[WAIT:ms]` |
| **Drawing** | `[DRAW:LINE:…]` `[DRAW:ARROW:…]` `[DRAW:RECT:…]` `[DRAW:ELLIPSE:…]` `[DRAW:CURVE:…]` `[DRAW:NODE:cx,cy,r:label]` |
| **Annotation** | `[POINT:x,y:label]` `[HIGHLIGHT:x,y,w,h]` `[CLEAR]` |
| **Background** | `[BG:task description]` |
| **Loop control** | `[DONE:summary]` `[ASK:question]` `[STUCK:reason]` |

### Control Panel (Dark Theme)
- Status indicator with animated dot
- **Brain picker** — pill buttons for all providers with valid API keys
- **Model picker** — dropdown with suggested models per provider
- **Custom provider section** — configure endpoint URL, model, and API key live
- **Start with Windows** toggle
- **Collapsible debug log** — real-time console-style log viewer
- **Quit** option

### Overlay System
- Per-monitor transparent click-through WPF windows
- Animated tutor triangle cursor (follow, waveform, spinner, bezier fly-to-element)
- Speech bubble messages
- Drawing canvas with auto-fade animations
- Virtual cursor pinning during action execution (free-flowing during thinking)

## Prerequisites
- Windows 10/11
- **.NET 10 SDK** (`C:\Program Files\dotnet\sdk\10.x`)

## Build & Run
```sh
# from the clicky-win/ folder
dotnet build -c Debug
dotnet run --project src/Clicky/Clicky.csproj
# or double-click src/Clicky/bin/Debug/net10.0-windows/Clicky.exe
```
No window opens — look for the **blue triangle** in the system tray.
Left-click it (or right-click → Open Panel) for the control panel.

## Configuration
Copy `.env.example` → `.env` and fill in the keys for the providers you use.

```env
# Brain (LLM) — pick one or more (switchable live in the panel)
LLM_PROVIDER=openrouter           # startup default: openrouter|gemini|custom|nvidia|nebius
OPENROUTER_API_KEY=sk-...
GEMINI_API_KEY=AIz...
NVIDIA_API_KEY=nvapi-...
NEBIUS_API_KEY=...
API_KEY_FROM_CUSTOM_PROVIDER=...
CUSTOM_PROVIDER_BASE_URL=https://...
CUSTOM_PROVIDER_MODEL=model-name

# Speech-to-text
STT_PROVIDER=groq                 # groq (cloud) | whisper (local offline)
GROQ_API_KEY=gsk_...

# Text-to-speech
TTS_PROVIDER=sarvam               # sarvam (neural) | sapi (offline Windows voices)
SARVAM_API_KEY=...

# Conversation
MAX_HISTORY_EXCHANGES=10

# Background agents
CLICKY_WORKSPACE_DIR=...          # default: Documents\ClickyWorkspace
CLICKY_BG_MAX_PARALLEL=3          # max concurrent workers per wave
CLICKY_BG_MAX_STEPS=24            # max steps per worker
CLICKY_BG_CONFIRM_RISKY=true      # confirm risky shell commands
```

## How to Use
1. **Hold Ctrl + Alt**, speak, release. (Push-to-talk.)
2. First utterance with local Whisper downloads the model (~140 MB); after that it's instant + offline.
3. Clicky transcribes, looks at your screen(s), replies out loud, and performs actions autonomously.
4. **Press Esc** anytime to cancel and go idle.

## Architecture
```
src/Clicky/
  App.xaml(.cs)        entry, single-instance, tray, lifecycle
  Core/
    CompanionManager   orchestrator + voice state machine + background fleet
    AgentLoop          ReAct loop with SoM, DXGI settle, no-effect warnings, repeat detection
    SystemPrompt       LLM persona + operating manual (rebuilt per iteration)
    AppConfig          .env parser, typed config, provider resolution
    Settings           user preferences (selected brain, model, onboarding)
    Log                file + in-memory ring buffer + panel feed
    Providers          factory with fallback for LLM, STT, TTS
    VoiceState         state enum (Idle, Listening, Processing, Responding)
    Background/
      BackgroundTaskManager   job lifecycle, status reporting, TTS announcements
      BackgroundOrchestrator  planner → parallel workers → assessor
      WorkerAgent             headless ReAct with file/shell/web tool tags
      Workspace               sandboxed directory management
      ShellRunner              safe process execution with timeout
      WebTools                 fetch/search for background workers
      SkillLibrary             loads skills/*/SKILL.md into worker prompts
      BackgroundTask           state record (id, status, summary, workspace)
  Input/
    GlobalHotkey       WH_KEYBOARD_LL hook for Ctrl+Alt chord + Esc stop
    InputSynth         SendInput: clicks, drags, scrolls, typing, key combos
  Audio/
    AudioCapture       NAudio WASAPI microphone, 16 kHz PCM16
    Wav                PCM → WAV byte array builder
    Stt/
      ITranscriber     interface
      GroqTranscriber  cloud Whisper via Groq API
      WhisperTranscriber  local offline via Whisper.net
    Tts/
      ITextToSpeech    interface
      SapiTts          offline Windows SAPI voices
      SarvamTts        neural cloud TTS via Sarvam API
      TtsChunker       sentence-boundary streaming (speaks mid-generation)
  Vision/
    ScreenCapture      multi-monitor JPEG + SoM badge drawing
    UiaScanner         Windows UI Automation tree walk → element records
    UiaElement         record: id, type, name, bounds
    CoordinateMapper   screenshot pixel → physical screen pixel (DPI-aware)
    DxgiChangeDetector GPU dirty-rect polling for adaptive settle + change tracking
  Llm/
    ILlmClient         interface (StreamChatAsync)
    GeminiClient       native Gemini streaming SSE with vision
    OpenAiCompatibleClient  OpenRouter / Nvidia / Nebius / Custom streaming
    LlmTypes           ChatMessage, LlmImage records
    PointingParser      extract [POINT:…] from responses
  Actions/
    IAction            interface: Name, PromptSpec, Pattern, ExecuteAsync
    ActionRegistry     discovery, prompt building, regex dispatch
    ActionContext      shared context (screens, overlay, element map, background)
    ClickIdActions     CLICKID, RCLICKID, DCLICKID, SCROLLID (SoM)
    MouseActions       CLICK, RCLICK, DCLICK, DRAG (coordinate)
    InputActions       TYPE, KEY, SCROLL, WAIT
    OpenActions        OPEN (50+ app aliases), OPENURL
    DrawActions        LINE, ARROW, RECT, ELLIPSE, CURVE, NODE, CLEAR
    HighlightAction    translucent highlight box
    PointAction        fly-to overlay animation
    BackgroundActions  BG (delegate to headless fleet)
    AgentActions       DONE, ASK, STUCK (loop control no-ops)
  Overlay/
    OverlayWindow      per-monitor transparent click-through WPF window
    OverlayController  virtual cursor, animations, draw commands
    NativeOverlay      Win32 interop for window styles
  Tray/
    TrayIcon           system tray icon + context menu
    PanelWindow        dark-theme control panel (brain/model picker, logs, custom config)
  Startup/
    AutoStart          HKCU Run key for start-with-Windows
```

## Adding a New Ability
1. Create a class in `src/Clicky/Actions/` implementing `IAction`
2. Set `Name` (display), `PromptSpec` (what the LLM is told), `Pattern` (regex)
3. Implement `ExecuteAsync(Match, ActionContext)`
4. Register it in `CompanionManager.BuildActions()` with `.Register(new YourAction())`

The system prompt section listing available actions is auto-generated from all registered `IAction.PromptSpec` values.

## Dependencies
| Package | Version | Purpose |
|---|---|---|
| NAudio | 2.3.0 | WASAPI microphone capture |
| System.Speech | 10.0.9 | Windows SAPI TTS |
| Whisper.net | 1.9.1 | Local offline speech-to-text |
| Whisper.net.Runtime | 1.9.1 | Whisper native runtime |
| Vortice.DXGI | 3.8.3 | Desktop Duplication API |
| Vortice.Direct3D11 | 3.8.3 | GPU dirty-rect detection |
