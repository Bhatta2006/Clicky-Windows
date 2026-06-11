# Clicky Windows

Windows port of [Clicky](https://github.com/farzaa/clicky) — an AI companion that lives next to your cursor, sees your screen, listens to your voice, and points at UI elements.

---

## Quick Start

### 1. Prerequisites

- **Python 3.10+** (check "Add Python to PATH" during install)
- **Node.js 18+** (only if you choose to deploy the Cloudflare Worker proxy)
- **Run as Administrator** (required for capturing global keyboard hotkeys system-wide)

### 2. Configure Gemini API

Open `config.py` and set your API connection. You have two options:

- **Option A (Direct - Recommended)**: Paste your Gemini API key directly:
  ```python
  GEMINI_API_KEY = "your-api-key-here"
  WORKER_BASE_URL = None
  ```
- **Option B (Cloudflare Worker)**: Set up the worker in `clicky/worker/` and deploy it:
  ```bat
  cd ..\clicky\worker
  npm install
  npx wrangler login
  npx wrangler secret put GEMINI_API_KEY
  npx wrangler deploy
  ```
  Then paste the deployed URL into `config.py`:
  ```python
  WORKER_BASE_URL = "https://clicky-proxy.yourname.workers.dev"
  ```

### 3. Install Python dependencies

Make sure your virtual environment is active, then install the dependencies:

```bat
cd clicky-windows
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

*Note: All local model downloads (like Whisper) are stored on the E: drive under `E:\MacroHard\Clicky Windows\models\` to preserve C: drive space.*

### 4. Run

```bat
.venv\Scripts\activate
python main.py
```

> Must be run as **Administrator** for the global hotkey to capture the Ctrl key press system-wide.

---

## Usage

- Clicky appears in the **Windows system tray** (bottom-right notification area).
- **Right-click** the tray icon → **Open Clicky** to see the control panel.
- **Triple-press Ctrl** to activate Clicky.
- **Hold Ctrl** down to speak, and release it to send your query.
- Clicky will process your speech locally with `faster-whisper`, call Gemini, display the response, and read it back using `edge-tts`.
- The blue cursor overlay appears and flies to UI elements Gemini references.


---

## Project Structure

| File | Replaces (Mac) | Purpose |
|---|---|---|
| `main.py` | `leanring_buddyApp.swift` | Entry point |
| `companion_manager.py` | `CompanionManager.swift` | Central state machine |
| `system_tray.py` | `MenuBarPanelManager.swift` | System tray icon |
| `panel_window.py` | `CompanionPanelView.swift` | Control panel UI |
| `overlay_window.py` | `OverlayWindow.swift` | Transparent cursor overlay |
| `hotkey_monitor.py` | `GlobalPushToTalkShortcutMonitor.swift` | Global Ctrl+Alt hotkey |
| `dictation_manager.py` | `BuddyDictationManager.swift` | Microphone capture |
| `assemblyai_provider.py` | `AssemblyAIStreamingTranscriptionProvider.swift` | Real-time transcription |
| `screen_capture.py` | `CompanionScreenCaptureUtility.swift` | Multi-monitor screenshots |
| `claude_api.py` | `ClaudeAPI.swift` | Claude SSE streaming + POINT tag parsing |
| `elevenlabs_client.py` | `ElevenLabsTTSClient.swift` | Text-to-speech playback |
| `config.py` | `AppBundleConfiguration.swift` | Centralised configuration |

---

## What's Unchanged vs. Mac

| Component | Status |
|---|---|
| Cloudflare Worker | ✅ Identical |
| Claude API calls | ✅ Identical |
| AssemblyAI WebSocket protocol | ✅ Identical |
| ElevenLabs TTS | ✅ Identical |
| `[POINT:x,y:label:screenN]` parsing | ✅ Identical |
| Bezier arc flight maths | ✅ Identical |
| System prompt | ✅ Identical |
| Conversation history management | ✅ Identical |

---

## Running for Free (No API Costs)

By default, the voice parts are already 100% free and local:
- **STT**: `faster-whisper` runs locally on your machine.
- **TTS**: `edge-tts` calls Microsoft's online Edge translation service without any API keys or subscriptions.

The only external API used is **Google Gemini Flash 2.0** for vision and chat reasoning. Gemini offers a very generous free tier (see Google AI Studio for details).

