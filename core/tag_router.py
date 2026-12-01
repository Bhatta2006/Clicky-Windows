"""
tag_router.py — Central dispatcher for structured AI response tags.

Coordinate contract (v3)
------------------------
Every coordinate in every tag is 0–1000 normalized *per screen*, where the
screen is the screenshot the model was shown ("screen1" = cursor screen).
Each ScreenCaptureResult knows its monitor's exact pixel rectangle, so
``capture.to_screen(nx, ny)`` gives the exact physical pixel — correct on
any DPI and on multi-monitor setups where a monitor sits left of / above the
primary (negative virtual-desktop coordinates).

Instead of x,y the model may name a control from the list Windows reported:
``#id``. Then the rectangle comes from UI Automation, not from the model's
estimate, which is pixel-exact.

Overlay drawing uses canvas coordinates = screen pixels − virtual-desktop
origin, because the overlay window is placed at that origin.

Supported tags  (P = "x,y" or "#id";  optional ":screenN" before the "]")
--------------
  [POINT:P:label]          fly the blue cursor to P
  [GUIDE:P:label]          point at P and wait for the USER to click it (guided lesson step)
  [WAITUSER] / [WAITUSER:what]   wait for the user's next click or Enter, then look again
  [NEXT]                   look at the screen again and keep going (no wait)
  [SCROLL:P:amount]        scroll at P; amount in notches, positive = down
  [CLICK:P] [RCLICK:P] [DCLICK:P]
  [DRAG:P:P]
  [OPEN:url-or-app] [TYPE:text] [KEY:ctrl+l] [WAIT:ms]   (all actions run in order)
  [ELEMENT:label:app]      accessibility lookup by name
  [BOX:x1,y1:x2,y2:label]  or  [BOX:#id:label]
  [CIRCLE:P:radius:label]  radius in 0–1000 of the screen's shorter side
  [ARROW:P:P:label]   [LINE:P:P:label]   [HIGHLIGHT:P:P]
  [GRAPH:...] [GRAPHS:...] [MAPBOUNDS:...] [ROUTE:...] [CLEAR:...]

A missing closing "]" (truncated reply) is tolerated for action tags.
"""

from __future__ import annotations

import ctypes
import re
import threading
import time
from typing import List, Optional, Tuple

_P = r"(#\d+|\d+\s*,\s*\d+)"
_SCR = r"(?::screen(\d+))?"
_LABEL = r"(?::([^\]\[\n]*))?"

_RE_POINT     = re.compile(r"\[(POINT|GUIDE):" + _P + r"(?::([^\]:\n]*))?" + _SCR + r"\]", re.I)
_RE_ACTION    = re.compile(r"\[(CLICK|RCLICK|DCLICK|DRAG|TYPE|KEY|OPEN|WAIT|SCROLL):([^\]\[\n]*)\]?", re.I)
# Action tags that change something on screen (the agent loop re-checks after these).
RE_SCREEN_ACTION = re.compile(r"\[(CLICK|RCLICK|DCLICK|DRAG|TYPE|KEY|OPEN|SCROLL):", re.I)
RE_GUIDE = re.compile(r"\[GUIDE:", re.I)
RE_WAITUSER = re.compile(r"\[WAITUSER(?::([^\]\n]*))?\]", re.I)
RE_NEXT = re.compile(r"\[NEXT\]", re.I)
RE_DONE = re.compile(r"\[DONE(?::[^\]\n]*)?\]", re.I)
_RE_ELEMENT   = re.compile(r"\[ELEMENT:([^:\]]+):([^\]]*)\]", re.I)
_RE_BOX       = re.compile(r"\[BOX:(?:(#\d+)|(\d+\s*,\s*\d+)\s*[:,]\s*(\d+\s*,\s*\d+))" + _LABEL + r"\]?", re.I)
_RE_CIRCLE    = re.compile(r"\[CIRCLE:" + _P + r":(\d+)" + _LABEL + r"\]?", re.I)
_RE_ARROWLINE = re.compile(r"\[(ARROW|LINE):" + _P + ":" + _P + _LABEL + r"\]?", re.I)
_RE_HIGHLIGHT = re.compile(r"\[HIGHLIGHT:" + _P + ":" + _P + _SCR + r"\]?", re.I)
_RE_GRAPH     = re.compile(r"\[GRAPH:([^:]+):([^:]+):([^:]+):([^\]]*)\]")
_RE_GRAPHS    = re.compile(r"\[GRAPHS:([^:]+):([^:]+):([^:]+):([^\]]*)\]")
_RE_ROUTE     = re.compile(r"\[ROUTE:([^:]+):([^\]]+)\]")
_RE_MAPBOUNDS = re.compile(r"\[MAPBOUNDS:([\d.,\-]+):([\d,]+)\]")
_RE_CLEAR     = re.compile(r"\[CLEAR:([^\]]+)\]")
_RE_LABEL_SCREEN = re.compile(r"\s*:?\s*screen(\d+)\s*$", re.I)

# Anything tag-shaped, for producing the spoken/history text.
RE_ANY_TAG = re.compile(r"\[(?:[A-Z]+:[^\]\n]*\]?|(?:DONE|NEXT|WAITUSER)\])")


RE_MODE = re.compile(r"\[MODE:\s*(teach|do|explain)\s*\]", re.I)
_RE_GUIDE_FULL = re.compile(r"\[GUIDE:" + _P + r"(?::([^\]:\n]*))?" + _SCR + r"\]", re.I)


def autonomous(text: str) -> str:
    """'do' mode: Clicky never waits for the user. A [GUIDE] step becomes
    "point at it and click it myself"; [WAITUSER] is dropped."""
    def to_click(m):
        p, label, scr = m.group(1), (m.group(2) or "").strip(), m.group(3)
        suffix = f":screen{scr}" if scr else ""
        return f"[POINT:{p}:{label or 'here'}{suffix}][CLICK:{p}{suffix}]"
    # [WAITUSER] stays: in do mode it means "this needs the user (a password,
    # a choice): wait for them, then carry on by myself".
    return _RE_GUIDE_FULL.sub(to_click, text)


_SCREEN_CHANGING_KEYS = {"enter", "return", "win", "alt+tab", "ctrl+t", "ctrl+n", "ctrl+w", "ctrl+tab",
                         "ctrl+shift+t", "f5", "ctrl+r", "alt+left", "alt+right", "alt+f4", "backspace+alt"}


def _changes_screen(combo: str) -> bool:
    keys = "+".join(k.strip().lower() for k in combo.split("+"))
    return keys in _SCREEN_CHANGING_KEYS or keys.startswith("win") or keys.endswith("+enter")


RE_WAIT = re.compile(r"\[WAIT:", re.I)


def changes_screen_tag(tag: str) -> bool:
    """True for a tag after which the screen is no longer the one the model saw."""
    m = re.fullmatch(r"\[(OPEN|KEY):([^\]]*)\]", tag.strip(), re.I)
    if not m:
        return False
    return m.group(1).upper() == "OPEN" or _changes_screen(m.group(2))


def strip_tags(text: str) -> str:
    """The reply with every [TAG:...] removed — what was actually said."""
    return re.sub(r"[ \t]{2,}", " ", RE_ANY_TAG.sub("", text)).strip()


def _virtual_origin() -> Tuple[int, int]:
    try:
        return (
            ctypes.windll.user32.GetSystemMetrics(76),  # SM_XVIRTUALSCREEN
            ctypes.windll.user32.GetSystemMetrics(77),  # SM_YVIRTUALSCREEN
        )
    except Exception:
        return 0, 0


def _split_label(label: Optional[str]) -> Tuple[str, Optional[int]]:
    """'save button:screen2' -> ('save button', 2)."""
    label = (label or "").strip()
    m = _RE_LABEL_SCREEN.search(label)
    if m:
        return label[: m.start()].strip(), int(m.group(1))
    return label, None


class TagRouter:
    """
    Parses tags from an AI reply and dispatches overlay / mouse actions.
    Overlay calls run on the tkinter thread via root.after; mouse and network
    work runs on daemon threads.
    """

    def __init__(self, root, overlay, clicker, ui_locator, graph_renderer, map_router) -> None:
        self._root = root
        self._overlay = overlay
        self._clicker = clicker
        self._ui_locator = ui_locator
        self._graph_renderer = graph_renderer
        self._map_router = map_router
        self._pending_mapbounds: Optional[tuple] = None
        self._screens: list = []
        from core.actions import ActionQueue
        self.actions = ActionQueue(
            before_each=lambda: overlay is not None and self._schedule(overlay.pause_navigation))
        # Called as on_point(target_px, rect_px_or_None, label) after a POINT,
        # and on_guide(...) with the same arguments after a GUIDE.
        self.on_point = None
        self.on_guide = None
        self._stale = False
        self.dropped_stale = False  # a click was skipped this step (reported to the model)

    # ── Public ──────────────────────────────────────────────────────────────

    def set_screens(self, screenshots: Optional[List]) -> None:
        """Screens the model was shown this turn (used to map coordinates)."""
        self._screens = list(screenshots or [])
        # Once an action in this reply changes the screen (opens an app, presses
        # enter…), positions from the old screenshot are stale: later clicks in
        # the same reply are dropped and done after the next look instead.
        self._stale = False

    def process(self, text: str, screenshots: Optional[List] = None) -> None:
        """Parse every tag in *text*. With screenshots=None the screens from
        set_screens() are used, so tags can be dispatched sentence by sentence."""
        if screenshots is not None:
            self._screens = list(screenshots)
        found = RE_ANY_TAG.findall(text)
        if not found:
            return
        print(f"[TagRouter] {len(found)} tag(s): " + " ".join(t[:60] for t in found))

        for handler in (
            self._handle_element, self._handle_point, self._handle_actions,
            self._handle_boxes, self._handle_graph, self._handle_graphs,
            self._handle_mapbounds, self._handle_route, self._handle_circle,
            self._handle_arrow_line, self._handle_highlight, self._handle_clear,
        ):
            try:
                handler(text)
            except Exception as err:  # one bad tag must not kill the others
                print(f"[TagRouter] {handler.__name__} failed: {err}")

    # ── Coordinate resolution ───────────────────────────────────────────────

    def _screen(self, number: Optional[int]):
        from core.screen_capture import pick_capture
        return pick_capture(self._screens, number)

    def _element(self, token: str, screen):
        """'#12' -> element dict on that screen (or any screen)."""
        try:
            wanted = int(token.lstrip("#"))
        except ValueError:
            return None
        pools = [screen] + [s for s in self._screens if s is not screen]
        for cap in pools:
            if cap is None:
                continue
            for el in cap.elements:
                if el["id"] == wanted:
                    return el
        print(f"[TagRouter] unknown control {token}")
        return None

    def _resolve(self, token: str, screen) -> Optional[Tuple[int, int]]:
        """'x,y' (0–1000) or '#id' -> absolute screen pixel."""
        token = token.strip()
        if token.startswith("#"):
            el = self._element(token, screen)
            return el["center"] if el else None
        if screen is None:
            return None
        nx, ny = (int(v) for v in token.split(","))
        return screen.to_screen(nx, ny)

    @staticmethod
    def _canvas(x: int, y: int) -> Tuple[int, int]:
        vx, vy = _virtual_origin()
        return x - vx, y - vy

    def _schedule(self, fn) -> None:
        self._root.after(0, fn)

    # ── Handlers ────────────────────────────────────────────────────────────

    def _handle_element(self, text: str) -> None:
        """[ELEMENT:label:app] — accessibility lookup by name."""
        if self._ui_locator is None:
            return
        for match in _RE_ELEMENT.finditer(text):
            label = match.group(1).strip()
            app = match.group(2).strip() or None

            def _dispatch(lbl=label, ap=app):
                result = self._ui_locator.find_element_by_label(lbl, ap)
                if not result:
                    return
                l, t = self._canvas(result.left, result.top)
                r, b = self._canvas(result.right, result.bottom)
                self._schedule(lambda: (
                    self._overlay.animate_point_to(result.center_x, result.center_y, lbl),
                    self._overlay.draw_bounding_box(l, t, r, b, lbl),
                ))

            threading.Thread(target=_dispatch, daemon=True).start()

    def _handle_point(self, text: str) -> None:
        """[POINT|GUIDE:x,y|#id:label:screenN] — only the first one is used."""
        match = _RE_POINT.search(text)
        if not match:
            return
        guide = match.group(1).upper() == "GUIDE"
        token, label, scr = match.group(2), match.group(3), match.group(4)
        label, label_scr = _split_label(label)
        screen = self._screen(int(scr) if scr else label_scr)
        target = self._resolve(token, screen)
        if target is None:
            return
        el = self._element(token, screen) if token.startswith("#") else None
        label = label or (el["name"] if el else "") or "here"
        print(f"[TagRouter] {'GUIDE' if guide else 'POINT'} {token} -> screen px {target} '{label}'")
        self._schedule(lambda: self._overlay.animate_point_to(target[0], target[1], label))
        if el:  # outline the real control so the user sees exactly what is meant
            l, t = self._canvas(*el["rect"][:2])
            r, b = self._canvas(*el["rect"][2:])
            self._schedule(lambda: self._overlay.draw_bounding_box(l, t, r, b, ""))
        callback = self.on_guide if guide else self.on_point
        if callback:
            rect = tuple(el["rect"]) if el else None
            try:
                callback(target, rect, label)
            except Exception as err:
                print(f"[TagRouter] on_point failed: {err}")

    def _handle_actions(self, text: str) -> None:
        """Clicks, drags, typing, keys, opening sites/apps and waits, queued in
        the exact order they appear so multi-step tasks happen step by step."""
        from core import actions

        for m in _RE_ACTION.finditer(text):
            kind, arg = m.group(1).upper(), m.group(2).strip()
            if kind in ("CLICK", "RCLICK", "DCLICK", "DRAG", "SCROLL") and getattr(self, "_stale", False):
                print(f"[TagRouter] {kind}:{arg} skipped: the screen changed earlier in this reply")
                self.dropped_stale = True
                continue
            if kind == "OPEN" or (kind == "KEY" and _changes_screen(arg)):
                self._stale = True
            if kind in ("CLICK", "RCLICK", "DCLICK"):
                pm = re.fullmatch(_P + _SCR, arg)
                if not pm or self._clicker is None:
                    continue
                screen = self._screen(int(pm.group(2)) if pm.group(2) else None)
                target = self._resolve(pm.group(1), screen)
                if target is None:
                    continue
                print(f"[TagRouter] {kind} {pm.group(1)} -> screen px {target}")
                fn = {"CLICK": self._clicker.click, "RCLICK": self._clicker.right_click,
                      "DCLICK": self._clicker.double_click}[kind]
                self.actions.put(kind, lambda f=fn, p=target: f(*p), settle=0.35)
            elif kind == "DRAG":
                pm = re.fullmatch(_P + ":" + _P + _SCR, arg)
                if not pm or self._clicker is None:
                    continue
                screen = self._screen(int(pm.group(3)) if pm.group(3) else None)
                a, b = self._resolve(pm.group(1), screen), self._resolve(pm.group(2), screen)
                if a is None or b is None:
                    continue
                print(f"[TagRouter] DRAG {a} -> {b}")
                self.actions.put("DRAG", lambda a=a, b=b: self._clicker.drag(a[0], a[1], b[0], b[1]),
                                 settle=0.35)
            elif kind == "TYPE" and arg:
                self.actions.put("TYPE", lambda t=m.group(2): actions.type_text(t), settle=0.2)
            elif kind == "KEY" and arg:
                self.actions.put("KEY", lambda k=arg: actions.press_keys(k), settle=0.4)
            elif kind == "OPEN" and arg and arg.lower() != "none":
                # give the browser / app time to come up before the next step
                self.actions.put("OPEN", lambda t=arg: actions.open_target(t), settle=2.5)
            elif kind == "SCROLL":
                pm = re.fullmatch(_P + r"\s*:\s*(-?\d+)" + _SCR, arg)
                if not pm:
                    continue
                screen = self._screen(int(pm.group(3)) if pm.group(3) else None)
                target = self._resolve(pm.group(1), screen)
                if target is None:
                    continue
                notches = max(-30, min(30, int(pm.group(2))))
                print(f"[TagRouter] SCROLL {notches} at {target}")
                self.actions.put("SCROLL", lambda p=target, n=notches: actions.scroll(p[0], p[1], n),
                                 settle=0.5)
            elif kind == "WAIT":
                try:
                    ms = min(max(int(re.sub(r"\D", "", arg) or 1000), 0), 10000)
                except ValueError:
                    ms = 1000
                self.actions.put("WAIT", lambda: None, settle=ms / 1000)

    def _handle_boxes(self, text: str) -> None:
        """[BOX:x1,y1:x2,y2:label] or [BOX:#id:label]"""
        for m in _RE_BOX.finditer(text):
            label, scr = _split_label(m.group(4))
            screen = self._screen(scr)
            if m.group(1):
                el = self._element(m.group(1), screen)
                if not el:
                    continue
                rect = el["rect"]
                label = label or el["name"]
            else:
                a = self._resolve(m.group(2), screen)
                b = self._resolve(m.group(3), screen)
                if a is None or b is None:
                    continue
                rect = (*a, *b)
            l, t = self._canvas(rect[0], rect[1])
            r, b2 = self._canvas(rect[2], rect[3])
            print(f"[TagRouter] BOX -> canvas {l},{t}:{r},{b2} '{label}'")
            self._schedule(lambda l=l, t=t, r=r, b=b2, lbl=label:
                           self._overlay.draw_bounding_box(l, t, r, b, lbl))

    def _handle_circle(self, text: str) -> None:
        """[CIRCLE:P:radius:label]"""
        for m in _RE_CIRCLE.finditer(text):
            label, scr = _split_label(m.group(3))
            screen = self._screen(scr)
            center = self._resolve(m.group(1), screen)
            if center is None or screen is None:
                continue
            radius = int(int(m.group(2)) / 1000.0 * min(screen.display_width, screen.display_height))
            cx, cy = self._canvas(*center)
            self._schedule(lambda x=cx, y=cy, r=radius, lbl=label:
                           self._overlay.draw_circle(x, y, r, label=lbl))

    def _handle_arrow_line(self, text: str) -> None:
        """[ARROW:P:P:label] and [LINE:P:P:label]"""
        for m in _RE_ARROWLINE.finditer(text):
            kind = m.group(1).upper()
            label, scr = _split_label(m.group(4))
            screen = self._screen(scr)
            a = self._resolve(m.group(2), screen)
            b = self._resolve(m.group(3), screen)
            if a is None or b is None:
                continue
            (x1, y1), (x2, y2) = self._canvas(*a), self._canvas(*b)
            draw = self._overlay.draw_arrow if kind == "ARROW" else self._overlay.draw_line
            self._schedule(lambda d=draw, x1=x1, y1=y1, x2=x2, y2=y2, lbl=label:
                           d(x1, y1, x2, y2, label=lbl))

    def _handle_highlight(self, text: str) -> None:
        """[HIGHLIGHT:P:P]"""
        for m in _RE_HIGHLIGHT.finditer(text):
            scr = m.group(3)
            screen = self._screen(int(scr) if scr else None)
            a = self._resolve(m.group(1), screen)
            b = self._resolve(m.group(2), screen)
            if a is None or b is None:
                continue
            (x1, y1), (x2, y2) = self._canvas(*a), self._canvas(*b)
            self._schedule(lambda x1=x1, y1=y1, x2=x2, y2=y2:
                           self._overlay.draw_highlight(x1, y1, x2, y2))

    def _handle_graph(self, text: str) -> None:
        """[GRAPH:expression:xmin:xmax:title]"""
        if self._graph_renderer is None:
            return
        for match in _RE_GRAPH.finditer(text):
            expr = match.group(1).strip()
            try:
                x_min, x_max = float(match.group(2)), float(match.group(3))
            except ValueError:
                x_min, x_max = -10.0, 10.0
            title = match.group(4).strip()

            def _render(e=expr, mn=x_min, mx=x_max, t=title):
                try:
                    path = self._graph_renderer.render_equation(e, mn, mx, t)
                    self._schedule(lambda p=path: self._overlay.display_image_on_overlay(p))
                except Exception as err:
                    print(f"[TagRouter] GRAPH render failed: {err}")

            threading.Thread(target=_render, daemon=True).start()

    def _handle_graphs(self, text: str) -> None:
        """[GRAPHS:expr1|expr2|...:xmin:xmax:title]"""
        if self._graph_renderer is None:
            return
        for match in _RE_GRAPHS.finditer(text):
            exprs = [e.strip() for e in match.group(1).split("|") if e.strip()]
            try:
                x_min, x_max = float(match.group(2)), float(match.group(3))
            except ValueError:
                x_min, x_max = -10.0, 10.0
            title = match.group(4).strip()

            def _render(es=exprs, mn=x_min, mx=x_max, t=title):
                try:
                    path = self._graph_renderer.render_multi(es, mn, mx, t)
                    self._schedule(lambda p=path: self._overlay.display_image_on_overlay(p))
                except Exception as err:
                    print(f"[TagRouter] GRAPHS render failed: {err}")

            threading.Thread(target=_render, daemon=True).start()

    def _handle_mapbounds(self, text: str) -> None:
        """
        [MAPBOUNDS:lat_min,lat_max,lon_min,lon_max:x,y,w,h] — the map's region
        is in the same 0–1000 space; stored as overlay-canvas pixels.
        """
        for match in _RE_MAPBOUNDS.finditer(text):
            try:
                bounds = list(map(float, match.group(1).split(",")))
                nx, ny, nw, nh = map(int, match.group(2).split(","))
            except ValueError:
                continue
            screen = self._screen(None)
            if len(bounds) != 4 or screen is None:
                continue
            x1, y1 = self._canvas(*screen.to_screen(nx, ny))
            x2, y2 = self._canvas(*screen.to_screen(nx + nw, ny + nh))
            self._pending_mapbounds = (bounds, [x1, y1, x2 - x1, y2 - y1])
            print(f"[TagRouter] MAPBOUNDS stored: {self._pending_mapbounds}")

    def _handle_route(self, text: str) -> None:
        """[ROUTE:origin:destination]"""
        if self._map_router is None:
            return
        for match in _RE_ROUTE.finditer(text):
            origin, destination = match.group(1).strip(), match.group(2).strip()
            mapbounds, self._pending_mapbounds = self._pending_mapbounds, None

            def _fetch_and_draw(orig=origin, dest=destination, mb=mapbounds):
                try:
                    waypoints_gps = self._map_router.get_route(orig, dest)
                    if not mb:
                        print("[TagRouter] ROUTE without MAPBOUNDS — cannot project to screen.")
                        return
                    from core.map_projector import MapProjector
                    bounds, region = mb
                    projector = MapProjector(*bounds, *region)
                    pts = [projector.project(lat, lon) for lat, lon in waypoints_gps]
                    self._schedule(lambda wp=pts: self._overlay.draw_route(wp))
                except Exception as err:
                    print(f"[TagRouter] ROUTE failed: {err}")

            threading.Thread(target=_fetch_and_draw, daemon=True).start()

    def _handle_clear(self, text: str) -> None:
        """[CLEAR:all|boxes|graphs|route|annotations]"""
        for match in _RE_CLEAR.finditer(text):
            scope = match.group(1).strip().lower()
            overlay = self._overlay

            def _clear(s=scope):
                if s in ("all", "boxes"):
                    overlay.clear_bounding_boxes()
                if s in ("all", "graphs"):
                    overlay.clear_graphs()
                if s in ("all", "route"):
                    overlay.clear_route()
                if s in ("all", "annotations"):
                    overlay.clear_annotations()

            self._schedule(_clear)
