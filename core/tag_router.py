"""
tag_router.py — Central dispatcher for Phase 3 structured AI response tags.

The AI embeds structured tags in its text responses.  This module parses
every tag using pre-compiled regex patterns and dispatches the corresponding
action to the overlay, clicker, graph renderer, or map router.

Supported tags
--------------
POINTING & CLICKING
  [POINT:x,y:label]              — animate cursor to screen coordinates
  [CLICK:x,y]                    — left-click at coordinates
  [RCLICK:x,y]                   — right-click at coordinates
  [DCLICK:x,y]                   — double-click at coordinates
  [DRAG:x1,y1:x2,y2]             — drag from point to point
  [ELEMENT:label:app]            — find element via accessibility tree (pywinauto)

BOUNDING BOXES
  [BOX:x1,y1:x2,y2:label]        — draw a labelled transparent bounding box

GRAPHS
  [GRAPH:expression:xmin:xmax:title]           — plot single equation
  [GRAPHS:expr1|expr2|...:xmin:xmax:title]     — plot multiple equations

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

import re
import threading
from typing import Optional

# ── Compiled tag patterns ────────────────────────────────────────────────────

_RE_POINT = re.compile(r"\[POINT:(\d+),(\d+):([^\]]+)\]")
_RE_CLICK = re.compile(r"\[CLICK:(\d+),(\d+)\]")
_RE_RCLICK = re.compile(r"\[RCLICK:(\d+),(\d+)\]")
_RE_DCLICK = re.compile(r"\[DCLICK:(\d+),(\d+)\]")
_RE_DRAG = re.compile(r"\[DRAG:(\d+),(\d+):(\d+),(\d+)\]")
_RE_ELEMENT = re.compile(r"\[ELEMENT:([^:]+):([^\]]*)\]")
_RE_BOX = re.compile(r"\[BOX:(\d+),(\d+):(\d+),(\d+):([^\]]*)\]")
_RE_GRAPH = re.compile(r"\[GRAPH:([^:]+):([^:]+):([^:]+):([^\]]*)\]")
_RE_GRAPHS = re.compile(r"\[GRAPHS:([^:]+):([^:]+):([^:]+):([^\]]*)\]")
_RE_ROUTE = re.compile(r"\[ROUTE:([^:]+):([^\]]+)\]")
_RE_MAPBOUNDS = re.compile(r"\[MAPBOUNDS:([\d.,\-]+):([\d,]+)\]")
_RE_CIRCLE = re.compile(r"\[CIRCLE:(\d+),(\d+):(\d+):([^\]]*)\]")
_RE_ARROW = re.compile(r"\[ARROW:(\d+),(\d+):(\d+),(\d+):([^\]]*)\]")
_RE_HIGHLIGHT = re.compile(r"\[HIGHLIGHT:(\d+),(\d+):(\d+),(\d+)\]")
_RE_LINE = re.compile(r"\[LINE:(\d+),(\d+):(\d+),(\d+):([^\]]*)\]")
_RE_CLEAR = re.compile(r"\[CLEAR:([^\]]+)\]")


class TagRouter:
    """
    Parses structured tags from an AI response and dispatches actions.

    All overlay calls are scheduled via ``root.after(0, …)`` so they run on
    the tkinter main thread.  Clicker and network operations (ROUTE) run on
    background daemon threads to avoid blocking the UI.

    Parameters
    ----------
    root:           tkinter root used for thread-safe scheduling.
    overlay:        OverlayWindow instance.
    clicker:        Clicker instance (pyautogui wrapper).
    ui_locator:     UILocator instance (pywinauto wrapper).
    graph_renderer: GraphRenderer instance.
    map_router:     MapRouter instance.
    """

    def __init__(
        self,
        root,
        overlay,
        clicker,
        ui_locator,
        graph_renderer,
        map_router,
    ) -> None:
        self._root = root
        self._overlay = overlay
        self._clicker = clicker
        self._ui_locator = ui_locator
        self._graph_renderer = graph_renderer
        self._map_router = map_router

        # Stores the last [MAPBOUNDS] payload until a [ROUTE] tag is processed
        self._pending_mapbounds: Optional[tuple] = None

    # ── Public interface ─────────────────────────────────────────────────────

    def process(self, text: str) -> None:
        """
        Parse every tag in *text* and dispatch the corresponding action.

        Safe to call from any thread — all tkinter mutations are deferred via
        ``root.after()``.
        """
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

    # ── Private dispatchers ──────────────────────────────────────────────────

    def _schedule(self, fn) -> None:
        """Schedule *fn* on the tkinter main thread."""
        self._root.after(0, fn)

    def _handle_element(self, text: str) -> None:
        """[ELEMENT:label:app] — accessibility-tree lookup, most accurate."""
        for match in _RE_ELEMENT.finditer(text):
            label = match.group(1).strip()
            app = match.group(2).strip() or None

            def _dispatch(lbl=label, ap=app):
                result = self._ui_locator.find_element_by_label(lbl, ap)
                if result:
                    self._schedule(
                        lambda r=result, l=lbl: (
                            self._overlay.animate_point_to(r.center_x, r.center_y, l),
                            self._overlay.draw_bounding_box(
                                r.left, r.top, r.right, r.bottom, l
                            ),
                        )
                    )

            threading.Thread(target=_dispatch, daemon=True).start()

    def _handle_point(self, text: str) -> None:
        """[POINT:x,y:label] — fly cursor to screen coordinates."""
        for match in _RE_POINT.finditer(text):
            x, y = int(match.group(1)), int(match.group(2))
            label = match.group(3).strip()
            self._schedule(lambda cx=x, cy=y, lbl=label: self._overlay.animate_point_to(cx, cy, lbl))

    def _handle_clicks(self, text: str) -> None:
        """[CLICK], [RCLICK], [DCLICK], [DRAG] — synthetic mouse actions."""
        for match in _RE_CLICK.finditer(text):
            x, y = int(match.group(1)), int(match.group(2))
            threading.Thread(
                target=lambda cx=x, cy=y: self._clicker.click(cx, cy),
                daemon=True,
            ).start()

        for match in _RE_RCLICK.finditer(text):
            x, y = int(match.group(1)), int(match.group(2))
            threading.Thread(
                target=lambda cx=x, cy=y: self._clicker.right_click(cx, cy),
                daemon=True,
            ).start()

        for match in _RE_DCLICK.finditer(text):
            x, y = int(match.group(1)), int(match.group(2))
            threading.Thread(
                target=lambda cx=x, cy=y: self._clicker.double_click(cx, cy),
                daemon=True,
            ).start()

        for match in _RE_DRAG.finditer(text):
            x1, y1 = int(match.group(1)), int(match.group(2))
            x2, y2 = int(match.group(3)), int(match.group(4))
            threading.Thread(
                target=lambda ax=x1, ay=y1, bx=x2, by=y2: self._clicker.drag(ax, ay, bx, by),
                daemon=True,
            ).start()

    def _handle_boxes(self, text: str) -> None:
        """[BOX:x1,y1:x2,y2:label] — draw a bounding box on the overlay."""
        for match in _RE_BOX.finditer(text):
            x1, y1 = int(match.group(1)), int(match.group(2))
            x2, y2 = int(match.group(3)), int(match.group(4))
            label = match.group(5).strip()
            self._schedule(
                lambda ax=x1, ay=y1, bx=x2, by=y2, lbl=label:
                    self._overlay.draw_bounding_box(ax, ay, bx, by, lbl)
            )

    def _handle_graph(self, text: str) -> None:
        """[GRAPH:expression:xmin:xmax:title] — render a single equation."""
        for match in _RE_GRAPH.finditer(text):
            expr = match.group(1).strip()
            try:
                x_min = float(match.group(2).strip())
                x_max = float(match.group(3).strip())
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
        """[GRAPHS:expr1|expr2|...:xmin:xmax:title] — render multiple equations."""
        for match in _RE_GRAPHS.finditer(text):
            exprs = [e.strip() for e in match.group(1).split("|") if e.strip()]
            try:
                x_min = float(match.group(2).strip())
                x_max = float(match.group(3).strip())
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
        """[MAPBOUNDS:...] — store GPS/screen region for the next ROUTE tag."""
        for match in _RE_MAPBOUNDS.finditer(text):
            try:
                bounds = list(map(float, match.group(1).split(",")))
                region = list(map(int, match.group(2).split(",")))
                if len(bounds) == 4 and len(region) == 4:
                    self._pending_mapbounds = (bounds, region)
            except ValueError:
                pass

    def _handle_route(self, text: str) -> None:
        """[ROUTE:origin:destination] — fetch and draw a driving route."""
        for match in _RE_ROUTE.finditer(text):
            origin = match.group(1).strip()
            destination = match.group(2).strip()
            mapbounds = self._pending_mapbounds
            self._pending_mapbounds = None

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
                        waypoints_screen = [
                            projector.project(lat, lon)
                            for lat, lon in waypoints_gps
                        ]
                        self._schedule(
                            lambda wp=waypoints_screen: self._overlay.draw_route(wp)
                        )
                    else:
                        print(
                            "[TagRouter] ROUTE tag found but no MAPBOUNDS — "
                            "cannot project to screen without map region info."
                        )
                except Exception as err:
                    print(f"[TagRouter] ROUTE failed: {err}")

            threading.Thread(target=_fetch_and_draw, daemon=True).start()

    def _handle_circle(self, text: str) -> None:
        """[CIRCLE:cx,cy:radius:label] — draw a circle annotation."""
        for match in _RE_CIRCLE.finditer(text):
            cx, cy = int(match.group(1)), int(match.group(2))
            radius = int(match.group(3))
            label = match.group(4).strip()
            self._schedule(
                lambda x=cx, y=cy, r=radius, lbl=label:
                    self._overlay.draw_circle(x, y, r, label=lbl)
            )

    def _handle_arrow(self, text: str) -> None:
        """[ARROW:x1,y1:x2,y2:label] — draw an arrow annotation."""
        for match in _RE_ARROW.finditer(text):
            x1, y1 = int(match.group(1)), int(match.group(2))
            x2, y2 = int(match.group(3)), int(match.group(4))
            label = match.group(5).strip()
            self._schedule(
                lambda ax=x1, ay=y1, bx=x2, by=y2, lbl=label:
                    self._overlay.draw_arrow(ax, ay, bx, by, label=lbl)
            )

    def _handle_highlight(self, text: str) -> None:
        """[HIGHLIGHT:x1,y1:x2,y2] — draw a semi-transparent highlight bar."""
        for match in _RE_HIGHLIGHT.finditer(text):
            x1, y1 = int(match.group(1)), int(match.group(2))
            x2, y2 = int(match.group(3)), int(match.group(4))
            self._schedule(
                lambda ax=x1, ay=y1, bx=x2, by=y2:
                    self._overlay.draw_highlight(ax, ay, bx, by)
            )

    def _handle_line(self, text: str) -> None:
        """[LINE:x1,y1:x2,y2:label] — draw a straight line annotation."""
        for match in _RE_LINE.finditer(text):
            x1, y1 = int(match.group(1)), int(match.group(2))
            x2, y2 = int(match.group(3)), int(match.group(4))
            label = match.group(5).strip()
            self._schedule(
                lambda ax=x1, ay=y1, bx=x2, by=y2, lbl=label:
                    self._overlay.draw_line(ax, ay, bx, by, label=lbl)
            )

    def _handle_clear(self, text: str) -> None:
        """[CLEAR:scope] — clear overlay layers by scope."""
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
