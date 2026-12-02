"""Keep-out zones drawn in the cockpit, stored on the server per map.

They are enforced by the cockpit itself, not by the robot:
- manual driving treats zone edges as obstacles, so the body cannot cross into a zone;
- the robot's own navigation is cancelled just before the body would reach a zone, and routes the cockpit
  plans (going to a place, a point or home) go around zones in the first place.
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
    """The rectangle with x1, y1 its lower corner (what else it carries, a priority area's period, kept)."""
    return z.model_copy(update={"x1": min(z.x1, z.x2), "y1": min(z.y1, z.y2), "x2": max(z.x1, z.x2),
                                "y2": max(z.y1, z.y2)})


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


def clearance(z: Zone, pose, body: Body) -> float:
    """Gap between the body and a zone (m); negative: how deep the body reaches into it."""
    outline = to_world(rect_perimeter(body.x0, body.x1, body.y0, body.y1, STEP), *pose)
    x, y = outline[:, 0], outline[:, 1]
    dx = np.maximum(np.maximum(z.x1 - x, x - z.x2), 0.0)
    dy = np.maximum(np.maximum(z.y1 - y, y - z.y2), 0.0)
    gap = np.hypot(dx, dy)
    depth = np.minimum.reduce([x - z.x1, z.x2 - x, y - z.y1, z.y2 - y])
    c = float(np.where(gap > 0, gap, -depth).min())
    # a zone corner poking into the body between outline samples
    corners = to_robot(np.array([[z.x1, z.y1], [z.x1, z.y2], [z.x2, z.y1], [z.x2, z.y2]]), *pose)
    cx, cy = corners[:, 0], corners[:, 1]
    inside = (cx >= body.x0) & (cx <= body.x1) & (cy >= body.y0) & (cy <= body.y1)
    if inside.any():
        reach = np.minimum.reduce([cx - body.x0, body.x1 - cx, cy - body.y0, body.y1 - cy])[inside].max()
        c = min(c, -float(reach))
    return c


class ZoneStore:
    """One JSON file per map id under data_dir/<folder>/ (zones/: keep-out zones; also the patrols' record-only
    areas and the sentry's priority areas, `model` a Zone with more to it). `rev` changes on every save."""

    def __init__(self, data_dir: Path, folder: str = "zones", model: type[Zone] = Zone):
        self.model = model
        self.dir = Path(data_dir) / folder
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
                self.cache[map_id] = [normalized(self.model(**z)) for z in raw]
            return self.cache[map_id]

    def maps(self) -> list[str]:
        """Ids of the maps that have zones stored (as their file names spell them)."""
        return sorted(p.stem for p in self.dir.glob("*.json")) if self.dir.exists() else []

    def save(self, map_id: str, zones: list[Zone]) -> int:
        zones = [normalized(self.model.model_validate(z.model_dump())) for z in zones]  # kept as this store's kind
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._path(map_id).write_text(json.dumps([z.model_dump() for z in zones], indent=1), encoding="utf-8")
            self.cache[map_id] = zones
            self.rev += 1
            return self.rev
