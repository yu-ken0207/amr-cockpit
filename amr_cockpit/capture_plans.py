"""Capture plans (docs/capture-plans.md): an area of the map, the tour over it and where it turns, what it records,
when it starts. Stored on their own, per map, under data/capture/plans/<id>/<version>.json: every save is a new
version, and a run records the version it drove.

Before a plan is saved, estimated or driven, its turns are put in the order the tour reaches them (each where it
lies along the path) and checked for room (turns.py): a full turn where the body fits every way round, else the
widest sector that fits (for a turn edited by hand: within the sector asked for), else none (not driven).
"""
from __future__ import annotations

import math
import re
import shutil
import threading
import time
from pathlib import Path

import numpy as np

from . import area as ar
from . import protocol as P
from . import turns as tn
from .adapters.base import MapData
from .safety import Body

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
def project(pieces: list[list[tuple[float, float]]], x: float, y: float) -> tuple[float, float]:
    """Where (x, y) lies along the tour (m from its start, pieces one after another) and the way the tour goes there."""
    best, base = (math.inf, 0.0, 0.0), 0.0
    for piece in pieces:
        pts = np.asarray(piece, dtype=float).reshape(-1, 2)
        if len(pts) == 1:
            pts = np.vstack([pts, pts])
        a, b = pts[:-1], pts[1:]
        ab = b - a
        n2 = np.maximum((ab ** 2).sum(axis=1), 1e-12)
        u = np.clip(((x - a[:, 0]) * ab[:, 0] + (y - a[:, 1]) * ab[:, 1]) / n2, 0.0, 1.0)
        near = a + ab * u[:, None]
        d = np.hypot(near[:, 0] - x, near[:, 1] - y)
        k = int(np.argmin(d))
        seg = np.sqrt(n2)
        along = base + float(np.concatenate([[0.0], np.cumsum(seg)])[k] + u[k] * seg[k])
        if d[k] < best[0] - 1e-9:
            best = (float(d[k]), along, math.atan2(ab[k, 1], ab[k, 0]))
        base += float(seg.sum())
    return best[1], best[2]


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


def prepare(plan: P.CapturePlan, walls: np.ndarray, zones: list[P.Zone], dock: tuple[float, float] | None,
            body: Body) -> P.CapturePlan:
    """The plan with its turns in the order the tour reaches them, each with the way the tour goes there and what
    the place allows."""
    placed = []
    for i, t in enumerate(plan.turns):
        along, heading = project(plan.path, t.x, t.y) if plan.path else (float(i), t.heading)
        placed.append((along, i, fit(t.model_copy(update={"heading": round(heading, 4)}), walls, zones, dock, body)))
    placed.sort(key=lambda p: (p[0], p[1]))
    return plan.model_copy(update={"turns": [t for _, _, t in placed]})


def lay_out(m: MapData, zones: list[P.Zone], area_: P.CaptureArea, body: Body, start: tuple[float, float],
            walls: np.ndarray, dock: tuple[float, float] | None) -> P.CaptureLayout:
    """An area's default tour (area.py) with its turns checked for room."""
    half = max(abs(body.y0), abs(body.y1))
    lay = ar.layout(m, zones, (area_.x1, area_.y1, area_.x2, area_.y2), half, start, area_.two_lane_m,
                    area_.dead_ends, area_.lane_every_m, area_.single_every_m)
    turns = [fit(P.CaptureTurn(x=round(t.x, 3), y=round(t.y, 3), heading=round(t.heading, 4)), walls, zones, dock, body)
             for t in lay.turns]
    r3 = lambda pts: [(round(x, 3), round(y, 3)) for x, y in pts]  # noqa: E731
    return P.CaptureLayout(path=[r3(p) for p in lay.pieces], turns=turns, left_out=[r3(p) for p in lay.left_out],
                           two_lane_m=lay.two_lane_m, one_lane_m=lay.one_lane_m)


def in_area(area_: P.CaptureArea, margin: float = 0.3):
    """Whether a camera standing at x, y is in the area (frames outside it are not kept)."""
    x1, x2 = sorted((area_.x1, area_.x2))
    y1, y2 = sorted((area_.y1, area_.y2))
    return lambda x, y: x1 - margin <= x <= x2 + margin and y1 - margin <= y <= y2 + margin
