"""
ui_locator.py — Windows accessibility-tree element finder via pywinauto.

Uses the UI Automation (UIA) backend to read the real bounding rectangles of
buttons, inputs, and other controls directly from the OS — far more accurate
than guessing pixel coordinates from a screenshot.

Tag inputs handled by tag_router.py:
    [ELEMENT:label:app]  — find element by its accessibility label, optionally
                            filtering to a specific window title substring.

Works well with:  FL Studio, browsers, VS Code, Office, most Electron apps.
Does NOT work with: fully custom OpenGL/DirectX-rendered UIs, some games,
                    apps that disable accessibility APIs.

Bugs fixed vs. original Phase 3 draft
--------------------------------------
1. ``Desktop.get_active()`` does not exist in pywinauto 0.6.x.
   Replaced with ``Desktop.windows(active_only=True)``.

2. ``UIAWrapper`` objects (returned by ``Desktop.windows()``) do NOT have
   ``child_window()`` or ``descendants()``.  Those methods only exist on
   ``WindowSpecification`` objects (returned by ``Application.window()``).
   The fix connects an ``Application`` to the resolved window handle and
   obtains a proper ``WindowSpecification`` from it.

3. ``ElementAmbiguousError`` previously raised when ``desktop.window()`` was
   called with a broad ``title_re`` and then ``.descendants()`` was invoked
   before the spec was narrowed.  Now we always resolve to a single handle
   first via ``Desktop.windows()`` before constructing a spec.

4. Added per-element exception handling in ``list_buttons`` to skip stale or
   inaccessible handles without crashing the whole scan.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

# ── Optional dependency: pywinauto ────────────────────────────────────────────
# Imported once at module load so the per-call overhead is just an attribute
# lookup.  If pywinauto is missing the module still loads cleanly — callers
# check _PYWINAUTO_AVAILABLE before using UILocator.
try:
    from pywinauto import Desktop as _Desktop  # type: ignore[import-untyped]
    from pywinauto.application import Application as _Application  # type: ignore[import-untyped]

    _PYWINAUTO_AVAILABLE = True
except ImportError:
    _Desktop = None  # type: ignore[assignment]
    _Application = None  # type: ignore[assignment]
    _PYWINAUTO_AVAILABLE = False
    print("[UILocator] pywinauto not installed — element lookup disabled.")


class ElementLocation(NamedTuple):
    """Screen coordinates and bounding rect of a found UI element."""

    center_x: int
    center_y: int
    left: int
    top: int
    right: int
    bottom: int


class UILocator:
    """
    Finds UI elements using pywinauto's UIA backend.

    pywinauto is imported lazily so the rest of the application starts even if
    pywinauto is not installed (graceful degradation — the tag_router will just
    skip [ELEMENT:…] tags if this object is None).
    """

    # ── Public interface ──────────────────────────────────────────────────────

    def find_element_by_label(
        self, label: str, app_title: Optional[str] = None
    ) -> Optional[ElementLocation]:
        """
        Search for a UI element whose accessibility name contains *label*.

        Strategy
        --------
        1. If *app_title* is given, find the window whose title matches.
        2. Otherwise use the currently active (foreground) window.
        3. Walk the element tree and return the first control whose title
           partially matches *label* (case-insensitive, regex).

        Parameters
        ----------
        label:     Partial or full accessibility label to search for.
        app_title: Optional window title substring to restrict the search.

        Returns
        -------
        ElementLocation if found, None otherwise.
        """
        if not _PYWINAUTO_AVAILABLE:
            return None

        try:
            spec = self._resolve_window_spec(app_title)
            if spec is None:
                return None

            element = spec.child_window(title_re=f".*{label}.*", found_index=0)
            rect = element.rectangle()

            center_x = (rect.left + rect.right) // 2
            center_y = (rect.top + rect.bottom) // 2

            return ElementLocation(
                center_x=center_x,
                center_y=center_y,
                left=rect.left,
                top=rect.top,
                right=rect.right,
                bottom=rect.bottom,
            )

        except Exception as err:
            print(f"[UILocator] Could not find element '{label}': {err}")
            return None

    def list_buttons(self, app_title: Optional[str] = None) -> list[dict]:
        """
        Return all Button controls in the target window.

        Useful for building a text map of interactive elements to provide
        to the AI instead of relying purely on screenshot coordinates.

        Returns
        -------
        List of dicts with keys: label, type, center (tuple), rect (tuple).
        """
        if not _PYWINAUTO_AVAILABLE:
            return []

        try:
            spec = self._resolve_window_spec(app_title)
            if spec is None:
                return []

            buttons: list[dict] = []
            for element in spec.descendants(control_type="Button"):
                try:
                    rect = element.rectangle()
                    buttons.append(
                        {
                            "label": element.window_text(),
                            "type": "Button",
                            "center": (
                                (rect.left + rect.right) // 2,
                                (rect.top + rect.bottom) // 2,
                            ),
                            "rect": (rect.left, rect.top, rect.right, rect.bottom),
                        }
                    )
                except Exception:
                    # Skip elements with stale handles or no bounding rect
                    continue

            return buttons

        except Exception as err:
            print(f"[UILocator] list_buttons failed: {err}")
            return []

    # ── Private helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _resolve_window_spec(app_title: Optional[str]):
        """
        Resolve the target window to a ``WindowSpecification``.

        Why this is needed
        ------------------
        ``Desktop.windows()`` returns real ``UIAWrapper`` objects — useful for
        reading handles, but they lack ``child_window()`` and ``descendants()``.
        Those methods are only available on ``WindowSpecification`` objects,
        which are produced by ``Application.window()``.

        The pattern here is::

            wrapper  = Desktop.windows(...)[0]        # resolve ambiguity
            app      = Application.connect(handle=…)  # attach to that process
            spec     = app.window(handle=…)           # get a WindowSpecification

        ``Desktop.get_active()`` does NOT exist in pywinauto 0.6.x.  The
        correct replacement is ``Desktop.windows(active_only=True)``.

        The pywinauto imports are done once at module load time (see top of
        file) rather than inside this method to avoid repeated lookup overhead
        and to make the unavailability check testable at the call site.

        Parameters
        ----------
        app_title: Optional window title substring to filter by.

        Returns
        -------
        A ``WindowSpecification`` or None if no window could be resolved.
        """
        if not _PYWINAUTO_AVAILABLE:
            return None

        try:
            desktop = _Desktop(backend="uia")

            # Resolve to a real UIAWrapper first to pin the exact window handle
            if app_title:
                matches = desktop.windows(title_re=f".*{app_title}.*")
                if not matches:
                    print(f"[UILocator] No window found matching '{app_title}'")
                    return None
                wrapper = matches[0]
            else:
                # Correct replacement for the non-existent get_active():
                active = desktop.windows(active_only=True)
                if not active:
                    print("[UILocator] No active window found")
                    return None
                wrapper = active[0]

            # Attach Application to the resolved handle so we get a
            # WindowSpecification that supports child_window() / descendants()
            app = _Application(backend="uia").connect(handle=wrapper.handle)
            return app.window(handle=wrapper.handle)

        except Exception as err:
            print(f"[UILocator] _resolve_window_spec failed: {err}")
            return None
