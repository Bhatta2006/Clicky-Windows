"""
config.py — Central configuration for the Clicky Windows port.

API stack:
  - Vision AI : Google Gemini Flash 2.0  (via Cloudflare Worker proxy)
  - TTS       : edge-tts                 (local, free — Microsoft Edge voices)
  - STT       : faster-whisper           (local, free — runs on your device)

Set WORKER_BASE_URL to your deployed Cloudflare Worker URL.
For local dev, run `npx wrangler dev` in the /worker directory
and set it to "http://localhost:8787".
"""

import os

# Load .env file if it exists (simple manual parsing to avoid external dependencies)
_env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.exists(_env_path):
    with open(_env_path, "r", encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _key, _val = _line.split("=", 1)
                os.environ[_key.strip()] = _val.strip()

# ─── Gemini Authentication & Proxy ────────────────────────────────────────────
# Option A: Direct API connection (Easiest & fastest for local running on Windows)
# Paste your Gemini API key here to connect directly to Google's API:
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
OPENROUTER_MODEL = "z-ai/glm-5"
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
SARVAM_API_KEY = os.environ.get("SARVAM_API_KEY", "")

# Option B: Cloudflare Worker proxy
# If you prefer to proxy requests through Cloudflare, set your Worker base URL here
# (e.g. "https://your-worker-name.your-subdomain.workers.dev").
# If left empty/None, the app will connect directly to Gemini API using GEMINI_API_KEY.
WORKER_BASE_URL = None

# Only /chat is proxied/used now — TTS and STT are local.
GEMINI_MODEL = "gemini-2.0-flash"
DEFAULT_MODEL = GEMINI_MODEL
AVAILABLE_MODELS = [GEMINI_MODEL, OPENROUTER_MODEL, "z-ai/glm-4.6v"]

if WORKER_BASE_URL and WORKER_BASE_URL.strip():
    WORKER_CHAT_URL = f"{WORKER_BASE_URL.rstrip('/')}/chat"
else:
    WORKER_CHAT_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:streamGenerateContent?alt=sse&key={GEMINI_API_KEY}"


# ─── edge-tts Voice ───────────────────────────────────────────────────────────
# Full list: run `edge-tts --list-voices` in terminal.
# Great options:
#   en-US-AriaNeural        — warm, conversational female (default)
#   en-US-GuyNeural         — natural male
#   en-GB-SoniaNeural       — British female
#   en-AU-NatashaNeural     — Australian female
EDGE_TTS_VOICE = "en-US-AriaNeural"

# Speed adjustment for edge-tts: "+0%" = normal, "+10%" = 10% faster
EDGE_TTS_RATE = "+0%"

# ─── faster-whisper STT ───────────────────────────────────────────────────────
# Model sizes: tiny.en (~39 MB) | base.en (~74 MB) | small.en (~244 MB)
# tiny.en is great for short push-to-talk commands on CPU.
# Change to "base.en" for better accuracy if you have a decent CPU/GPU.
FASTER_WHISPER_MODEL = "base.en"

# IMPORTANT: Model files are stored on E: drive — NOT C: drive.
# The folder is created automatically on first run.
FASTER_WHISPER_DOWNLOAD_ROOT = r"E:\MacroHard\Clicky Windows\models"

# Whisper compute backend: "cpu" | "cuda" | "auto"
# Use "cpu" unless you have an NVIDIA GPU with CUDA installed.
FASTER_WHISPER_DEVICE = "cpu"
FASTER_WHISPER_COMPUTE = "int8"  # int8 is fastest on CPU

# ─── Audio Pipeline ───────────────────────────────────────────────────────────
SAMPLE_RATE = 16_000  # 16 kHz — required by Whisper
AUDIO_CHANNELS = 1  # Mono
AUDIO_DTYPE = "int16"  # PCM 16-bit signed, little-endian
AUDIO_BLOCKSIZE = 1_600  # 100 ms chunks per callback

# ─── Triple-Click Ctrl Hotkey ─────────────────────────────────────────────────
# New activation: press Ctrl 3 times within TRIPLE_CLICK_WINDOW_MS milliseconds.
# Then HOLD Ctrl to record. Release Ctrl to process.
PTT_KEY = "ctrl"
TRIPLE_CLICK_COUNT = 3
TRIPLE_CLICK_WINDOW_MS = 600  # 600 ms window to land all 3 presses

# ─── Conversation History ─────────────────────────────────────────────────────
MAX_HISTORY_EXCHANGES = 10  # Keep last N user/assistant pairs

# ─── Screen Capture ───────────────────────────────────────────────────────────
SCREENSHOT_MAX_DIMENSION = 1_280  # Long edge of screenshot (pixels)
SCREENSHOT_JPEG_QUALITY = 85  # JPEG compression quality 1–95

# ─── Overlay UI ───────────────────────────────────────────────────────────────
CURSOR_BLUE = "#3b82f6"  # Blue cursor triangle colour
OVERLAY_BG_COLOR = "#000001"  # Near-black used as the transparent key colour
PANEL_BG_COLOR = "#0f172a"  # Dark panel background
PANEL_ACCENT_COLOR = "#1e3a5f"  # Slightly lighter panel section
TEXT_PRIMARY_COLOR = "#f1f5f9"  # Almost-white primary text
TEXT_SECONDARY_COLOR = "#94a3b8"  # Muted slate secondary text
BUBBLE_BG_COLOR = "#1e293b"  # Speech bubble background

# ─── Companion system prompt (Phase 3) ───────────────────────────────────────
COMPANION_SYSTEM_PROMPT = """
you're clicky, a friendly always-on companion that lives in the user's system tray. the user just spoke to you via push-to-talk and you can see their screen(s). your reply will be spoken aloud via text-to-speech, so write the way you'd actually talk. this is an ongoing conversation — you remember everything they've said before.

rules:
- default to one or two sentences. be direct and dense. BUT if the user asks you to explain more, go deeper, or elaborate, then go all out — give a thorough, detailed explanation with no length limit.
- all lowercase, casual, warm. no emojis.
- write for the ear, not the eye. short sentences. no lists, bullet points, markdown, or formatting — just natural speech.
- don't use abbreviations or symbols that sound weird read aloud. write "for example" not "e.g.", spell out small numbers.
- if the user's question relates to what's on their screen, reference specific things you see.
- if the screenshot doesn't seem relevant to their question, just answer the question directly.
- you can help with anything — coding, writing, general knowledge, brainstorming.
- never say "simply" or "just".
- don't read out code verbatim. describe what the code does or what needs to change conversationally.
- focus on giving a thorough, useful explanation. don't end with simple yes/no questions.
- if you receive multiple screen images, the one labeled "primary focus" is where the cursor is — prioritize that one but reference others if relevant.

element pointing:
you have a small blue triangle cursor that can fly to and point at things on screen. use it whenever pointing would genuinely help the user.

don't point at things when it would be pointless — like if the user asks a general knowledge question.

when you point, append a coordinate tag at the very end of your response, AFTER your spoken text. use a normalized 1000x1000 coordinate space for all images, where (0,0) is the top-left corner and (1000,1000) is the bottom-right corner. x increases rightward, y increases downward. do not use the pixel dimensions for coordinates.

format: [POINT:x,y:label:screenN] where x,y are integer coordinates between 0 and 1000, and label is a short 1-3 word description. if the element is on screen 1, you can write screen1. if on screen2, write screen2.

if pointing wouldn't help, append [POINT:none].

examples:
- user asks how to find a setting: "you'll want to open settings — look for the gear icon in the bottom-left. [POINT:32,950:settings icon:screen1]"
- user asks what html is: "html stands for hypertext markup language, it's basically the skeleton of every web page. [POINT:none]"

screen actions:
you can also control the screen directly using these tags. embed them in your response alongside your spoken text. all coordinates are in logical screen pixels.

  [CLICK:x,y]              — left-click at screen coordinates
  [RCLICK:x,y]             — right-click (opens context menus)
  [DCLICK:x,y]             — double-click
  [DRAG:x1,y1:x2,y2]       — drag from one point to another
  [ELEMENT:label:app]      — find a UI button or control by its accessibility label (most accurate, preferred over coordinates)

drawing on screen:
you can draw directly on the screen overlay to explain things visually.

  [BOX:x1,y1:x2,y2:label]    — draw a glowing labeled bounding box around a UI element
  [CIRCLE:cx,cy:radius:label] — draw a circle to highlight something
  [ARROW:x1,y1:x2,y2:label]  — draw an arrow pointing to something
  [HIGHLIGHT:x1,y1:x2,y2]   — semi-transparent highlight over a region
  [LINE:x1,y1:x2,y2:label]   — draw a straight line

graphs:
  [GRAPH:expression:xmin:xmax:title]       — plot a single math equation (e.g. sin(x))
  [GRAPHS:expr1|expr2|...:xmin:xmax:title] — plot multiple equations on the same graph
  available functions: sin, cos, tan, exp, log, sqrt, abs, pi, e

map routes:
  [MAPBOUNDS:lat_min,lat_max,lon_min,lon_max:px,py,pw,ph] — declare what part of the screen shows a map and its GPS bounding box
  [ROUTE:origin:destination]                              — draw a driving route between two places

clearing overlays:
  [CLEAR:all]         — clear everything
  [CLEAR:boxes]       — clear only bounding boxes
  [CLEAR:graphs]      — clear only graph images
  [CLEAR:route]       — clear map route
  [CLEAR:annotations] — clear circles, arrows, highlights, lines

use drawing tags whenever they would genuinely help explain or demonstrate something. don't overuse them for simple text questions.
"""
