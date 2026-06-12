"""
tag_router.py — Central dispatcher for Phase 3 structured AI response tags.

FIXES (v2):
- All coordinate tags now use the SAME 0-1000 normalized space as [POINT] tags.
  The AI is prompted with screen dimensions so it can emit normalized coords.
  tag_router converts them to real screen pixels before dispatch.
- Partial/truncated tags are recovered: if the response was cut off before the
  closing ], we attempt a lenient match so the action still fires.
- max_tokens raised to 2048 in gemini_api.py to reduce truncation risk.
- Debug logging added so you can see exactly what tags are found/missed.

Supported tags (all coordinates 0–1000 normalized unless marked PIXELS)
--------------
POINTING & CLICKING
  [POINT:x,y:label]              — animate cursor to normalized coordinates
  [CLICK:x,y]                    — left-click
  [RCLICK:x,y]                   — right-click
  [DCLICK:x,y]                   — double-click
  [DRAG:x1,y1:x2,y2]             — drag
  [ELEMENT:label:app]            — accessibility-tree lookup (no coords)

BOUNDING BOXES
  [BOX:x1,y1:x2,y2:label]

GRAPHS
  [GRAPH:expression:xmin:xmax:title]
  [GRAPHS:expr1|expr2|...:xmin:xmax:title]

MAP PATHS
  [MAPBOUNDS:lat_min,lat_max,lon_min,lon_max:px,py,pw,ph]
  [ROUTE:origin:destination]

FREEHAND ANNOTATION
  [CIRCLE:cx,cy:radius:label]
  [ARROW:x1,y1:x2,y2:label]
  [HIGHLIGHT:x1,y1:x2,y2]
  [LINE:x1,y1:x2,y2:label]

CLEAR
  [CLEAR:all|boxes|graphs|route|annotations]
"""

from __future__ import annotations

import ctypes
import re
import threading
from typing import Optional

# ── Compiled tag patterns ────────────────────────────────────────────────────
# NOTE: labels / trailing fields use [^\]]* so a missing ] is caught by the
#       lenient fallback below.

_RE_POINT      = re.compile(r"\[POINT:(\d+),(\d+):([^\]]+)\]")
_RE_CLICK      = re.compile(r"\[CLICK:(\d+),(\d+)\]")
_RE_RCLICK     = re.compile(r"\[RCLICK:(\d+),(\d+)\]")
_RE_DCLICK     = re.compile(r"\[DCLICK:(\d+),(\d+)\]")
_RE_DRAG       = re.compile(r"\[DRAG:(\d+),(\d+):(\d+),(\d+)\]")
_RE_ELEMENT    = re.compile(r"\[ELEMENT:([^:]+):([^\]]*)\]")
_RE_BOX        = re.compile(r"\[BOX:(\d+),(\d+):(\d+),(\d+):([^\]]*)\]")
_RE_GRAPH      = re.compile(r"\[GRAPH:([^:]+):([^:]+):([^:]+):([^\]]*)\]")
_RE_GRAPHS     = re.compile(r"\[GRAPHS:([^:]+):([^:]+):([^:]+):([^\]]*)\]")
_RE_ROUTE      = re.compile(r"\[ROUTE:([^:]+):([^\]]+)\]")
_RE_MAPBOUNDS  = re.compile(r"\[MAPBOUNDS:([\d.,\-]+):([\d,]+)\]")
_RE_CIRCLE     = re.compile(r"\[CIRCLE:(\d+),(\d+):(\d+):([^\]]*)\]")
_RE_ARROW      = re.compile(r"\[ARROW:(\d+),(\d+):(\d+),(\d+):([^\]]*)\]")
_RE_HIGHLIGHT  = re.compile(r"\[HIGHLIGHT:(\d+),(\d+):(\d+),(\d+)\]")
_RE_LINE       = re.compile(r"\[LINE:(\d+),(\d+):(\d+),(\d+):([^\]]*)\]")
_RE_CLEAR      = re.compile(r"\[CLEAR:([^\]]+)\]")

# Lenient patterns that match even if the closing ] is missing / cut off.
# These are tried only when the strict pattern finds nothing.
_RE_ARROW_LENIENT     = re.compile(r"\[ARROW:(\d+),(\d+):(\d+),(\d+):([^\[\n]*)")
_RE_CLICK_LENIENT     = re.compile(r"\[CLICK:(\d+),(\d+)")
_RE_RCLICK_LENIENT    = re.compile(r"\[RCLICK:(\d+),(\d+)")
_RE_DCLICK_LENIENT    = re.compile(r"\[DCLICK:(\d+),(\d+)")
_RE_BOX_LENIENT       = re.compile(r"\[BOX:(\d+),(\d+):(\d+),(\d+):([^\[\n]*)")
_RE_CIRCLE_LENIENT    = re.compile(r"\[CIRCLE:(\d+),(\d+):(\d+):([^\[\n]*)")
_RE_DRAG_LENIENT      = re.compile(r"\[DRAG:(\d+),(\d+):(\d+),(\d+)")
_RE_LINE_LENIENT      = re.compile(r"\[LINE:(\d+),(\d+):(\d+),(\d+):([^\[\n]*)")
_RE_HIGHLIGHT_LENIENT = re.compile(r"\[HIGHLIGHT:(\d+),(\d+):(\d+),(\d+)")


def _get_screen_size() -> tuple[int, int]:
    """Return (width, height) of the virtual screen in logical pixels."""
    try:
        w = ctypes.windll.user32.GetSystemMetrics(78)  # SM_CXVIRTUALSCREEN
        h = ctypes.windll.user32.GetSystemMetrics(79)  # SM_CYVIRTUALSCREEN
        if w > 0 and h > 0:
            return w, h
    except Exception:
        pass
    try:
        w = ctypes.windll.user32.GetSystemMetrics(0)   # SM_CXSCREEN
        h = ctypes.windll.user32.GetSystemMetrics(1)   # SM_CYSCREEN
        if w > 0 and h > 0:
            return w, h
    except Exception:
        pass
    return 1920, 1080  # safe fallback


def _norm_to_px(nx: int, ny: int) -> tuple[int, int]:
    """
    Convert 0-1000 normalized coordinates to absolute screen pixels.

    The AI uses the same 0-1000 space for ALL coordinate tags (matching
    the [POINT] convention).  This function scales them to the actual
    virtual-screen resolution so clicks/draws land in the right place.
    """
    sw, sh = _get_screen_size()
    px = int(nx / 1000.0 * sw)
    py = int(ny / 1000.0 * sh)
    return px, py


class TagRouter:
    """
    Parses structured tags from an AI response and dispatches actions.

    All overlay calls are scheduled via ``root.after(0, …)`` so they run on
    the tkinter main thread.  Clicker and network operations (ROUTE) run on
    background daemon threads to avoid blocking the UI.
    """

    def __init__(self, root, overlay, clicker, ui_locator, graph_renderer, map_router) -> None:
        self._root = root
        self._overlay = overlay
        self._clicker = clicker
        self._ui_locator = ui_locator
        self._graph_renderer = graph_renderer
        self._map_router = map_router
        self._pending_mapbounds: Optional[tuple] = None

    # ── Public interface ─────────────────────────────────────────────────────

    def process(self, text: str) -> None:
        """
        Parse every tag in *text* and dispatch the corresponding action.
        Safe to call from any thread.
        """
        # Debug: show what tags are present in the response
        import re as _re
        found_tags = _re.findall(r'\[[A-Z]+[^\n]*', text)
        if found_tags:
            print(f"[TagRouter] Tags found in response:")
            for t in found_tags:
                print(f"  → {t[:80]}")
        else:
            print("[TagRouter] No tags found in response text.")

        self._handle_element(text)
        self._handle_point(text)
        self._handle_clicks(text)
        self._handle_boxes(text)
        self._handle_graph(text)
        self._handle_graphs(text)
        self._handle_mapbounds(text)
        self._handle_route(text)
        self._handle_circle(text)
        self._handle_arrow(text)
        self._handle_highlight(text)
        self._handle_line(text)
        self._handle_clear(text)

    # ── Private helpers ──────────────────────────────────────────────────────

    def _schedule(self, fn) -> None:
        self._root.after(0, fn)

    # ── Handlers ────────────────────────────────────────────────────────────

    def _handle_element(self, text: str) -> None:
        """[ELEMENT:label:app]"""
        for match in _RE_ELEMENT.finditer(text):
            label = match.group(1).strip()
            app   = match.group(2).strip() or None

            def _dispatch(lbl=label, ap=app):
                result = self._ui_locator.find_element_by_label(lbl, ap)
                if result:
                    self._schedule(
                        lambda r=result, l=lbl: (
                            self._overlay.animate_point_to(r.center_x, r.center_y, l),
                            self._overlay.draw_bounding_box(r.left, r.top, r.right, r.bottom, l),
                        )
                    )

            threading.Thread(target=_dispatch, daemon=True).start()

    def _handle_point(self, text: str) -> None:
        """[POINT:x,y:label] — normalized 0-1000 coords."""
        for match in _RE_POINT.finditer(text):
            nx, ny = int(match.group(1)), int(match.group(2))
            label  = match.group(3).strip()
            px, py = _norm_to_px(nx, ny)
            print(f"[TagRouter] POINT {nx},{ny} → screen {px},{py} label='{label}'")
            self._schedule(lambda cx=px, cy=py, lbl=label: self._overlay.animate_point_to(cx, cy, lbl))

    def _handle_clicks(self, text: str) -> None:
        """[CLICK], [RCLICK], [DCLICK], [DRAG]"""
        
        def _before_click():
            """Pause overlay navigation so it doesn't fight pyautogui.moveTo."""
            if self._overlay is not None:
                self._overlay.pause_navigation()

        # CLICK
        matches = list(_RE_CLICK.finditer(text))
        if not matches:
            matches = list(_RE_CLICK_LENIENT.finditer(text))
        for m in matches:
            nx, ny = int(m.group(1)), int(m.group(2))
            px, py = _norm_to_px(nx, ny)
            print(f"[TagRouter] CLICK {nx},{ny} → screen {px},{py}")
            def _do_click(cx=px, cy=py):
                self._schedule(_before_click)
                import time; time.sleep(0.05)
                self._clicker.click(cx, cy)
            threading.Thread(target=_do_click, daemon=True).start()

        # RCLICK
        matches = list(_RE_RCLICK.finditer(text))
        if not matches:
            matches = list(_RE_RCLICK_LENIENT.finditer(text))
        for m in matches:
            nx, ny = int(m.group(1)), int(m.group(2))
            px, py = _norm_to_px(nx, ny)
            print(f"[TagRouter] RCLICK {nx},{ny} → screen {px},{py}")
            def _do_rclick(cx=px, cy=py):
                self._schedule(_before_click)
                import time; time.sleep(0.05)
                self._clicker.right_click(cx, cy)
            threading.Thread(target=_do_rclick, daemon=True).start()

        # DCLICK
        matches = list(_RE_DCLICK.finditer(text))
        if not matches:
            matches = list(_RE_DCLICK_LENIENT.finditer(text))
        for m in matches:
            nx, ny = int(m.group(1)), int(m.group(2))
            px, py = _norm_to_px(nx, ny)
            print(f"[TagRouter] DCLICK {nx},{ny} → screen {px},{py}")
            def _do_dclick(cx=px, cy=py):
                self._schedule(_before_click)
                import time; time.sleep(0.05)
                self._clicker.double_click(cx, cy)
            threading.Thread(target=_do_dclick, daemon=True).start()

        # DRAG
        matches = list(_RE_DRAG.finditer(text))
        if not matches:
            matches = list(_RE_DRAG_LENIENT.finditer(text))
        for m in matches:
            nx1, ny1 = int(m.group(1)), int(m.group(2))
            nx2, ny2 = int(m.group(3)), int(m.group(4))
            px1, py1 = _norm_to_px(nx1, ny1)
            px2, py2 = _norm_to_px(nx2, ny2)
            print(f"[TagRouter] DRAG {nx1},{ny1}→{nx2},{ny2} → screen {px1},{py1}→{px2},{py2}")
            def _do_drag(ax=px1, ay=py1, bx=px2, by=py2):
                self._schedule(_before_click)
                import time; time.sleep(0.05)
                self._clicker.drag(ax, ay, bx, by)
            threading.Thread(target=_do_drag, daemon=True).start()

    def _handle_boxes(self, text: str) -> None:
        """[BOX:x1,y1:x2,y2:label]"""
        matches = list(_RE_BOX.finditer(text))
        if not matches:
            matches = list(_RE_BOX_LENIENT.finditer(text))
        for m in matches:
            nx1, ny1 = int(m.group(1)), int(m.group(2))
            nx2, ny2 = int(m.group(3)), int(m.group(4))
            label    = m.group(5).strip()
            px1, py1 = _norm_to_px(nx1, ny1)
            px2, py2 = _norm_to_px(nx2, ny2)
            print(f"[TagRouter] BOX {nx1},{ny1}:{nx2},{ny2} → screen {px1},{py1}:{px2},{py2} label='{label}'")
            self._schedule(
                lambda ax=px1, ay=py1, bx=px2, by=py2, lbl=label:
                    self._overlay.draw_bounding_box(ax, ay, bx, by, lbl)
            )

    def _handle_graph(self, text: str) -> None:
        """[GRAPH:expression:xmin:xmax:title]"""
        for match in _RE_GRAPH.finditer(text):
            expr  = match.group(1).strip()
            try:
                x_min = float(match.group(2).strip())
                x_max = float(match.group(3).strip())
            except ValueError:
                x_min, x_max = -10.0, 10.0
            title = match.group(4).strip()
            print(f"[TagRouter] GRAPH expr='{expr}' [{x_min},{x_max}] title='{title}'")

            def _render(e=expr, mn=x_min, mx=x_max, t=title):
                try:
                    path = self._graph_renderer.render_equation(e, mn, mx, t)
                    self._schedule(lambda p=path: self._overlay.display_image_on_overlay(p))
                except Exception as err:
                    print(f"[TagRouter] GRAPH render failed: {err}")

            threading.Thread(target=_render, daemon=True).start()

    def _handle_graphs(self, text: str) -> None:
        """[GRAPHS:expr1|expr2|...:xmin:xmax:title]"""
        for match in _RE_GRAPHS.finditer(text):
            exprs = [e.strip() for e in match.group(1).split("|") if e.strip()]
            try:
                x_min = float(match.group(2).strip())
                x_max = float(match.group(3).strip())
            except ValueError:
                x_min, x_max = -10.0, 10.0
            title = match.group(4).strip()
            print(f"[TagRouter] GRAPHS exprs={exprs} [{x_min},{x_max}] title='{title}'")

            def _render(es=exprs, mn=x_min, mx=x_max, t=title):
                try:
                    path = self._graph_renderer.render_multi(es, mn, mx, t)
                    self._schedule(lambda p=path: self._overlay.display_image_on_overlay(p))
                except Exception as err:
                    print(f"[TagRouter] GRAPHS render failed: {err}")

            threading.Thread(target=_render, daemon=True).start()

    def _handle_mapbounds(self, text: str) -> None:
        """[MAPBOUNDS:...] — store GPS/screen region for next ROUTE tag."""
        for match in _RE_MAPBOUNDS.finditer(text):
            try:
                bounds = list(map(float, match.group(1).split(",")))
                region = list(map(int, match.group(2).split(",")))
                if len(bounds) == 4 and len(region) == 4:
                    self._pending_mapbounds = (bounds, region)
                    print(f"[TagRouter] MAPBOUNDS stored: bounds={bounds} region={region}")
            except ValueError:
                pass

    def _handle_route(self, text: str) -> None:
        """[ROUTE:origin:destination]"""
        for match in _RE_ROUTE.finditer(text):
            origin      = match.group(1).strip()
            destination = match.group(2).strip()
            mapbounds   = self._pending_mapbounds
            self._pending_mapbounds = None
            print(f"[TagRouter] ROUTE '{origin}' → '{destination}'")

            def _fetch_and_draw(orig=origin, dest=destination, mb=mapbounds):
                try:
                    waypoints_gps = self._map_router.get_route(orig, dest)
                    if mb:
                        from core.map_projector import MapProjector
                        bounds, region = mb
                        projector = MapProjector(
                            bounds[0], bounds[1], bounds[2], bounds[3],
                            region[0], region[1], region[2], region[3],
                        )
                        waypoints_screen = [projector.project(lat, lon) for lat, lon in waypoints_gps]
                        self._schedule(lambda wp=waypoints_screen: self._overlay.draw_route(wp))
                    else:
                        print("[TagRouter] ROUTE tag found but no MAPBOUNDS — cannot project to screen.")
                except Exception as err:
                    print(f"[TagRouter] ROUTE failed: {err}")

            threading.Thread(target=_fetch_and_draw, daemon=True).start()

    def _handle_circle(self, text: str) -> None:
        """[CIRCLE:cx,cy:radius:label]"""
        matches = list(_RE_CIRCLE.finditer(text))
        if not matches:
            matches = list(_RE_CIRCLE_LENIENT.finditer(text))
        for m in matches:
            ncx, ncy = int(m.group(1)), int(m.group(2))
            # radius is also in normalized space (0-1000 of the shorter screen dimension)
            sw, sh   = _get_screen_size()
            radius   = int(int(m.group(3)) / 1000.0 * min(sw, sh))
            label    = m.group(4).strip()
            px, py   = _norm_to_px(ncx, ncy)
            print(f"[TagRouter] CIRCLE center={ncx},{ncy} → screen {px},{py} r={radius} label='{label}'")
            self._schedule(
                lambda x=px, y=py, r=radius, lbl=label:
                    self._overlay.draw_circle(x, y, r, label=lbl)
            )

    def _handle_arrow(self, text: str) -> None:
        """[ARROW:x1,y1:x2,y2:label]"""
        matches = list(_RE_ARROW.finditer(text))
        if not matches:
            # Lenient: accept truncated tag (missing closing ])
            matches = list(_RE_ARROW_LENIENT.finditer(text))
            if matches:
                print(f"[TagRouter] ARROW: strict match failed, lenient match succeeded ({len(matches)} tag(s))")

        for m in matches:
            nx1, ny1 = int(m.group(1)), int(m.group(2))
            nx2, ny2 = int(m.group(3)), int(m.group(4))
            label    = m.group(5).strip() if m.lastindex and m.lastindex >= 5 else ""
            px1, py1 = _norm_to_px(nx1, ny1)
            px2, py2 = _norm_to_px(nx2, ny2)
            print(f"[TagRouter] ARROW {nx1},{ny1}→{nx2},{ny2} → screen {px1},{py1}→{px2},{py2} label='{label}'")
            self._schedule(
                lambda ax=px1, ay=py1, bx=px2, by=py2, lbl=label:
                    self._overlay.draw_arrow(ax, ay, bx, by, label=lbl)
            )

    def _handle_highlight(self, text: str) -> None:
        """[HIGHLIGHT:x1,y1:x2,y2]"""
        matches = list(_RE_HIGHLIGHT.finditer(text))
        if not matches:
            matches = list(_RE_HIGHLIGHT_LENIENT.finditer(text))
        for m in matches:
            nx1, ny1 = int(m.group(1)), int(m.group(2))
            nx2, ny2 = int(m.group(3)), int(m.group(4))
            px1, py1 = _norm_to_px(nx1, ny1)
            px2, py2 = _norm_to_px(nx2, ny2)
            print(f"[TagRouter] HIGHLIGHT {nx1},{ny1}:{nx2},{ny2} → screen {px1},{py1}:{px2},{py2}")
            self._schedule(
                lambda ax=px1, ay=py1, bx=px2, by=py2:
                    self._overlay.draw_highlight(ax, ay, bx, by)
            )

    def _handle_line(self, text: str) -> None:
        """[LINE:x1,y1:x2,y2:label]"""
        matches = list(_RE_LINE.finditer(text))
        if not matches:
            matches = list(_RE_LINE_LENIENT.finditer(text))
        for m in matches:
            nx1, ny1 = int(m.group(1)), int(m.group(2))
            nx2, ny2 = int(m.group(3)), int(m.group(4))
            label    = m.group(5).strip() if m.lastindex and m.lastindex >= 5 else ""
            px1, py1 = _norm_to_px(nx1, ny1)
            px2, py2 = _norm_to_px(nx2, ny2)
            print(f"[TagRouter] LINE {nx1},{ny1}→{nx2},{ny2} → screen {px1},{py1}→{px2},{py2} label='{label}'")
            self._schedule(
                lambda ax=px1, ay=py1, bx=px2, by=py2, lbl=label:
                    self._overlay.draw_line(ax, ay, bx, by, label=lbl)
            )

    def _handle_clear(self, text: str) -> None:
        """[CLEAR:scope]"""
        for match in _RE_CLEAR.finditer(text):
            scope   = match.group(1).strip().lower()
            overlay = self._overlay
            print(f"[TagRouter] CLEAR scope='{scope}'")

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