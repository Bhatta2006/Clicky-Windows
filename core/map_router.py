"""
map_router.py — Free routing via Nominatim (OSM geocoding) + OSRM.

No API key required.  Both services are public and rate-limited to one
request per second — the functions add a small sleep automatically.

Tag inputs handled by tag_router.py:
    [ROUTE:origin:destination]  — fetch driving route between two place names
"""

from __future__ import annotations

import time
from typing import Optional

import requests

_NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
_OSRM_URL = "https://router.project-osrm.org/route/v1/driving"

# Nominatim's usage policy requires a descriptive User-Agent header
_HEADERS = {"User-Agent": "Clicky-AI-Companion/3.0 (educational; no commercial use)"}

# Courtesy delay to stay within Nominatim's one-request-per-second policy
_NOMINATIM_DELAY_S = 1.1


class MapRouter:
    """
    Fetches driving routes using entirely free, key-less APIs.

    Workflow
    --------
    1. Geocode origin and destination via Nominatim (OSM).
    2. Request the driving route from OSRM's public instance.
    3. Return a list of (lat, lon) waypoints for the full polyline.
    """

    def geocode(self, place_name: str) -> tuple[float, float]:
        """
        Resolve a human-readable place name to (latitude, longitude).

        Parameters
        ----------
        place_name: Any string Nominatim understands, e.g. "Bengaluru, India".

        Returns
        -------
        (latitude, longitude) as floats.

        Raises
        ------
        ValueError if the place cannot be found.
        requests.HTTPError on network failure.
        """
        response = requests.get(
            _NOMINATIM_URL,
            params={"q": place_name, "format": "json", "limit": 1},
            headers=_HEADERS,
            timeout=10,
        )
        response.raise_for_status()
        results = response.json()

        if not results:
            raise ValueError(f"Cannot geocode: '{place_name}'")

        return float(results[0]["lat"]), float(results[0]["lon"])

    def get_route(
        self, origin: str, destination: str
    ) -> list[tuple[float, float]]:
        """
        Return the driving route between two place names as GPS waypoints.

        Parameters
        ----------
        origin:      Place name for the start of the route.
        destination: Place name for the end of the route.

        Returns
        -------
        List of (latitude, longitude) tuples describing the full route polyline.
        The list has at least two points (origin and destination).

        Raises
        ------
        ValueError / requests.HTTPError on geocoding or routing failure.
        """
        o_lat, o_lon = self.geocode(origin)
        time.sleep(_NOMINATIM_DELAY_S)  # Nominatim rate limit

        d_lat, d_lon = self.geocode(destination)

        # OSRM expects coordinates as lon,lat (note the order)
        url = f"{_OSRM_URL}/{o_lon},{o_lat};{d_lon},{d_lat}"
        response = requests.get(
            url,
            params={"overview": "full", "geometries": "geojson"},
            timeout=15,
        )
        response.raise_for_status()

        data = response.json()
        # OSRM returns [lon, lat] in GeoJSON — we flip to (lat, lon)
        coordinates = data["routes"][0]["geometry"]["coordinates"]
        return [(c[1], c[0]) for c in coordinates]
