"""GPS -> EasyPark zone resolution.

Phase 1: read a hand-maintained list of frequent spots from zones.json and
return the closest one within MATCH_RADIUS_M. Anything farther returns None,
which makes the phone notification say "unknown zone" so the user can either
look it up manually or update zones.json.

Phase 2: fall back to scraping EasyPark's "find zone near me" via the
browser-harness when no frequent-spot match is found.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

MATCH_RADIUS_M = float(os.environ.get("ZONE_MATCH_RADIUS_M", "75"))
ZONES_PATH = Path(os.environ.get("ZONES_PATH", "zones.json"))


@dataclass(frozen=True)
class Zone:
    code: str
    name: str
    lat: float
    lng: float


def _load_zones() -> list[Zone]:
    if not ZONES_PATH.exists():
        return []
    raw = json.loads(ZONES_PATH.read_text())
    return [Zone(**z) for z in raw]


def resolve_zone(lat: float, lng: float) -> Zone | None:
    zones = _load_zones()
    if not zones:
        return None
    best: tuple[float, Zone] | None = None
    for z in zones:
        d = _haversine_m(lat, lng, z.lat, z.lng)
        if best is None or d < best[0]:
            best = (d, z)
    if best and best[0] <= MATCH_RADIUS_M:
        return best[1]
    return None


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    R = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))
