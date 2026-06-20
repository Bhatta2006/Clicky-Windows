# Clicky for Windows — Agent Intelligence Improvements

Three phased improvements to the Clicky agent loop, each building on the last.

---

## Phase 1 — Set-of-Mark (SoM) Element Grounding

### Problem
The agent was given a raw screenshot with a faint coordinate grid and had to guess pixel coordinates for every click target. This led to frequent misses, especially on small or densely packed UI elements (toolbar buttons, dropdowns, checkboxes). The LLM was doing pixel geometry under uncertainty — a task it is bad at.

### Solution
Replace blind coordinate guessing with Windows UI Automation (UIA) + Set-of-Mark (SoM) numbered badges.

1. **UIA scan** (`UiaScanner.cs`) walks the foreground window's accessibility tree before every re-capture and collects all interactable elements (buttons, inputs, links, checkboxes, menus, etc.) that are visible and enabled, up to a cap of 80.

2. **SoM badges** (`ScreenCapture.cs`) draws a yellow-outlined rectangle and a numbered label over each element directly on the screenshot. The LLM sees `[1]`, `[2]`, `[3]` … overlaid on the actual UI.

3. **Element manifest** — a text list of `[N] ControlType "Name"` is appended to every observation message so the LLM can match an element by name without guessing from the image alone.

4. **New action tags** (`ClickIdActions.cs`) — `[CLICKID:n]`, `[RCLICKID:n]`, `[DCLICKID:n]`, `[SCROLLID:n:up|down:steps]` — the LLM emits these instead of coordinates. The action resolves element center from the in-memory map.

5. **Fallback preserved** — when UIA finds no elements (games, canvases, UAC prompts), the agent falls back to the coordinate grid exactly as before. Zero regression.

### Files Changed
| File | Change |
|---|---|
| `src/Clicky/Vision/UiaElement.cs` | New record — element id, type, name, bounds |
| `src/Clicky/Vision/UiaScanner.cs` | New — UIA tree scan + manifest builder |
| `src/Clicky/Vision/ScreenCapture.cs` | Added SoM badge drawing overload |
| `src/Clicky/Actions/ClickIdActions.cs` | New — CLICKID / RCLICKID / DCLICKID / SCROLLID |
| `src/Clicky/Actions/ActionContext.cs` | Added `ElementMap` dictionary |
| `src/Clicky/Core/SystemPrompt.cs` | Added `SomGuide`; `Build()` switches guides per iteration |
| `src/Clicky/Core/AgentLoop.cs` | UIA state tracking; `buildPrompt(hasSom)` delegate |
| `src/Clicky/Core/CompanionManager.cs` | Registered four new ClickId actions |

---

## Phase 2 — DXGI Adaptive Settle Detection

### Problem
After every action the agent waited a hard 400 ms before re-capturing the screen. This was a conservative guess: fast apps (Chrome, Notepad) render in ~50 ms, so 350 ms was wasted on every step. Multi-step tasks compounded this — a 5-step task wasted ~1.75 s just sleeping.

### Solution
Use the DXGI Desktop Duplication API to watch the GPU's dirty-rectangle stream in real time. Instead of sleeping a fixed amount, the agent polls for screen changes every 50 ms and fires the re-capture the moment the screen has been idle for 80 ms. A 400 ms hard cap is kept as a fallback.

**`DxgiChangeDetector`** (`Vision/DxgiChangeDetector.cs`) is a singleton static class that:
- Creates a D3D11 device and `IDXGIOutputDuplication` lazily on first use
- Polls `AcquireNextFrame` (non-blocking, 50 ms timeout) in a loop
- Restarts the idle timer whenever `LastPresentTime != 0` (new frame rendered)
- Exits early when the screen has been idle for `idleMs` (default 80 ms)
- Falls back to sleeping for `maxMs` (default 400 ms) if DXGI fails permanently (VM, UAC, full-screen exclusive app) — identical behaviour to the old `Task.Delay`
- Handles `ACCESS_LOST` (recreate output duplication) and `DEVICE_REMOVED` (recreate device + duplication) gracefully

The UIA scan runs concurrently with the settle wait — it typically finishes in < 300 ms, so it adds zero wall-clock time.

### Result
- Fast UI actions: settle in 80–150 ms instead of always 400 ms
- Slow animations or loading bars: settle closer to their real finish time, capped at 400 ms
- Full regression safety: any DXGI failure silently falls back to `Thread.Sleep(maxMs)`

### Files Changed
| File | Change |
|---|---|
| `src/Clicky/Clicky.csproj` | Added `Vortice.DXGI 3.8.3` + `Vortice.Direct3D11 3.8.3` |
| `src/Clicky/Vision/DxgiChangeDetector.cs` | New — DXGI settle loop + Phase 3 change-tracking hooks |
| `src/Clicky/Core/AgentLoop.cs` | Replaced `Task.Delay(400ms)` with `DxgiChangeDetector.WaitForSettleAsync` |

---

## Phase 3 — "No Visible Effect" Warning

### Problem
Even with SoM badges and adaptive settle, a click could still silently miss — the target element moved, another window covered it, the coordinates were slightly off, or the element was disabled. The agent had no way to know this happened; it would proceed to the next iteration looking at a screenshot identical to the last one and potentially repeat the same failed action.

### Solution
After each settle wait, check whether any dirty rectangles appeared since the action fired. If a click/drag action was executed but the screen did not change, inject a warning into the next iteration's observation text so the LLM can recover.

**`DxgiChangeDetector.HasScreenChanged()`** returns `true` if any dirty rects were detected since `ResetChangeDetection()` was last called (which happens just before each settle wait). It also returns `true` if DXGI is unavailable (`_permanentFailure`) — this prevents false-positive warnings when change detection simply isn't working.

**`AgentLoop`** changes:
- `pendingWarning` string persists the warning from one iteration to the next
- At the top of each iteration, if `pendingWarning` is set it is prepended to `observationBase`, then cleared (single-use — doesn't bleed further)
- After each settle, `HasClickAction(fullResponse)` checks whether the response contained a click/drag tag, and `!HasScreenChanged()` confirms nothing rendered — both must be true to set the warning

**Warning text injected:**
```
[no-effect warning: the previous click/drag produced no visible screen change.
the target may have moved, been covered by another window, or the coordinates were off.
inspect the fresh screenshot carefully and try a corrected approach — or emit [STUCK] if genuinely blocked.]
```

**Actions that do NOT trigger a warning** (deliberate):

| Action | Reason |
|---|---|
| `[TYPE:]` `[KEY:]` | Typing/hotkeys often produce no visible change |
| `[SCROLL:]` `[SCROLLID:]` | No change at end-of-content is expected |
| `[OPEN:]` | App launch may take longer than the 400 ms settle cap |
| `[WAIT:]` | Explicitly a pause — no change expected |
| `[DRAW:]` `[HIGHLIGHT]` `[POINT]` `[CLEAR]` | Overlay-only; excluded from screen capture |
| `[DONE]` `[ASK]` `[STUCK]` | No screen action |
| Iteration 0 | No previous action exists |

Only `[CLICK*]`, `[RCLICK*]`, `[DCLICK*]`, `[CLICKID*]`, `[RCLICKID*]`, `[DCLICKID*]`, `[DRAG*]` trigger the warning.

### Files Changed
| File | Change |
|---|---|
| `src/Clicky/Vision/DxgiChangeDetector.cs` | `HasScreenChanged()` returns `true` on `_permanentFailure` |
| `src/Clicky/Core/AgentLoop.cs` | `pendingWarning` tracking + injection + `HasClickAction` helper + `ClickActionRx` regex |

---

## Summary

| Phase | What changed | Benefit |
|---|---|---|
| 1 — SoM | UIA element extraction + numbered badge overlays + `[CLICKID:n]` tags | Clicks land on the right element by name, not guessed pixel |
| 2 — DXGI Settle | GPU dirty-rect polling replaces hard 400 ms sleep | 100–300 ms saved per step on fast UIs |
| 3 — No-Effect Warning | DXGI dirty-rect check after each click; warning injected on miss | LLM recovers from missed clicks instead of looping blindly |
