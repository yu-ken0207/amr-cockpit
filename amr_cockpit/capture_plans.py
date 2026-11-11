"""Capture plans (docs/capture-plans.md): an area of the map, the tour over it and where it turns, what it records,
when it starts. Stored on their own, per map, under data/capture/plans/<id>/<version>.json: every save is a new
version, and a run records the version it drove.

Before a plan is saved, estimated or driven, its turns are put in the order the tour reaches them (each where it
lies along the path) and checked for room (turns.py): a full turn where the body fits every way round, else the
widest sector that fits (for a turn edited by hand: within the sector asked for), else none (not driven). Its legs
are checked too: one that runs through a keep-out zone or a wall (the body would touch it) is marked, for the page.
What the robot cannot get to from the dock (cut off by keep-out zones or walls) is left out: the default tour does
not go there, and a turn or leg put there by hand is marked cut_off and not driven.
"""
from __future__ import annotations

import math
import re
import shutil
import threading
import time
from pathlib import Path

import numpy as np

from typing import Callable

from . import area as ar
from . import planner as pl
from . import protocol as P
from . import turns as tn
from .adapters.base import MapData
from .safety import Body

CHECK_STEP_M = 0.05  # legs are checked for zones and walls at points this far apart

ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class PlanStore:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "capture" / "plans"
        self.lock = threading.Lock()

    def _dir(self, plan_id: str) -> Path:
        if not ID.match(plan_id):
            raise ValueError(f"bad plan id {plan_id!r}")
        return self.root / plan_id

    def versions(self, plan_id: str) -> list[int]:
        d = self._dir(plan_id)
        return sorted(int(p.stem) for p in d.glob("*.json") if p.stem.isdigit()) if d.exists() else []

    def plan(self, plan_id: str, version: int | None = None) -> P.CapturePlan | None:
        try:
            have = self.versions(plan_id)
            v = version if version is not None else (have[-1] if have else None)
            if v is None or v not in have:
                return None
            return P.CapturePlan.model_validate_json((self._dir(plan_id) / f"{v}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def plans(self, map_id: str | None = None) -> list[P.CapturePlan]:
        if not self.root.exists():
            return []
        out = [p for d in sorted(self.root.iterdir()) if ID.match(d.name) and (p := self.plan(d.name)) is not None]
        return [p for p in out if map_id is None or p.map_id == map_id]

    def save(self, plan: P.CapturePlan) -> P.CapturePlan:
        """As the next version."""
        with self.lock:
            have = self.versions(plan.id)
            plan = plan.model_copy(update={"version": (have[-1] if have else 0) + 1, "saved": time.time()})
            d = self._dir(plan.id)
            d.mkdir(parents=True, exist_ok=True)
            tmp = d / f"{plan.version}.json.tmp"
            tmp.write_text(plan.model_dump_json(indent=1), encoding="utf-8")
            tmp.replace(d / f"{plan.version}.json")
        return plan

    def delete(self, plan_id: str) -> bool:
        with self.lock:
            d = self._dir(plan_id)
            if not d.exists():
                return False
            shutil.rmtree(d)
            return True


# ---------- along the tour ----------
def on_line(points, x: float, y: float) -> tuple[float, float, float, tuple[float, float]]:
    """Where (x, y) is nearest a polyline: (m along it, how far off it, the way it goes there, that point)."""
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    if len(pts) == 1:
        pts = np.vstack([pts, pts])
    a, ab = pts[:-1], np.diff(pts, axis=0)
    n2 = np.maximum((ab ** 2).sum(axis=1), 1e-12)
    u = np.clip(((x - a[:, 0]) * ab[:, 0] + (y - a[:, 1]) * ab[:, 1]) / n2, 0.0, 1.0)
    near = a + ab * u[:, None]
    d = np.hypot(near[:, 0] - x, near[:, 1] - y)
    k = int(np.argmin(d))
    seg = np.sqrt(n2)
    along = float(np.concatenate([[0.0], np.cumsum(seg)])[k] + u[k] * seg[k])
    return along, float(d[k]), math.atan2(ab[k, 1], ab[k, 0]), (float(near[k, 0]), float(near[k, 1]))


def length(points) -> float:
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    return float(np.hypot(*np.diff(pts, axis=0).T).sum()) if len(pts) > 1 else 0.0


def project(pieces: list[list[tuple[float, float]]], x: float, y: float) -> tuple[float, float]:
    """Where (x, y) lies along the tour (m from its start, pieces one after another) and the way the tour goes there."""
    best, base = (math.inf, 0.0, 0.0), 0.0
    for piece in pieces:
        along, off, heading, _ = on_line(piece, x, y)
        if off < best[0] - 1e-9:
            best = (off, base + along, heading)
        base += length(piece)
    return best[1], best[2]


def stretch(points, s0: float, s1: float) -> list[tuple[float, float]]:
    """The part of a polyline from s0 to s1 m along it."""
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    arc = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])

    def at(s: float) -> tuple[float, float]:
        k = int(np.clip(np.searchsorted(arc, s), 1, len(arc) - 1))
        seg = arc[k] - arc[k - 1]
        p = pts[k - 1] + (pts[k] - pts[k - 1]) * ((s - arc[k - 1]) / seg if seg > 0 else 0.0)
        return float(p[0]), float(p[1])

    s0, s1 = max(0.0, s0), min(float(arc[-1]), s1)
    if s1 <= s0:
        return [at(s0)]
    inside = [(float(p[0]), float(p[1])) for p, s in zip(pts, arc) if s0 < s < s1]
    return [at(s0), *inside, at(s1)]


EDGE_TOL = 1e-3  # rad: a sector's ends are stored rounded (and typed in whole degrees), and stay where they were


def _within(a: float, b: float) -> np.ndarray:
    """Headings (turns.HEADINGS) in the counter-clockwise sector from a to b."""
    return ((tn.HEADINGS - a + EDGE_TOL) % math.tau) <= ((b - a) % math.tau) + 2 * EDGE_TOL


def fit(turn: P.CaptureTurn, walls: np.ndarray, zones: list[P.Zone], dock: tuple[float, float] | None,
        body: Body) -> P.CaptureTurn:
    """What the place allows: a full turn, the widest sector that fits (within the one asked for, when edited by
    hand), or none."""
    free = tn.free_headings(turn.x, turn.y, body, walls, zones, dock)
    asked = turn.sweep if not turn.auto else None
    if asked is not None:
        free = free & _within(*asked)
    got = tn.sector(free, turn.heading)
    if got is True:
        return turn.model_copy(update={"sweep": None, "fits": "full"})
    if got is None:
        return turn.model_copy(update={"sweep": asked, "fits": "none"})
    return turn.model_copy(update={"sweep": (round(got[0], 4), round(got[1], 4)), "fits": "sector"})


def check_legs(legs: list[P.CaptureLeg], m: MapData, zones: list[P.Zone], body: Body) -> list[P.CaptureLeg]:
    """Each leg marked where the body would touch a keep-out zone ("zone") or a wall or unknown space ("wall")."""
    half = max(abs(body.y0), abs(body.y1))
    grid = pl.Grid(m, zones, half, half)
    def issue_of(leg: P.CaptureLeg) -> str | None:
        found = None
        for a, b in zip(leg.points, leg.points[1:]):
            n = max(2, int(math.dist(a, b) / CHECK_STEP_M) + 1)
            for k in range(n):
                r, c = grid.to_cell((a[0] + (b[0] - a[0]) * k / (n - 1), a[1] + (b[1] - a[1]) * k / (n - 1)))
                if not (0 <= r < grid.h and 0 <= c < grid.w):
                    found = "wall"  # off the map
                elif grid.fenced[r * grid.w + c]:
                    return "zone"
                elif grid.blocked[r * grid.w + c]:
                    found = "wall"
        return found

    return [leg.model_copy(update={"issue": issue_of(leg)}) for leg in legs]


def prepare(plan: P.CapturePlan, walls: np.ndarray, zones: list[P.Zone], dock: tuple[float, float] | None,
            body: Body, m: MapData | None = None, reach: Callable[[tuple[float, float]], bool] | None = None
            ) -> P.CapturePlan:
    """The plan with its turns in the order the tour reaches them, each with the way the tour goes there and what
    the place allows; and with the map, its legs checked. With `reach` (planner.Planner.reachable, from the dock),
    turns and legs the robot cannot get to are marked cut_off."""
    lines = [leg.points for leg in plan.path]
    placed = []
    for i, t in enumerate(plan.turns):
        along, heading = project(lines, t.x, t.y) if lines else (float(i), t.heading)
        t = fit(t.model_copy(update={"heading": round(heading, 4)}), walls, zones, dock, body)
        if reach is not None and not reach((t.x, t.y)):
            t = t.model_copy(update={"fits": "cut_off"})
        placed.append((along, i, t))
    placed.sort(key=lambda p: (p[0], p[1]))
    legs = check_legs(plan.path, m, zones, body) if m is not None else plan.path
    if reach is not None:
        legs = [leg.model_copy(update={"issue": "cut_off"}) if not reach(tuple(leg.points[0])) else leg for leg in legs]
    return plan.model_copy(update={"turns": [t for _, _, t in placed], "path": legs})


def lay_out(m: MapData, zones: list[P.Zone], area_: P.CaptureArea, body: Body, start: tuple[float, float],
            walls: np.ndarray, dock: tuple[float, float] | None,
            reach: Callable[[tuple[float, float]], bool] | None = None) -> P.CaptureLayout:
    """An area's default tour (area.py) with its turns checked for room; with `reach`, nothing where the robot
    cannot get to from the dock."""
    half = max(abs(body.y0), abs(body.y1))
    lay = ar.layout(m, zones, (area_.x1, area_.y1, area_.x2, area_.y2), half, start, area_.two_lane_m,
                    area_.dead_ends, area_.lane_every_m, area_.single_every_m, reach)
    turns = [fit(P.CaptureTurn(x=round(t.x, 3), y=round(t.y, 3), heading=round(t.heading, 4)), walls, zones, dock, body)
             for t in lay.turns]
    r3 = lambda pts: [(round(x, 3), round(y, 3)) for x, y in pts]  # noqa: E731
    legs = check_legs([P.CaptureLeg(points=r3(p)) for p in lay.pieces if len(p) > 1], m, zones, body)
    return P.CaptureLayout(path=legs, turns=turns, left_out=[r3(p) for p in lay.left_out],
                           two_lane_m=lay.two_lane_m, one_lane_m=lay.one_lane_m)


def zigzag_leg(m: MapData, zones: list[P.Zone], z: P.CaptureZigzag, body: Body, start: tuple[float, float],
               route: Callable[[tuple[float, float], tuple[float, float]], list | None],
               reach: Callable[[tuple[float, float]], bool] | None = None) -> P.CaptureLeg | None:
    """A rectangle swept back and forth (area.zigzag) as a leg, checked; None where nothing fits (or, with `reach`,
    nothing the robot can get to)."""
    half = max(abs(body.y0), abs(body.y1))
    pts = ar.zigzag(m, zones, (z.x1, z.y1, z.x2, z.y2), half, z.spacing_m, start, route, reach)
    return check_legs([P.CaptureLeg(points=pts)], m, zones, body)[0] if len(pts) > 1 else None


def extent(plan: P.CapturePlan) -> P.CaptureArea:
    """What a plan covers: its area, and every leg and turn, also those drawn outside it."""
    xs = [x for leg in plan.path for x, _ in leg.points] + [t.x for t in plan.turns]
    ys = [y for leg in plan.path for _, y in leg.points] + [t.y for t in plan.turns]
    a = plan.area
    if a.x1 != a.x2 and a.y1 != a.y2:
        xs, ys = xs + [a.x1, a.x2], ys + [a.y1, a.y2]
    if not xs:
        return a
    return a.model_copy(update={"x1": min(xs), "y1": min(ys), "x2": max(xs), "y2": max(ys)})


def in_area(area_: P.CaptureArea, margin: float = 0.3):
    """Whether a camera standing at x, y is in the area (frames outside it are not kept)."""
    x1, x2 = sorted((area_.x1, area_.x2))
    y1, y2 = sorted((area_.y1, area_.y2))
    return lambda x, y: x1 - margin <= x <= x2 + margin and y1 - margin <= y <= y2 + margin
