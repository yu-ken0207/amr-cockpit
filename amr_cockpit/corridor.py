"""New things in the corridor: lidar returns beside the route where the baseline run saw nothing.

The baseline is what normally stands along a route without being on the map (chairs, carts). A run records it
when the route has none yet (the trial run, or after someone resets it). Later runs count lidar returns within
BAND of the planned route that are neither near a wall on the map nor near something the baseline saw, and not
next to a person the robot recognises. A cell seen in MIN_HITS scans is confirmed; touching confirmed cells form a
blob, and blobs at least MIN_SIZE across are reported. A walking person crosses a cell in a scan or two, so they
rarely count.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path

import numpy as np

CELL = 0.1  # m
BAND = 0.6  # m either side of the planned route
WALL_ROOM = 0.2  # m: this close to a wall on the map counts as the wall
BASE_ROOM = 1  # cells around a baseline cell that count as known (localisation wobbles by about 10 cm)
PERSON_ROOM = 0.6  # m around a recognised person
MIN_HITS = 3
MIN_SIZE = 0.15  # m
MATCH = 0.4  # m: an obstacle this close to one from the run before is the same thing

Cell = tuple[int, int]


def cell_of(x: float, y: float) -> Cell:
    return math.floor(x / CELL), math.floor(y / CELL)


def grow(cells: set[Cell], r: int) -> set[Cell]:
    return {(i + di, j + dj) for i, j in cells for di in range(-r, r + 1) for dj in range(-r, r + 1)}


def distance_to_path(pts: np.ndarray, path: np.ndarray) -> np.ndarray:
    """Distance from each point (N x 2) to a polyline (K x 2, K >= 2)."""
    a, b = path[:-1], path[1:]
    ab = b - a
    denom = np.maximum((ab * ab).sum(axis=1), 1e-9)
    t = np.clip(((pts[:, None, :] - a[None]) * ab[None]).sum(axis=2) / denom[None], 0.0, 1.0)
    proj = a[None] + t[..., None] * ab[None]
    return np.linalg.norm(pts[:, None, :] - proj, axis=2).min(axis=1)


class Corridor:
    """One run's look at the corridor. `walls` are the map's occupied cells (map frame, N x 2); `baseline` is the
    route's baseline cells, or None to record one."""

    def __init__(self, walls: np.ndarray, baseline: set[Cell] | None):
        self.wall = grow({cell_of(x, y) for x, y in walls}, math.ceil(WALL_ROOM / CELL)) if len(walls) else set()
        self.recording = baseline is None
        self.base = grow(baseline, BASE_ROOM) if baseline else set()
        self.seen: set[Cell] = set()
        self.hits: dict[Cell, int] = defaultdict(int)
        self.first: dict[Cell, float] = {}

    def add(self, pts: np.ndarray, path: np.ndarray, t: float, people: list[tuple[float, float]] = ()) -> list[Cell]:
        """Count one scan (map frame). Returns the cells it confirmed."""
        if not len(pts) or len(path) < 2:
            return []
        near = pts[distance_to_path(pts, path) <= BAND]
        if people and len(near):
            pp = np.asarray(people, dtype=float)
            near = near[np.linalg.norm(near[:, None, :] - pp[None], axis=2).min(axis=1) > PERSON_ROOM]
        cells = {cell_of(x, y) for x, y in near}
        if self.recording:
            self.seen |= cells
            return []
        out = []
        for c in cells - self.wall - self.base:
            self.hits[c] += 1
            if self.hits[c] == MIN_HITS:
                self.first[c] = t
                out.append(c)
        return out

    def blobs(self) -> list[dict]:
        """Confirmed cells grouped into things: centre, size across, when first confirmed."""
        left = {c for c, n in self.hits.items() if n >= MIN_HITS}
        out = []
        while left:
            stack, group = [left.pop()], []
            while stack:
                c = stack.pop()
                group.append(c)
                for di in (-1, 0, 1):
                    for dj in (-1, 0, 1):
                        n = (c[0] + di, c[1] + dj)
                        if n in left:
                            left.remove(n)
                            stack.append(n)
            xs = [(i + 0.5) * CELL for i, _ in group]
            ys = [(j + 0.5) * CELL for _, j in group]
            size = max(max(xs) - min(xs), max(ys) - min(ys)) + CELL
            if size >= MIN_SIZE:
                out.append({"x": float(np.mean(xs)), "y": float(np.mean(ys)), "size": round(size, 2),
                            "first": min(self.first[c] for c in group), "cells": group})
        return out


class BaselineStore:
    """Per route: data/patrol/baselines/<route id>.json, tied to the map it was recorded on."""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "patrol" / "baselines"

    def _path(self, route_id: str) -> Path:
        return self.dir / f"{route_id}.json"

    def load(self, route_id: str, map_id: str) -> set[Cell] | None:
        try:
            raw = json.loads(self._path(route_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return {tuple(c) for c in raw["cells"]} if raw.get("map_id") == map_id else None

    def save(self, route_id: str, map_id: str, cells: set[Cell], run: str) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path(route_id).with_suffix(".tmp")
        tmp.write_text(json.dumps({"map_id": map_id, "run": run, "cells": sorted(cells)}), encoding="utf-8")
        tmp.replace(self._path(route_id))

    def reset(self, route_id: str) -> None:
        self._path(route_id).unlink(missing_ok=True)

    def add_around(self, route_id: str, map_id: str, x: float, y: float, radius: float) -> bool:
        """Someone said the thing at (x, y) is normal: from now on it is part of the baseline."""
        cells = self.load(route_id, map_id)
        if cells is None:
            return False
        r = math.ceil(radius / CELL)
        ci, cj = cell_of(x, y)
        cells |= {(ci + di, cj + dj) for di in range(-r, r + 1) for dj in range(-r, r + 1) if di * di + dj * dj <= r * r}
        raw = json.loads(self._path(route_id).read_text(encoding="utf-8"))
        self.save(route_id, map_id, cells, raw.get("run", ""))
        return True
