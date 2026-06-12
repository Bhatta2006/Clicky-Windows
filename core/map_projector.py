"""
map_projector.py — GPS bounding-box → screen pixel coordinate projection.

Given the GPS bounding box of a map tile visible on screen and the screen
region that tile occupies, this projects any GPS (lat, lon) pair to the
correct (px, py) screen position.

Tag inputs handled by tag_router.py:
    [MAPBOUNDS:lat_min,lat_max,lon_min,lon_max:px,py,pw,ph]
                         — declare what GPS region maps to what screen area
                           (must appear before [ROUTE] in the AI response)
"""

from __future__ import annotations


class MapProjector:
    """
    Linearly projects GPS coordinates onto a screen pixel region.

    Parameters
    ----------
    lat_min, lat_max: Latitude range visible on screen (south to north).
    lon_min, lon_max: Longitude range visible on screen (west to east).
    screen_x, screen_y: Top-left corner of the map region in screen pixels.
    screen_w, screen_h: Width and height of the map region in screen pixels.
    """

    def __init__(
        self,
        lat_min: float,
        lat_max: float,
        lon_min: float,
        lon_max: float,
        screen_x: int,
        screen_y: int,
        screen_w: int,
        screen_h: int,
    ) -> None:
        self._lat_min = lat_min
        self._lat_max = lat_max
        self._lon_min = lon_min
        self._lon_max = lon_max
        self._screen_x = screen_x
        self._screen_y = screen_y
        self._screen_w = screen_w
        self._screen_h = screen_h

        # Precompute ranges to avoid repeated subtraction in the hot path
        self._lat_range = lat_max - lat_min
        self._lon_range = lon_max - lon_min

    def project(self, lat: float, lon: float) -> tuple[int, int]:
        """
        Convert a GPS coordinate to screen pixel coordinates.

        Latitude increases northward (upward on screen), so the ratio is
        inverted for the y-axis.

        Parameters
        ----------
        lat: Latitude in decimal degrees.
        lon: Longitude in decimal degrees.

        Returns
        -------
        (px, py) — screen pixel position.  Coordinates outside the declared
        bounding box are clamped to the screen region edges.
        """
        if self._lon_range == 0 or self._lat_range == 0:
            return self._screen_x, self._screen_y

        x_ratio = (lon - self._lon_min) / self._lon_range
        y_ratio = (self._lat_max - lat) / self._lat_range  # inverted y

        px = int(self._screen_x + x_ratio * self._screen_w)
        py = int(self._screen_y + y_ratio * self._screen_h)

        # Clamp to the declared screen region
        px = max(self._screen_x, min(px, self._screen_x + self._screen_w))
        py = max(self._screen_y, min(py, self._screen_y + self._screen_h))

        return px, py
