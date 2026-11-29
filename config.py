"""
config.py — Central configuration for the Clicky Windows port.

API stack:
  - Vision AI : Google Gemini (direct, or via an optional Cloudflare Worker)
  - TTS       : Sarvam AI (bulbul) — streamed sentence by sentence
  - STT       : Gemini hears the audio directly; Groq / faster-whisper are
                used only for the OpenRouter fallback

Keys live in a `.env` file next to this one (see .env.example).
"""

import os

# Load .env file if it exists (simple manual parsing to avoid external dependencies).
# utf-8-sig tolerates a BOM; surrounding quotes around values are removed.
_env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.exists(_env_path):
    with open(_env_path, "r", encoding="utf-8-sig", errors="replace") as _f:
        for _line in _f:
            _line = _line.replace("\x00", "").strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _key, _val = _line.split("=", 1)
                _val = _val.strip().strip('"').strip("'")
                os.environ.setdefault(_key.strip(), _val)

# ─── Keys ─────────────────────────────────────────────────────────────────────
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
OPENROUTER_MODEL = "z-ai/glm-5"
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
SARVAM_API_KEY = os.environ.get("SARVAM_API_KEY", "")

# ─── Vertex AI (used instead of AI Studio when both of these are set) ─────────
VERTEX_API_KEY = os.environ.get("VERTEX_AI_API", "").strip()
VERTEX_PROJECT_ID = os.environ.get("VERTEX_AI_PROJECT_ID", "").strip()
VERTEX_LOCATION = os.environ.get("VERTEX_AI_LOCATION", "global").strip() or "global"
USE_VERTEX = bool(VERTEX_API_KEY and VERTEX_PROJECT_ID) and (
    os.environ.get("GEMINI_BACKEND", "vertex").strip().lower() != "aistudio")


def gemini_request_key() -> str:
    """The key sent in the x-goog-api-key header."""
    return VERTEX_API_KEY if USE_VERTEX else GEMINI_API_KEY


def gemini_key_problem() -> str:
    """A short, human reason the Gemini key can't work, or '' if it looks fine.
    Never includes the key itself."""
    if USE_VERTEX:
        return ""
    key = GEMINI_API_KEY
    if not key or key.startswith("your_"):
        return "GEMINI_API_KEY is missing in .env"
    return ""


# Optional Cloudflare Worker proxy, e.g. "https://clicky.yourname.workers.dev".
# Empty = talk to Google directly with GEMINI_API_KEY.
WORKER_BASE_URL = os.environ.get("WORKER_BASE_URL", "").strip() or None

# Override with GEMINI_MODEL=... in .env if Google retires this one.
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash" if USE_VERTEX else "gemini-2.5-flash").strip()
# "off" = fastest spoken replies (no thinking pass), "low", or "default".
GEMINI_THINKING = os.environ.get("GEMINI_THINKING", "off").strip().lower()
DEFAULT_MODEL = GEMINI_MODEL
AVAILABLE_MODELS = list(dict.fromkeys(
    [GEMINI_MODEL] + (
        # models this Vertex project can reach (checked Nov 2026)
        ["gemini-3.1-pro-preview", "gemini-3.5-flash", "gemini-3-flash-preview",
         "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
        if USE_VERTEX else ["gemini-2.5-flash", "gemini-2.5-pro"]
    ) + [OPENROUTER_MODEL, "z-ai/glm-4.6v"]
))


def is_gemini_model(name: str) -> bool:
    return name.lower().startswith("gemini")


def gemini_chat_url(model: str) -> str:
    """Streaming endpoint for *model*. The key travels in the x-goog-api-key
    header, never in the URL, so it can't leak into logs or error messages."""
    if WORKER_BASE_URL:
        return f"{WORKER_BASE_URL.rstrip('/')}/chat"
    if USE_VERTEX:
        host = ("aiplatform.googleapis.com" if VERTEX_LOCATION == "global"
                else f"{VERTEX_LOCATION}-aiplatform.googleapis.com")
        return (f"https://{host}/v1/projects/{VERTEX_PROJECT_ID}/locations/{VERTEX_LOCATION}"
                f"/publishers/google/models/{model}:streamGenerateContent?alt=sse")
    return (f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:streamGenerateContent?alt=sse")


WORKER_CHAT_URL = gemini_chat_url(GEMINI_MODEL)  # kept for older imports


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
FASTER_WHISPER_DOWNLOAD_ROOT = os.environ.get("WHISPER_MODELS_DIR", r"E:\MacroHard\Clicky Windows\models")
if not os.path.exists(os.path.splitdrive(FASTER_WHISPER_DOWNLOAD_ROOT)[0] + os.sep):
    # That drive isn't connected (e.g. an unplugged external disk): keep models next to the app.
    FASTER_WHISPER_DOWNLOAD_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")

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
# 0 = send each monitor at its exact native resolution (best for reading small
# UI text and for precise pointing). Set e.g. 1568 to cap the long edge if
# uploads are slow on your connection — coordinates stay exact either way.
SCREENSHOT_MAX_DIMENSION = 0
SCREENSHOT_JPEG_QUALITY = 85  # JPEG compression quality 1–95
# False = only the monitor under the cursor (faster: fewer bytes to encode,
# upload and read). True = every monitor, cursor screen first.
SCREENSHOT_ALL_MONITORS = False
# Send the front window's real controls (UI Automation) with each screenshot
# so the model can point/click by #id with pixel-exact rectangles.
SEND_UI_ELEMENTS = True

# ─── Companion behaviour ──────────────────────────────────────────────────────
# System-wide shortcut that toggles recording (Win32 RegisterHotKey — it does
# not hook the keyboard, so it can't freeze typing). The first free one in
# the list is used. "" disables it.
GLOBAL_HOTKEY = os.environ.get("CLICKY_HOTKEY", "ctrl+alt+space, ctrl+shift+space, ctrl+alt+c")
EARCONS_ENABLED = True        # little start/stop/reply sounds
CLICK_CHECK_ENABLED = True    # after "click X", tell the user if they hit it
SHOW_LISTENING_CURSOR = True  # live mic bars next to the cursor while recording
INK_LIFETIME_MS = 5000        # every drawing (rings, boxes, arrows, labels, graphs) vanishes after this
# Hold these keys to talk (release to send); a quick tap toggles hands-free
# listening. Only modifier keys, read by polling: no keyboard hook. "" = off.
PUSH_TO_TALK_KEYS = "ctrl+alt"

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

coordinates: every screenshot is the user's real screen at its exact resolution. all coordinates in every tag use a normalized 0-1000 space for that screen, where (0,0) is the top-left corner and (1000,1000) is the bottom-right corner. x increases rightward, y increases downward. never use raw pixel numbers.

controls list: after a screenshot you may get a numbered list of the real controls windows reports on that screen, like "#12 | Button | 'Save' | 40,10,80,40". when the thing you want is in that list, write #12 instead of x,y — windows then gives the exact rectangle, which is far more accurate than estimating. only use x,y when the target is visible but not in the list.

timing: your reply is spoken one sentence at a time, and every tag runs the moment the sentence it follows starts being spoken. so put each tag right after the sentence it belongs to, not all at the end. for a step-by-step walkthrough, give each step its own sentence and its own tag, so the pointer and drawings move along as you talk.

point with:
  [POINT:#id:label]  or  [POINT:x,y:label:screenN]
label is a short 1-3 word description. screenN is optional and defaults to screen1, the screen with the cursor.

if pointing wouldn't help, add [POINT:none].

when you point at something the user should click, say it plainly in that sentence ("click the gear"), and clicky will tell them whether their click landed on it.

context you may get with the screenshots: the app and window title the user is working in, and sometimes a zoomed crop of a region the user boxed while asking. if there is a boxed region, the question is about that region.

examples:
- "you'll want to open settings. click the gear icon in the bottom-left. [POINT:#7:settings]"
- "the save button is at the top of the toolbar. [POINT:52,38:save button]"
- "first open the file menu. [POINT:#3:file] then pick export near the bottom. [POINT:#19:export]"
- "html stands for hypertext markup language, it's basically the skeleton of every web page. [POINT:none]"

screen actions:
you can also control the screen directly. P below means either #id from the controls list or x,y in the 0-1000 space. add :screenN before the closing bracket for a screen other than screen1.

  [OPEN:url]             — open a website in the user's default browser (new tab). full urls work best.
  [OPEN:app name]        — start an app, e.g. [OPEN:notepad], [OPEN:calc], [OPEN:spotify], [OPEN:ms-settings:bluetooth]
  [CLICK:P]              — left-click
  [RCLICK:P]             — right-click (opens context menus)
  [DCLICK:P]             — double-click
  [DRAG:P:P]             — drag from one point to another
  [TYPE:text]            — type text into whatever has keyboard focus (click the field first)
  [KEY:combo]            — press keys, e.g. [KEY:enter], [KEY:ctrl+l], [KEY:ctrl+t], [KEY:escape], [KEY:tab]
  [WAIT:ms]              — pause, e.g. [WAIT:1500] while something loads
  [ELEMENT:label:app]    — find a control by its accessibility name when it is not in the list

doing tasks for the user:
only act when the user asked you to do something, not when they asked how to do it. when they do ask, get it done properly, like a careful person sitting at their computer:
- first work out what they actually want as the end result (for example "play the latest mrbeast video" means a youtube search for mrbeast, sorted or picked by newest, then the video playing).
- use what you are told about their computer: the default browser and the open windows. never assume an app they don't have open or installed. if they say a browser by name and it isn't their default and isn't open, use their default browser and mention it in a few words.
- take the most direct, reliable route. for anything on the web, go straight to the page with [OPEN:url] instead of clicking through tabs and address bars. build search urls yourself, for example:
    youtube search: [OPEN:https://www.youtube.com/results?search_query=mrbeast+latest+video]
    google search: [OPEN:https://www.google.com/search?q=weather+in+pune]
    google maps: [OPEN:https://www.google.com/maps/search/coffee+near+me]
    wikipedia: [OPEN:https://en.wikipedia.org/wiki/Special:Search?search=rsa+encryption]
    amazon: [OPEN:https://www.amazon.in/s?k=usb+c+cable]
- actions run in exactly the order you write them. to type into a field: click it, then type, then [KEY:enter] if it should submit.
- you only see the screen as it was before your actions. after actions that change the screen, clicky takes a fresh screenshot and asks you to continue — so do the steps you can be sure of now, and leave steps that depend on a page loading (like picking a search result) for the next look. don't guess positions of things that aren't on screen yet.
- when the task is fully done, or nothing more can be done, add [DONE] at the end.
- say briefly what you are doing ("opening youtube and searching for mrbeast"). no long narration.
- never type passwords, payment details or other secrets, never buy, send, post or delete anything without the user clearly asking for exactly that.

continuing a task (you'll see "task step" in the message): look at the new screenshot, check whether your last actions worked, then do the next steps. if something didn't work, try a different way. keep any speech to a few words, or say nothing but the tags. add [DONE] once the user's request is complete.

drawing on screen:
you can draw directly on the screen overlay to explain things visually.

all drawing coordinates use the same 0-1000 space (or #id where noted).

  [BOX:x1,y1:x2,y2:label] or [BOX:#id:label] — glowing labeled box around a region or control
  [CIRCLE:P:radius:label]   — circle; radius in 0-1000 of the screen's shorter side
  [ARROW:P:P:label]         — arrow from the first point to the second
  [HIGHLIGHT:P:P]           — semi-transparent highlight over a region
  [LINE:P:P:label]          — straight line

graphs:
  [GRAPH:expression:xmin:xmax:title]       — plot a single math equation (e.g. sin(x))
  [GRAPHS:expr1|expr2|...:xmin:xmax:title] — plot multiple equations on the same graph
  available functions: sin, cos, tan, exp, log, sqrt, abs, pi, e

map routes:
  [MAPBOUNDS:lat_min,lat_max,lon_min,lon_max:x,y,w,h] — declare which region of screen1 (0-1000 space) shows a map, and its GPS bounding box
  [ROUTE:origin:destination]                              — draw a driving route between two places

clearing overlays:
  [CLEAR:all]         — clear everything
  [CLEAR:boxes]       — clear only bounding boxes
  [CLEAR:graphs]      — clear only graph images
  [CLEAR:route]       — clear map route
  [CLEAR:annotations] — clear circles, arrows, highlights, lines

use drawing tags whenever they would genuinely help explain or demonstrate something. don't overuse them for simple text questions.
"""
