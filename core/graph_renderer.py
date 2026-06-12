"""
graph_renderer.py — matplotlib equation / graph renderer for Clicky Windows.

Renders mathematical expressions into transparent PNG temp files that the
overlay canvas can display as floating images over any application.

Uses the Agg (non-interactive) backend so no separate window is ever opened
and the renderer is safe to call from any thread.

Tag inputs handled by tag_router.py:
    [GRAPH:expression:xmin:xmax:title]        — single equation
    [GRAPHS:expr1|expr2|...:xmin:xmax:title]  — multiple equations
"""

from __future__ import annotations

import os
import tempfile
from typing import Optional

import matplotlib
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np

# Non-interactive backend — never opens a window
matplotlib.use("Agg")

# Curated palette matching the Clicky UI colour scheme
_DEFAULT_COLORS = [
    "#3b82f6",  # blue
    "#f59e0b",  # amber
    "#10b981",  # emerald
    "#ef4444",  # red
    "#a78bfa",  # violet
    "#22c55e",  # green
]

# Safe math environment for eval — no builtins, only numpy maths
_SAFE_ENV: dict = {
    "x": None,  # injected per render call
    "sin": np.sin,
    "cos": np.cos,
    "tan": np.tan,
    "exp": np.exp,
    "log": np.log,
    "log2": np.log2,
    "log10": np.log10,
    "sqrt": np.sqrt,
    "abs": np.abs,
    "pi": np.pi,
    "e": np.e,
    "inf": np.inf,
}


def _apply_dark_style(ax: plt.Axes, title: str) -> None:
    """Apply Clicky's dark graph style to an Axes object."""
    ax.set_facecolor("#0f172a")
    ax.axhline(0, color="#334155", linewidth=0.8)
    ax.axvline(0, color="#334155", linewidth=0.8)
    ax.grid(color="#1e293b", linewidth=0.5)
    ax.tick_params(colors="#94a3b8")
    for spine in ax.spines.values():
        spine.set_edgecolor("#334155")
    if title:
        ax.set_title(title, color="white", fontsize=11)


def _save_figure(fig: plt.Figure) -> str:
    """Save figure to a temp PNG and return the file path."""
    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    fig.savefig(tmp.name, transparent=True, dpi=120, bbox_inches="tight")
    plt.close(fig)
    return tmp.name


class GraphRenderer:
    """
    Renders mathematical equations as transparent PNG images.

    The returned file paths point to temporary files on disk.  The overlay
    is responsible for cleaning them up after display.
    """

    def render_equation(
        self,
        expression: str,
        x_min: float = -10.0,
        x_max: float = 10.0,
        title: str = "",
        color: str = _DEFAULT_COLORS[0],
    ) -> str:
        """
        Evaluate *expression* over [x_min, x_max] and render the result.

        Parameters
        ----------
        expression: A Python math expression using *x* as the variable, e.g.
                    ``"sin(x)"`` or ``"x**2 - 3*x + 2"``.
        x_min:      Left bound of the x-axis.
        x_max:      Right bound of the x-axis.
        title:      Optional graph title.
        color:      Hex colour string for the plotted line.

        Returns
        -------
        Absolute path to the rendered transparent PNG.

        Raises
        ------
        ValueError if the expression cannot be evaluated.
        """
        x = np.linspace(x_min, x_max, 800)
        safe_env = {**_SAFE_ENV, "x": x}

        try:
            y = eval(expression, {"__builtins__": {}}, safe_env)  # noqa: S307
        except Exception as err:
            raise ValueError(
                f"Cannot evaluate '{expression}': {err}"
            ) from err

        fig, ax = plt.subplots(figsize=(6, 4), facecolor="none")
        ax.plot(x, y, color=color, linewidth=2)
        _apply_dark_style(ax, title)
        fig.tight_layout()
        return _save_figure(fig)

    def render_multi(
        self,
        expressions: list[str],
        x_min: float = -10.0,
        x_max: float = 10.0,
        title: str = "",
        colors: Optional[list[str]] = None,
    ) -> str:
        """
        Render multiple equations on the same graph.

        Parameters
        ----------
        expressions: List of expression strings, each using *x* as the variable.
        x_min, x_max, title: Same as render_equation.
        colors: Optional list of hex colour strings (cycles through defaults).

        Returns
        -------
        Absolute path to the rendered transparent PNG.
        """
        palette = colors if colors else _DEFAULT_COLORS
        x = np.linspace(x_min, x_max, 800)
        safe_env = {**_SAFE_ENV, "x": x}

        fig, ax = plt.subplots(figsize=(6, 4), facecolor="none")
        legend_patches = []

        for i, expr in enumerate(expressions):
            try:
                y = eval(expr, {"__builtins__": {}}, safe_env)  # noqa: S307
            except Exception as err:
                print(f"[GraphRenderer] Skipping '{expr}': {err}")
                continue

            color = palette[i % len(palette)]
            ax.plot(x, y, color=color, linewidth=2)
            legend_patches.append(mpatches.Patch(color=color, label=expr))

        if legend_patches:
            ax.legend(
                handles=legend_patches,
                facecolor="#1e293b",
                edgecolor="#334155",
                labelcolor="white",
            )

        _apply_dark_style(ax, title)
        fig.tight_layout()
        return _save_figure(fig)
