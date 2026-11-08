"""Keep-out zones drawn in the cockpit, stored on the server per map.

They are enforced by the cockpit itself, not by the robot:
- manual driving treats zone edges as obstacles, so the body cannot cross into a zone;
- the robot's own navigation is cancelled as soon as the body touches a zone.
A zone the robot is already inside is ignored, so it can always drive out.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import numpy as np

from .geometry import rect_perimeter, to_robot, to_world
from .protocol import Zone
from .safety import NEAR, Body

STEP = 0.03


def normalized(z: Zone) -> Zone:
    return Zone(id=z.id, x1=min(z.x1, z.x2), y1=min(z.y1, z.y2), x2=max(z.x1, z.x2), y2=max(z.y1, z.y2))


def containing(zones: list[Zone], x: float, y: float) -> set[str]:
    return {z.id for z in zones if z.x1 <= x <= z.x2 and z.y1 <= y <= z.y2}


def boundary_points(zones: list[Zone], pose) -> np.ndarray:
    """Zone edges near the robot, in base_link, skipping zones the robot is inside."""
    inside = containing(zones, pose[0], pose[1])
    parts = [rect_perimeter(z.x1, z.x2, z.y1, z.y2, STEP) for z in zones if z.id not in inside]
    if not parts:
        return np.empty((0, 2))
    pts = to_robot(np.vstack(parts), *pose)
    return pts[np.hypot(pts[:, 0], pts[:, 1]) < NEAR]


def footprint_hits(zones: list[Zone], pose, body: Body) -> set[str]:
    """Zones the robot body overlaps."""
    outline = to_world(rect_perimeter(body.x0, body.x1, body.y0, body.y1, STEP), *pose)
    hits = set()
    for z in zones:
        if np.any((outline[:, 0] >= z.x1) & (outline[:, 0] <= z.x2) & (outline[:, 1] >= z.y1) & (outline[:, 1] <= z.y2)):
            hits.add(z.id)
            continue
        corners = to_robot(np.array([[z.x1, z.y1], [z.x1, z.y2], [z.x2, z.y1], [z.x2, z.y2]]), *pose)
        if np.any((corners[:, 0] >= body.x0) & (corners[:, 0] <= body.x1)
                  & (corners[:, 1] >= body.y0) & (corners[:, 1] <= body.y1)):
            hits.add(z.id)
    return hits


class ZoneStore:
    """One JSON file per map id under data_dir/zones/. `rev` changes on every save."""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "zones"
        self.lock = threading.Lock()
        self.cache: dict[str, list[Zone]] = {}
        self.rev = 0

    def _path(self, map_id: str) -> Path:
        return self.dir / (re.sub(r"[^A-Za-z0-9_.-]", "_", map_id) + ".json")

    def get(self, map_id: str | None) -> list[Zone]:
        if not map_id:
            return []
        with self.lock:
            if map_id not in self.cache:
                p = self._path(map_id)
                raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
                self.cache[map_id] = [normalized(Zone(**z)) for z in raw]
            return self.cache[map_id]

    def save(self, map_id: str, zones: list[Zone]) -> int:
        zones = [normalized(z) for z in zones]
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._path(map_id).write_text(json.dumps([z.model_dump() for z in zones], indent=1), encoding="utf-8")
            self.cache[map_id] = zones
            self.rev += 1
            return self.rev
