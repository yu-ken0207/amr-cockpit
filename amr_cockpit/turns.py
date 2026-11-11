"""Where a turn on the spot fits (docs/capture-plans.md, "Turns"): the headings the robot's body can take at a place
without coming too close to the map's walls, a keep-out zone or the dock, and so the widest sector it can sweep.

The margins are the full-turn rules' radii (capture.py: ROOM_M from walls, ZONE_M from zones, DOCK_M from the dock,
which may sit below the lidar and is taken as a disc of DOCK_R) less the body's own circumradius, so a full turn fits
exactly where it used to, and where it does not, a sector often does: by a wall, a zone or the dock's corner.
"""
from __future__ import annotations

import math

import numpy as np

from . import coverage as cv
from .geometry import rect_perimeter
from .protocol import Zone
from .safety import Body

STEP = math.radians(5)
HEADINGS = np.arange(0.0, math.tau - 1e-9, STEP)
MIN_SECTOR = math.radians(30)  # a narrower sector is not worth stopping for
ROOM_M = cv.LOOK_TURN_M  # as capture.py: free room a full turn needs from the walls...
ZONE_M = cv.LOOK_ZONE_M  # ...and from keep-out zones
DOCK_R = 0.3  # the dock, as a disc round where the robot docks
MIN_MARGIN = 0.03


def circumradius(body: Body) -> float:
    return max(math.hypot(x, y) for x in (body.x0, body.x1) for y in (body.y0, body.y1))


def _hits(pts: np.ndarray, x: float, y: float, body: Body, margin: float) -> np.ndarray:
    """For each heading in HEADINGS, whether any of `pts` falls inside the body (grown by `margin`) standing at x, y."""
    if not len(pts):
        return np.zeros(len(HEADINGS), dtype=bool)
    dx, dy = pts[:, 0] - x, pts[:, 1] - y
    c, s = np.cos(HEADINGS)[:, None], np.sin(HEADINGS)[:, None]
    fx, fy = c * dx + s * dy, -s * dx + c * dy  # into the body's frame, every heading at once
    out_x = np.maximum(np.maximum(body.x0 - fx, fx - body.x1), 0.0)
    out_y = np.maximum(np.maximum(body.y0 - fy, fy - body.y1), 0.0)
    return (np.hypot(out_x, out_y) <= margin).any(axis=1)  # the body grown with round corners: reach r + margin


def free_headings(x: float, y: float, body: Body, walls: np.ndarray, zones: list[Zone],
                  dock: tuple[float, float] | None) -> np.ndarray:
    """Per heading in HEADINGS: the body fits there."""
    r = circumradius(body)
    wall_m, zone_m = max(ROOM_M - r, MIN_MARGIN), max(ZONE_M - r, MIN_MARGIN)
    if any(min(z.x1, z.x2) <= x <= max(z.x1, z.x2) and min(z.y1, z.y2) <= y <= max(z.y1, z.y2) for z in zones):
        return np.zeros(len(HEADINGS), dtype=bool)
    near = walls[np.hypot(walls[:, 0] - x, walls[:, 1] - y) <= r + wall_m + 0.1] if len(walls) else walls
    blocked = _hits(np.asarray(near, dtype=float).reshape(-1, 2), x, y, body, wall_m)
    for z in zones:
        x0, x1 = sorted((z.x1, z.x2))
        y0, y1 = sorted((z.y1, z.y2))
        if math.hypot(max(x0 - x, 0.0, x - x1), max(y0 - y, 0.0, y - y1)) <= r + zone_m:
            blocked |= _hits(rect_perimeter(x0, x1, y0, y1, 0.03), x, y, body, zone_m)
    if dock is not None and math.hypot(dock[0] - x, dock[1] - y) <= r + wall_m + DOCK_R:
        ring = np.linspace(0.0, math.tau, 64, endpoint=False)
        disc = np.vstack([np.column_stack([dock[0] + rad * np.cos(ring), dock[1] + rad * np.sin(ring)])
                          for rad in (DOCK_R, DOCK_R / 2)] + [np.array([dock])])
        blocked |= _hits(disc, x, y, body, wall_m)
    return ~blocked


def sector(free: np.ndarray, heading: float | None = None) -> tuple[float, float] | None | bool:
    """From `free_headings`: True for a full turn; (from, to) for the widest sector that fits (turning counter-
    clockwise from `from` to `to`), the one with `heading` in it when there is one; None when nothing worth it fits."""
    if free.all():
        return True
    if not free.any():
        return None
    n = len(free)
    start = int(np.argmin(free))  # a blocked heading: runs of free ones then never wrap past it
    runs, k = [], 0
    while k < n:
        i = (start + k) % n
        if free[i]:
            first = i
            while k < n and free[(start + k) % n]:
                k += 1
            runs.append((first, (start + k - 1) % n))
        else:
            k += 1
    width = [((b - a) % n) * STEP for a, b in runs]
    best = max(range(len(runs)), key=lambda j: width[j])
    if heading is not None:
        h = int(round((heading % math.tau) / STEP)) % n
        mine = [j for j, (a, b) in enumerate(runs) if (h - a) % n <= (b - a) % n]
        if mine and width[mine[0]] >= MIN_SECTOR:
            best = mine[0]
    if width[best] < MIN_SECTOR:
        return None
    a, b = runs[best]
    return math.remainder(a * STEP, math.tau), math.remainder(b * STEP, math.tau)


def sweep_of(from_to: tuple[float, float]) -> float:
    """How far a sector turns (rad, counter-clockwise from `from` to `to`)."""
    return (from_to[1] - from_to[0]) % math.tau
