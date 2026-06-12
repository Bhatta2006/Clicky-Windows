# <p align="center"><img src="assets/clicky_hero.png" alt="Clicky Windows Hero" width="600"/></p>

# <p align="center">✨ Clicky Windows ✨</p>
<p align="center">
  <strong>The AI Cursor Companion that Sees, Listens, and Points on Windows</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10+-blue?style=for-the-badge&logo=python&logoColor=white" alt="Python Version"/>
  <img src="https://img.shields.io/badge/OS-Windows-0078D4?style=for-the-badge&logo=windows&logoColor=white" alt="OS Windows"/>
  <img src="https://img.shields.io/badge/Model-Gemini%202.0%20Flash-F4B400?style=for-the-badge&logo=googlegemini&logoColor=white" alt="Gemini model"/>
  <img src="https://img.shields.io/badge/License-MIT-green?style=for-the-badge" alt="License MIT"/>
</p>

---

**Clicky Windows** is the Windows companion port of the original macOS [Clicky](https://github.com/farzaa/clicky). It lives directly next to your cursor, tracks your active screen, processes your voice input, and interacts visually by flying and pointing at UI elements on your monitor using smooth parabolic Bezier flight paths.

With local Speech-to-Text (STT) and Text-to-Speech (TTS), Clicky responds instantly and dramatically reduces API costs while delivering a highly interactive, futuristic user experience.

---

## 🌟 Key Features

*   🎯 **Parabolic Cursor Flight**: Custom Bezier-curve animations guide Clicky's glowing pointer directly to coordinates referenced by Gemini.
*   🎙️ **Always-Listening Pre-Record Buffer**: Captures the words spoken just *before* you press the hotkey, preventing audio clipping.
*   🖥️ **Multi-Monitor Vision**: Captures screenshots of all connected displays and maps normalized `(1000, 1000)` coordinates correctly across monitors.
*   ⚡ **Local & Cost-Free Audio Pipeline**:
    *   **STT**: Local transcription via `faster-whisper` (utilizes GPU/CPU efficiently).
    *   **TTS**: Sarvam AI Text-to-Speech integration for high-quality, ultra-fast Indian voice synthesis.
*   🤖 **Gemini Flash 2.0 Integration**: Blazing fast multimodal vision and chat response.
*   📥 **System Tray Companion**: A minimalist blue icon in the notification area with settings for automatic launch at system boot.

---

## 🛠️ Architecture

Clicky Windows replaces the Apple-exclusive macOS APIs with robust, cross-platform Python libraries:

```
┌─────────────────────────────────────────────────────────┐
│                  Windows System Tray App                │
│              (Python + pystray + tkinter)               │
├─────────────────────────────────────────────────────────┤
│  Global Hotkey (Triple-Ctrl) ←  keyboard / ctypes       │
│  Microphone Capture        ←  sounddevice / numpy       │
│  Screen Capture            ←  mss (multi-monitor)       │
│  Floating Overlay Window   ←  tkinter Toplevel (topmost)│
│  Audio Playback (TTS)      ←  Sarvam TTS / pygame.mixer │
├─────────────────────────────────────────────────────────┤
│                     Gemini API Proxy                    │
│      Proxies /chat requests to Google Gemini Flash      │
└─────────────────────────────────────────────────────────┘
```

---

## 🚀 Quick Start

### 1. Prerequisites
- **Python 3.10+** (ensure you check **"Add Python to PATH"** during installation).
- **Run as Administrator** (required to hook the global keyboard hotkeys system-wide).

### 2. Install Python Dependencies
Set up your virtual environment and install the required libraries:

```bat
cd clicky-windows
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

> 💡 *Note: Whisper models and other local downloads are saved in the `models/` directory in the parent workspace to preserve primary drive space.*

### 3. Configure API Connection
Create a `.env` file in the `clicky-windows/` folder:

```ini
GEMINI_API_KEY=your_gemini_api_key_here
SARVAM_API_KEY=your_sarvam_api_key_here
# Optional Cloudflare Worker Proxy URL:
# WORKER_BASE_URL=https://clicky-proxy.yourname.workers.dev
```

---

## 🎮 How to Use

1.  **Launch the App**: Run `python main.py` in an **Administrator** command prompt.
2.  **System Tray**: Look for the blue circle icon in the Windows taskbar system tray. Right-click to show settings, toggle **Start at Boot**, or quit the application.
3.  **Activate Clicky**: **Hold Ctrl** down to record, and **release it** to send your query.
4.  **Speech & Vision**: While holding the hotkey, speak your prompt. Clicky grabs a screenshot of your screens, transcribes your speech, streams it to Gemini, and plays the response out loud.
5.  **Watch the Cursor**: If Gemini references an element on your screen, watch the overlay cursor fly gracefully to point to it!

---

## 📂 Project Structure

*   [main.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/main.py): Entry point setting up Tkinter mainloop and thread orchestration.
*   `core/`: Core state logic and controllers.
    *   [companion_manager.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/core/companion_manager.py): Central companion manager coordinating state transitions.
    *   [dictation_manager.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/core/dictation_manager.py): Microphone sounddevice recording loop with a rolling 500ms pre-record buffer.
    *   [hotkey_monitor.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/core/hotkey_monitor.py): Global hotkey hook manager.
    *   [screen_capture.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/core/screen_capture.py): Multi-monitor screenshot utility.
*   `ui/`: User interface and visual layers.
    *   [system_tray.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/ui/system_tray.py): Tray icon menu and Windows startup registration.
    *   [overlay_window.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/ui/overlay_window.py): Click-through Tkinter overlay window canvas.
    *   [panel_window.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/ui/panel_window.py): Control panel UI settings.
    *   [floating_mic.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/ui/floating_mic.py): The floating companion mic overlay.
*   `providers/`: Model API clients and translation backends.
    *   [gemini_api.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/providers/gemini_api.py): Google Gemini Flash 2.0 streaming vision API client.
    *   [whisper_provider.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/providers/whisper_provider.py): Local `faster-whisper` transcription handler.
    *   [tts_client.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/providers/tts_client.py): Sarvam AI TTS client wrapper.
    *   [elevenlabs_client.py](file:///e:/MacroHard/Clicky%20Windows/clicky-windows/providers/elevenlabs_client.py): ElevenLabs TTS fallback client.

---

## 📄 License

This project is licensed under the MIT License. See [LICENSE](file:///e:/MacroHard/Clicky%20Windows/clicky/LICENSE) for details.
