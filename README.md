# Clicky for Windows (native)

A native Windows port of **Hey Clicky** — an always-on AI desktop companion that
lives next to your cursor, listens when you hold **Ctrl + Alt**, sees your screen,
talks back, and can point, click, drag, draw, highlight, and open apps.

Built with **C# / .NET 10 / WPF**. Tray-only, starts with Windows, no console.

## Status — all phases complete ✅
- **P0** Persistent tray app, single-instance, autostart, `.env` config
- **P1** Ctrl+Alt push-to-talk → WASAPI capture → local Whisper STT → Gemini (streaming, vision) → TTS
- **P2** Per-monitor transparent/click-through overlay + tutor triangle cursor (follow, waveform, spinner, bezier fly-to-element, speech bubble)
- **P3** Extensible action system: click / right-click / double-click / drag (SendInput), open app, open URL/tab, highlight
- **P4** Drawing: lines, arrows, rectangles, ellipses, smooth curves, clear
- **P5** Control panel (dark Hey-Clicky theme), onboarding welcome bubble, model picker, start-with-Windows toggle

## Prerequisites
- Windows 10/11
- **.NET 10 SDK** (`C:\Program Files\dotnet\sdk\10.x`)

## Build & run
```sh
# from the clicky-win/ folder
dotnet build -c Debug
dotnet run --project src/Clicky/Clicky.csproj
# or double-click src/Clicky/bin/Debug/net10.0-windows/Clicky.exe
```
No window opens — look for the **blue triangle** in the system tray.
Left-click it (or right-click → Open Panel) for the control panel.

## Providers (configurable in `.env` + the panel)
- **Brain (LLM):** `LLM_PROVIDER` = `openrouter` (default) | `gemini` | `custom`.
  Pickable live in the panel — it lists every brain that has an API key.
  OpenRouter default model is a fast vision model (`google/gemini-2.0-flash-001`).
- **STT:** `STT_PROVIDER` = `groq` (default, `whisper-large-v3-turbo`) | `whisper` (local, offline).
- **TTS:** `TTS_PROVIDER` = `sarvam` (default, neural) | `sapi` (offline Windows voices).

Each provider falls back gracefully if its key is missing. Built for **minimum
latency**: pooled HTTP/2 clients, streaming LLM tokens, sentence-chunked TTS that
starts speaking before generation finishes, and screen capture run **in parallel**
with transcription.

## Configuration
Copy `.env.example` → `.env` and fill in the keys for the providers you use. Local
Whisper (only if selected) downloads its ggml model once into `WHISPER_MODEL_DIR`.

## How to use
1. **Hold Ctrl + Alt**, speak, release. (Push-to-talk, like Hey Clicky's Ctrl+Option.)
2. First utterance downloads the Whisper model (~140 MB); after that it's instant + offline.
3. Clicky transcribes locally, looks at your screen(s), replies out loud, and — when useful —
   flies the triangle to point, or performs an action.

## What the model can do (action tags it emits; never spoken)
| Tag | Effect |
|---|---|
| `[POINT:x,y:label]` | fly the tutor cursor to a UI element + speech bubble |
| `[CLICK/RCLICK/DCLICK:x,y]` | left / right / double click |
| `[DRAG:x1,y1,x2,y2]` | drag |
| `[OPEN:name]` | open an app (notepad, calc, chrome…) |
| `[OPENURL:url]` | open a website / new browser tab |
| `[HIGHLIGHT:x,y,w,h]` | translucent highlight box |
| `[DRAW:LINE/ARROW/RECT/ELLIPSE/CURVE:…]` | draw annotations |
| `[CLEAR]` | erase drawings/highlights |

Coordinates are pixels in the screenshot Clicky was shown; they're mapped to the
right monitor and DPI automatically.

## Architecture (extensible by design)
```
src/Clicky/
  App.xaml(.cs)        entry, single-instance, tray, lifecycle
  Core/                CompanionManager (orchestrator + voice state machine),
                       AppConfig, Settings, SystemPrompt, Log, VoiceState
  Input/               GlobalHotkey (WH_KEYBOARD_LL Ctrl+Alt), InputSynth (SendInput)
  Audio/               AudioCapture (NAudio WASAPI), Wav,
                       Stt/ (Whisper.net), Tts/ (SAPI + TtsChunker)
  Vision/              ScreenCapture (multi-monitor), CoordinateMapper
  Llm/                 GeminiClient (streaming SSE), PointingParser, types
  Actions/             IAction + ActionRegistry + Click/Drag/Open/Highlight/Draw/Clear
  Overlay/             OverlayWindow (per-monitor, transparent, click-through),
                       OverlayController (follow, bezier flight, draw), NativeOverlay (Win32)
  Tray/                TrayIcon, PanelWindow
  Startup/             AutoStart (HKCU Run key)
```
**To add a new ability:** implement `IAction` (one class) and add one `.Register(...)`
line in `CompanionManager.BuildActions()`. Its tag spec is auto-added to the prompt.

## Notes / future upgrades
- **TTS** uses offline Windows SAPI voices (zero-config). Swap in Edge-TTS / Sarvam /
  ElevenLabs by implementing `ITextToSpeech` — the rest of the pipeline is unchanged.
- The hotkey is a global low-level hook; to drive UI in *elevated* windows, run Clicky elevated.
