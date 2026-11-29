# HeyClicky for Windows 1.1.1: what it does, and what Clicky can take from it

**Source:** `HeyClicky-Setup.exe`. Its SHA-256 starts with `3ccaedae…`.
**How it was studied:** statically only. The installer was never run. Its Velopack/NuGet payload was unzipped into a scratch folder, and the following were read:
- the release notes, bundled resources, asset folder and browser-extension manifest
- the type, namespace and string tables of the `HeyClicky*.dll` assemblies, using REA and `strings`
- the header and function inventory of the JavaScript drawing engine

**Limits:** none of this was seen running. Anything about behavior is inferred from names, strings and comments. `HeyClicky.dll` was too big for REA's metadata parser, so its classes are known only from raw string tables.

**Ground rule for using this:** HeyClicky is closed-source, commercial software. Take ideas and Windows techniques only. Rewrite everything ourselves, and copy none of its code, prompts, sounds, videos or images. Its two fonts (Barlow and Patrick Hand) are open-licensed, so get them straight from Google Fonts if we want them.

---

## 1. What HeyClicky is made of

| Area | Observed |
|---|---|
| App stack | .NET with WinUI 3 (XAML), shipped as a self-contained build of about 900 MB. Updates through Velopack. Crash reports go to Sentry. |
| Rendering | Direct2D, Direct3D 11 and DirectComposition, through the Vortice libraries. Drawings run as JavaScript inside an embedded V8 engine (ClearScript), using a bundled engine (`Assets/Engine/clicky-draw-*.js`, plus three.js for 3D). |
| Voice | A realtime voice model whose voice names (alloy, ash, ballad, cedar, coral, echo, marin, sage, shimmer, verse) match OpenAI's Realtime API voices. Endpoints include `/agent/realtime/session`. A separate "brain" model handles reasoning. |
| Microphone | WASAPI capture (`WasapiMicrophoneCapture`) plus a device-change listener (`IMMNotificationClient`). |
| Screen capture | Windows.Graphics.Capture (`Direct3D11CaptureFramePool`, `GraphicsCaptureSession`), not GDI. |
| Background agents | A bundled Codex runtime and a "harness" program run long jobs. Each job has its own working folder, an `AGENTS.md` memory file and an `output/` folder for results. |
| Connectors | Skill files for Gmail, Outlook, Google Docs, Google Tasks, Dropbox, Jira, Linear, ClickUp, HubSpot, Salesforce and Teams, plus custom MCP servers (`initialize` JSON-RPC calls appear in the strings). |
| Browser | A Chrome extension (Manifest V3, with `debugger`, `tabs`, `tabGroups` and `nativeMessaging` permissions) that talks to the app through a helper program, `ClickyBrowserHost.exe`. |
| Accounts and billing | Supabase sign-in, a paywall, a referral program and usage tracking. |

## 2. Features they have that we don't (or have only partly)

1. **Hand-drawn "drawings" instead of fixed tags.** The model sends either a list of marks or a tiny program that makes marks. The engine renders them as hand-drawn ink:
   - tapered pen strokes, wobbly shapes, watercolour washes, highlighter and handwriting
   - a pen animation that draws everything in order
   - building blocks such as `graph()`, `timeline()`, `label`, `arrow`, `spotlight`, `ring`, `sticky`, `receipt` and `button`
   - edits to a drawing already on screen (`recolor`, `move`, `scale`, `erase` with the pen running backwards, `redraw`, `undo`)
   - checks that stop labelled boxes from piling on top of each other
   - model code run in a sandbox with a time limit
2. **Drawing paced to speech.** The strokes after each spoken line are spread across the time that line is spoken. `finishNow()` draws everything still waiting, and `pause()` / `resume()` let the user talk over Clicky (barge-in) without the drawing being wiped.
3. **Buttons the model draws on screen.** A drawing can include buttons that call `typeText(x, y, text)`, `copyText`, `openPage` or `handOff` (pass the work to a background job).
4. **Checking the step worked.** When the model asks the user to click something, the app watches what happens. Strings show it tells the model "they clicked elsewhere" or "the screen changed". It also has a regex that spots instructions like "click", "drag" or "type" in the model's text.
5. **Highlight to ask.** While asking, the user can highlight part of the screen. The model is told "They highlighted part of the screen while asking."
6. **Context about the active app.** It tracks which window is in front (`SetWinEventHook` with `EVENT_SYSTEM_FOREGROUND`) and tells the model which file is open on screen. It also reads browser address bars (`AddressBarByWindow`) through UI Automation.
7. **Take-over mode, with consent.** For a step only an app's window can do, the app shows the user a short card first ("3 to 8 words") and drives the screen only after they say yes. It uses `SendInput` and `SetCursorPos`, and reports back what it did. A 1.1.1 fix mentions the PC locking after it had used the keyboard, which suggests it releases the keyboard state carefully afterwards.
8. **Notch home.** A dock at the top centre of the screen that opens on hover and holds the chat, notes and job cards. The cursor "flies into the notch" when it is done (`FlyIntoNotch`, `SayGoodbyeThenDock`).
9. **Background jobs that write a live note.** A long task runs as a job and keeps a markdown `note.md` that the user watches being written "by a pen": a plan with checkboxes, an answer line, comparison tiles and margin notes. There are scheduled routines and a "proactive" queue of suggested jobs.
10. **Smarter dictation.** A dictation mode that can type text into the focused field (`DictationCorrectionDetector`). It knows when focus is in Clicky's own window, so it doesn't type there.
11. **Sound design.** Short "earcon" sounds for launch, done, needs-you, question, text open/send/receive and drawing pops.
12. **Game awareness.** It tells the user to switch a game to borderless window mode so Clicky can draw over it, and 1.1.1 smooths the overlay while a game is running.
13. **Onboarding.** A welcome video, a microphone and speaker check, a get-to-know-you interview and a guided tour.

## 3. Windows techniques worth copying

| Technique | HeyClicky uses | Clicky today | Suggestion |
|---|---|---|---|
| Hiding our own windows from screenshots | `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` | Already done ([screen_capture.py:205](../core/screen_capture.py)) | Keep it |
| Screen capture | Windows.Graphics.Capture | `mss` (GDI) | Use the `windows-capture` Python package or `dxcam` for faster capture that works over games |
| Smooth, anti-aliased overlay | DirectComposition with layered windows | Tk canvas with `-transparentcolor` (hard, jagged edges) | Render the overlay with PIL and push it with `UpdateLayeredWindow` (per-pixel alpha), or move the overlay to a pywebview/WebView2 page that draws SVG |
| What the user is looking at | `SetWinEventHook(EVENT_SYSTEM_FOREGROUND)`, `GetForegroundWindow`, UIA `ElementFromPoint` / `ElementFromHandle` | UIA control list ([ui_locator.py](../core/ui_locator.py)) | Add a foreground tracker that sends app name, window title and file path with each question |
| Input | Low-level hooks plus `RegisterRawInputDevices` and `GetAsyncKeyState` | `keyboard` library | Fine as is. If the hotkey ever sticks, see the release-keys note in item 7 above |
| Microphone | WASAPI with device-change notifications | `sounddevice` with a pre-record buffer | Add a device-change listener so unplugging a headset doesn't break recording |
| Running model-written code | V8 sandbox with a time limit | None | If we let the model write drawing programs, run them in a separate process with a timeout. Never call `eval` in the main process |

## 4. Upgrade plan for Clicky, in priority order

**Phase 1: quick wins (each a day or less)**
1. **Earcons.** Add our own short sounds (public-domain or self-made) for listen start and stop, thinking, done and error, played through pygame.
2. **Barge-in.** Pressing Ctrl while Clicky is talking stops the TTS queue and freezes the pointer animation.
3. **Pointing paced to speech.** Tie each `[POINT]`/`[BOX]` tag to the sentence it appears in, and fire it when that sentence starts playing. The Sarvam client already works sentence by sentence ([tts_client.py](../providers/tts_client.py)).
4. **Active-app context.** Send the foreground window title, process name and focused UIA element with every question.
5. **Highlight to ask.** While the hotkey is held, a mouse drag draws a highlighter rectangle. Send that crop at full resolution together with the screenshot.

**Phase 2: the hand-drawn look (about a week)**
1. Replace the flat Tk shapes with hand-drawn rendering:
   - Catmull-Rom smoothed strokes with tapered width
   - small random wobble, plus a highlighter mode at 35% opacity
   - labels in an open-licensed handwriting font
   - an animated pen reveal

   Render with PIL/aggdraw onto a per-pixel-alpha layered window.
2. Upgrade the tag language into a small JSON "marks" list, so the model can send arrows, rings, labels, spotlights and steps in one block. Then add edit operations (erase, move, undo) keyed by mark id.
3. Add a layout check that nudges overlapping labels apart.

**Phase 3: agent features (larger)**
1. **Checking the step worked.** After telling the user to click X, watch the next mouse click (with the `mouse` hook). If it misses X's box, or the screen doesn't change, send a follow-up turn automatically.
2. **Take-over with consent.** Show a card ("Clicky wants to: export the song"), act with `SendInput` only after a yes, then release all modifier keys and report what was done.
3. **Top-centre dock.** Replace the floating mic with a dock that opens on hover and holds chat history and job cards.
4. **Background jobs** that keep a live markdown note, with a plan as checkboxes and the result at the top.
5. **Realtime voice** (Gemini Live or OpenAI Realtime) to replace the dictation → LLM → TTS chain and cut response time.

Out of scope for now: billing, referrals, connectors, the browser extension and 3D drawings.
