"""How much of what the lidar saw near a run's path its cameras photographed, and where to stop to see the rest.

docs/patrol-v2.md, step 2. Everything is on a grid of CELL m in the map frame: cell (i, j) holds the points with
i * CELL <= x < (i + 1) * CELL and the same for y.

- Target: cells the lidar hit in at least MIN_HITS scans, no farther than `reach` (COVER_M) from the path driven.
- Seen: a camera frame looked at it: along a ray from the camera, inside its field of view and no farther than
  LIGHT_M (how far the robot's own lights reach at night), it is the first occupied cell or lies in the DEPTH_M
  behind it. Lidar returns from a few poses spread one surface over a band 10 to 20 cm deep (localisation wobbles,
  the angle changes), and the camera sees that surface, not just the band's first cell. Walls on the map and the
  run's own lidar returns block the view. A target cell within SLACK cells of a seen one counts as seen too.
- Blind spots: target cells no frame saw, grouped into places.
- Look points: where a run should stop and turn to photograph what it missed. Candidates every LOOK_STEP_M along
  the path, where the robot has room to turn and is clear of keep-out zones, every LOOK_HEADING apart (all cameras
  at once), picked greedily by how many missed cells each would see, until none adds LOOK_MIN_GAIN.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

CELL = 0.05  # m
COVER_M = 3.0  # target: lidar returns no farther than this from the path driven
LIGHT_M = 3.0  # a camera frame sees this far
MIN_HITS = 3  # a cell is solid once the lidar hit it in this many scans (a passer-by rarely is)
FREE_M = 5.0  # free space is traced this far along each lidar ray
FREE_MIN = 2  # a cell is seen free once rays crossed it in this many scans, far more often than they ended on it
SLACK = 2  # cells
DEPTH_M = 0.2  # the surface band behind a ray's first occupied cell
RAY_STEP = math.radians(0.5)
BLIND_MIN_CELLS = 4  # a blind spot smaller than this (20 cm of surface) is not reported
BLIND_MAX = 30
LOOK_STEP_M = 0.5
LOOK_HEADING = math.radians(30)
LOOK_TURN_M = 0.35  # free room around a look point, to turn on the spot
LOOK_ZONE_M = 0.5  # and its distance from keep-out zones
LOOK_MERGE_M = 0.6  # a pick this close to an earlier look point is another heading there
LOOK_MIN_GAIN = 10  # cells (half a metre of surface)
LOOK_POINTS = 6
LOOK_HEADINGS = 3  # per look point

Cell = tuple[int, int]


def cell_of(x: float, y: float) -> Cell:
    return math.floor(x / CELL), math.floor(y / CELL)


def centre(c: Cell) -> tuple[float, float]:
    return (c[0] + 0.5) * CELL, (c[1] + 0.5) * CELL


@dataclass
class View:
    """A camera in the map frame: where it is, which way it looks, how wide (rad)."""
    x: float
    y: float
    yaw: float
    fov: float


def camera_view(x: float, y: float, yaw: float, mount_x: float, mount_y: float, mount_yaw: float, fov: float) -> View:
    """A camera mounted at (mount_x, mount_y, mount_yaw) on a robot at (x, y, yaw)."""
    c, s = math.cos(yaw), math.sin(yaw)
    return View(x + c * mount_x - s * mount_y, y + s * mount_x + c * mount_y, yaw + mount_yaw, fov)


class Scans:
    """A run's lidar, per cell of a box and once per scan: how often a return landed in the cell, and how often a
    ray crossed it on the way to its return (seen free). Free space lets "something is gone" be told apart from
    "nobody looked"."""

    def __init__(self, box: tuple[int, int, int, int]):
        self.i0, self.j0, i1, j1 = box
        self.hits = np.zeros((i1 - self.i0 + 1, j1 - self.j0 + 1), dtype=np.uint16)
        self.free = np.zeros_like(self.hits)

    @classmethod
    def merged(cls, many: list["Scans"]) -> "Scans":
        """Several runs' lidar as one: the counts added up, over a box holding all of theirs."""
        i0, j0 = min(s.i0 for s in many), min(s.j0 for s in many)
        i1 = max(s.i0 + s.hits.shape[0] - 1 for s in many)
        j1 = max(s.j0 + s.hits.shape[1] - 1 for s in many)
        out = cls((i0, j0, i1, j1))
        for s in many:
            di, dj = s.i0 - i0, s.j0 - j0
            for mine, theirs in ((out.hits, s.hits), (out.free, s.free)):
                part = mine[di:di + theirs.shape[0], dj:dj + theirs.shape[1]]
                part[...] = np.minimum(part.astype(np.int64) + theirs, 65535)
        return out

    def _flat(self, i: np.ndarray, j: np.ndarray) -> np.ndarray:
        i, j = i - self.i0, j - self.j0
        ok = (i >= 0) & (i < self.hits.shape[0]) & (j >= 0) & (j < self.hits.shape[1])
        return np.unique(i[ok] * self.hits.shape[1] + j[ok])

    def add(self, pts: np.ndarray, origin: tuple[float, float] | None = None) -> list[Cell]:
        """One scan in the map frame, from a lidar at `origin` (for the free space). Returns the cells that just
        became solid."""
        pts = np.asarray(pts, dtype=float).reshape(-1, 2)
        if not len(pts):
            return []
        cells = np.floor(pts / CELL).astype(np.int64)
        flat = self._flat(cells[:, 0], cells[:, 1])
        hits = self.hits.reshape(-1)
        hits[flat] = np.minimum(hits[flat].astype(np.int64) + 1, 65535)
        if origin is not None:
            vec = pts - np.asarray(origin, dtype=float)
            dist = np.hypot(vec[:, 0], vec[:, 1])
            far = dist > CELL
            vec, dist = vec[far], dist[far]
            if len(dist):
                s = np.arange(CELL / 2, FREE_M, CELL / 2)
                inside = s[None, :] < (np.minimum(dist, FREE_M) - CELL)[:, None]  # stop a cell short of the return
                x = origin[0] + (vec[:, 0] / dist)[:, None] * s[None, :]
                y = origin[1] + (vec[:, 1] / dist)[:, None] * s[None, :]
                ff = self._flat(np.floor(x[inside] / CELL).astype(np.int64), np.floor(y[inside] / CELL).astype(np.int64))
                free = self.free.reshape(-1)
                free[ff] = np.minimum(free[ff].astype(np.int64) + 1, 65535)
        new = flat[hits[flat] == MIN_HITS]
        return [(int(k // self.hits.shape[1]) + self.i0, int(k % self.hits.shape[1]) + self.j0) for k in new]

    def solid(self) -> set[Cell]:
        i, j = np.nonzero(self.hits >= MIN_HITS)
        return set(zip((i + self.i0).tolist(), (j + self.j0).tolist()))

    def sparse(self) -> dict[str, np.ndarray]:
        """The counts as rows of (i, j, n), for storing beside the run."""
        out = {}
        for name, a in (("hits", self.hits), ("free", self.free)):
            i, j = np.nonzero(a)
            out[name] = np.column_stack((i + self.i0, j + self.j0, a[i, j])).astype(np.int32)
        return out


class Grid:
    """Occupied cells in a box, for casting rays: the map's walls, and lidar returns added as they come."""

    def __init__(self, box: tuple[int, int, int, int], cells=()):
        self.i0, self.j0, i1, j1 = box
        self.occ = np.zeros((i1 - self.i0 + 1, j1 - self.j0 + 1), dtype=bool)
        self.add(cells)

    @staticmethod
    def around(points: np.ndarray, margin: float) -> tuple[int, int, int, int]:
        """A box of cells holding the points (map frame, N x 2) and `margin` m around them."""
        lo, hi = points.min(axis=0) - margin, points.max(axis=0) + margin
        return math.floor(lo[0] / CELL), math.floor(lo[1] / CELL), math.floor(hi[0] / CELL), math.floor(hi[1] / CELL)

    def add(self, cells) -> None:
        cells = np.asarray(list(cells), dtype=np.int64).reshape(-1, 2)
        if not len(cells):
            return
        i, j = cells[:, 0] - self.i0, cells[:, 1] - self.j0
        ok = (i >= 0) & (i < self.occ.shape[0]) & (j >= 0) & (j < self.occ.shape[1])
        self.occ[i[ok], j[ok]] = True

    def first_hits(self, v: View, reach: float = LIGHT_M, depth: float = DEPTH_M) -> np.ndarray:
        """The surface each ray in the view meets: its first occupied cell within `reach`, and the occupied cells in
        the `depth` behind that one (K x 2, unique)."""
        n = max(2, int(v.fov / RAY_STEP) + 1)
        angles = v.yaw + np.linspace(-v.fov / 2, v.fov / 2, n)
        d = np.arange(CELL / 2, reach + depth + 1e-9, CELL / 2)
        i = np.floor((v.x + np.cos(angles)[:, None] * d[None, :]) / CELL).astype(np.int64) - self.i0
        j = np.floor((v.y + np.sin(angles)[:, None] * d[None, :]) / CELL).astype(np.int64) - self.j0
        inside = (i >= 0) & (i < self.occ.shape[0]) & (j >= 0) & (j < self.occ.shape[1])
        hit = np.zeros(i.shape, dtype=bool)
        hit[inside] = self.occ[i[inside], j[inside]]
        first = hit.argmax(axis=1)
        met = hit[np.arange(n), first] & (d[first] <= reach)
        band = hit & met[:, None] & (np.arange(len(d))[None, :] >= first[:, None]) & (d[None, :] <= d[first][:, None] + depth)
        if not band.any():
            return np.empty((0, 2), dtype=np.int64)
        return np.unique(np.column_stack((i[band] + self.i0, j[band] + self.j0)), axis=0)

    def ray(self, x: float, y: float, angle: float, reach: float) -> tuple[float, float] | None:
        """Where a ray from (x, y) first meets an occupied cell within `reach`; None if it meets none."""
        d = np.arange(CELL / 2, reach + 1e-9, CELL / 2)
        i = np.floor((x + np.cos(angle) * d) / CELL).astype(np.int64) - self.i0
        j = np.floor((y + np.sin(angle) * d) / CELL).astype(np.int64) - self.j0
        ok = (i >= 0) & (i < self.occ.shape[0]) & (j >= 0) & (j < self.occ.shape[1])
        hit = np.zeros(len(d), dtype=bool)
        hit[ok] = self.occ[i[ok], j[ok]]
        if not hit.any():
            return None
        k = int(hit.argmax())
        return float(x + np.cos(angle) * d[k]), float(y + np.sin(angle) * d[k])

    def free(self, x: float, y: float, radius: float) -> bool:
        """No occupied cell within `radius` of (x, y)."""
        r = math.ceil(radius / CELL)
        ci, cj = cell_of(x, y)
        di, dj = np.meshgrid(np.arange(-r, r + 1), np.arange(-r, r + 1), indexing="ij")
        near = (di * di + dj * dj) * CELL * CELL <= radius * radius
        i, j = (ci + di[near]) - self.i0, (cj + dj[near]) - self.j0
        ok = (i >= 0) & (i < self.occ.shape[0]) & (j >= 0) & (j < self.occ.shape[1])
        return not self.occ[i[ok], j[ok]].any()


def grow(cells, r: int = SLACK) -> set[Cell]:
    return {(i + di, j + dj) for i, j in cells for di in range(-r, r + 1) for dj in range(-r, r + 1)}


def path_distance(cells: list[Cell], path: np.ndarray) -> np.ndarray:
    """Distance from each cell's centre to the polyline `path` (K x 2; one point is a point)."""
    pts = (np.asarray(cells, dtype=float).reshape(-1, 2) + 0.5) * CELL
    if len(path) == 1:
        return np.linalg.norm(pts - path[0], axis=1)
    out = np.full(len(pts), np.inf)
    a, ab = path[:-1], path[1:] - path[:-1]
    denom = np.maximum((ab * ab).sum(axis=1), 1e-12)
    for k in range(0, len(pts), 2048):  # in chunks: cells x segments can be large
        p = pts[k:k + 2048]
        t = np.clip(((p[:, None, :] - a[None]) * ab[None]).sum(axis=2) / denom[None], 0.0, 1.0)
        out[k:k + 2048] = np.linalg.norm(p[:, None, :] - (a[None] + t[..., None] * ab[None]), axis=2).min(axis=1)
    return out


def targets(solid: set[Cell], path: np.ndarray, reach: float = COVER_M) -> set[Cell]:
    if not solid or not len(path):
        return set()
    cells = sorted(solid)
    near = path_distance(cells, path) <= reach
    return {c for c, ok in zip(cells, near) if ok}


def seen_by(grid: Grid, views: list[View]) -> set[Cell]:
    out: set[Cell] = set()
    for v in views:
        out.update(map(tuple, grid.first_hits(v).tolist()))
    return out


def covered(target: set[Cell], seen: set[Cell]) -> set[Cell]:
    return target & grow(seen)


def blind_spots(missed: set[Cell]) -> list[dict]:
    """Missed cells in places (cells within SLACK of each other belong together), largest first."""
    left, out = set(missed), []
    while left:
        stack, group = [left.pop()], []
        while stack:
            c = stack.pop()
            group.append(c)
            for di in range(-SLACK, SLACK + 1):
                for dj in range(-SLACK, SLACK + 1):
                    n = (c[0] + di, c[1] + dj)
                    if n in left:
                        left.remove(n)
                        stack.append(n)
        if len(group) >= BLIND_MIN_CELLS:
            xs, ys = [centre(c)[0] for c in group], [centre(c)[1] for c in group]
            out.append({"x": round(float(np.mean(xs)), 2), "y": round(float(np.mean(ys)), 2),
                        "size": round(max(max(xs) - min(xs), max(ys) - min(ys)) + CELL, 2), "cells": len(group)})
    return sorted(out, key=lambda b: -b["cells"])[:BLIND_MAX]


@dataclass
class Mount:
    """A camera on the robot (base_link) and how wide it sees (rad)."""
    x: float
    y: float
    yaw: float
    fov: float


@dataclass
class LookPoint:
    x: float
    y: float
    t: float  # when the run that found it passed here: orders the look points along the route
    yaws: list[float] = field(default_factory=list)
    gain: int = 0  # missed cells it sees


def plan_looks(grid: Grid, target: set[Cell], seen: set[Cell], path: np.ndarray, times: np.ndarray,
               mounts: list[Mount], clear: callable = lambda x, y: True) -> tuple[list[LookPoint], set[Cell]]:
    """Look points along `path` (N x 2, passed at `times`) for the target cells `seen` leaves out; and the cells
    they would add. `clear(x, y)` vetoes places (keep-out zones nearby)."""
    missed = target - covered(target, seen)
    if not missed or len(path) < 1 or not mounts:
        return [], set()
    index = {c: k for k, c in enumerate(sorted(missed))}
    spots = _along(path, times)
    poses = []  # (x, y, t, yaw, missed cells it sees as index set)
    for x, y, t in spots:
        if not grid.free(x, y, LOOK_TURN_M) or not clear(x, y):
            continue
        for k in range(int(round(math.tau / LOOK_HEADING))):
            yaw = math.remainder(k * LOOK_HEADING, math.tau)
            sees = seen_by(grid, [camera_view(x, y, yaw, m.x, m.y, m.yaw, m.fov) for m in mounts])
            got = frozenset(index[c] for c in grow(sees) if c in index)
            if len(got) >= LOOK_MIN_GAIN:
                poses.append((x, y, t, yaw, got))
    left, points, added = set(index.values()), [], set()
    cells = sorted(missed)
    while poses:
        best = max(poses, key=lambda p: len(p[4] & left))
        gain = best[4] & left
        if len(gain) < LOOK_MIN_GAIN:
            break
        poses.remove(best)
        x, y, t, yaw, _ = best
        home = next((p for p in points if math.hypot(p.x - x, p.y - y) < LOOK_MERGE_M), None)
        if home is not None and len(home.yaws) < LOOK_HEADINGS:
            if all(abs(math.remainder(yaw - y0, math.tau)) >= LOOK_HEADING - 1e-6 for y0 in home.yaws):
                home.yaws.append(yaw)
                home.gain += len(gain)
            else:
                continue
        elif home is None and len(points) < LOOK_POINTS:
            points.append(LookPoint(x=x, y=y, t=t, yaws=[yaw], gain=len(gain)))
        else:
            continue
        left -= gain
        added |= {cells[k] for k in gain}
    return sorted(points, key=lambda p: p.t), added


def _along(path: np.ndarray, times: np.ndarray) -> list[tuple[float, float, float]]:
    """Places every LOOK_STEP_M along the path, with when the run was there."""
    out = [(float(path[0][0]), float(path[0][1]), float(times[0]))]
    since = 0.0
    for k in range(1, len(path)):
        seg = float(np.hypot(*(path[k] - path[k - 1])))
        since += seg
        if since >= LOOK_STEP_M:
            out.append((float(path[k][0]), float(path[k][1]), float(times[k])))
            since = 0.0
    return out
