"""How well a capture plan should photograph the place for a 3D reconstruction, before it runs (capture-plans.md,
step 3).

A reconstruction ties photos together where the same surface is seen from different places, and is sharp where it
is seen from several directions. So for each surface near the plan's way (the map's walls and furniture), it works
out from the plan's turns and legs, as the cameras will see them:
- from how many directions it is seen (as a run's own "clear": `clear_views` of 12, within `clear_within_m`), and
- from how many places (a turn is a place; a leg, every PLACE_M of it).

Good: seen from enough directions and from at least two places. Weak: seen, but not both. Missed: not seen at all.
A turn that sees nothing in common with any other place near it (another turn, or a stretch of leg) is lonely: its
photos will not tie to the others (the
office's first captures came out smeared where turns half a metre apart saw nothing in common).
"""
from __future__ import annotations

import math
import time

import numpy as np

from . import capture_plans as cp
from . import coverage as cv
from . import protocol as P
from .capture import POPCOUNT, _bins, _dilate

TURN_STEP = math.radians(15)  # headings a turn is looked at in (directions are told apart in 30° steps)
LEG_STEP_M, PLACE_M = 0.1, 0.5
NEAR_TURN_M, SHARED_MIN = 2.0, 0.05  # a turn shares at least this share of what it sees with one this close


def views(plan: P.CapturePlan, mounts: dict[str, cv.Mount], cams: list[str]) -> list[tuple[cv.View, int, int | None]]:
    """The plan's camera views: (view, place, turn index or None)."""
    out, place = [], 0
    ms = [mounts[c] for c in cams if c in mounts]
    for k, t in enumerate(plan.turns):
        if t.fits not in ("full", "sector") or not t.photograph:
            continue
        if t.sweep is None:
            heads = np.arange(0.0, math.tau, TURN_STEP)
        else:
            a, b = t.sweep
            heads = a + np.arange(0.0, (b - a) % math.tau + 1e-9, TURN_STEP)
        for h in heads:
            out += [(cv.camera_view(t.x, t.y, float(h), m.x, m.y, m.yaw, m.fov), place, k) for m in ms]
        place += 1
    for leg in plan.path:
        if leg.issue == "cut_off" or not leg.photograph:
            continue
        pts = np.asarray(leg.points, dtype=float)
        walked = 0.0
        for a, b in zip(pts[:-1], pts[1:]):
            n = float(np.hypot(*(b - a)))
            h = math.atan2(b[1] - a[1], b[0] - a[0])
            for s in np.arange(0.0, n, LEG_STEP_M):
                q = a + (b - a) * (s / n)
                p = place + int((walked + s) / PLACE_M)
                out += [(cv.camera_view(float(q[0]), float(q[1]), h, m.x, m.y, m.yaw, m.fov), p, None) for m in ms]
            walked += n
        place += int(walked / PLACE_M) + 1
    return out


def forecast(plan: P.CapturePlan, walls: np.ndarray, mounts: dict[str, cv.Mount], settings: P.CaptureSettings
             ) -> P.CaptureForecast:
    """`plan` as prepared (turns checked for room); `walls`: the map's occupied cells (map frame points)."""
    t0 = time.time()
    cams = [c for c in settings.cameras if c in mounts]
    vs = views(plan, mounts, cams)
    if not vs or not len(walls):
        return P.CaptureForecast(version=plan.version, cell=cv.CELL, good=[], weak=[], missed=[], share=0.0,
                                 lonely=[], seconds=round(time.time() - t0, 1))
    where = np.array([[v.x, v.y] for v, _, _ in vs])
    ext = cp.extent(plan)
    x1, x2, y1, y2 = min(ext.x1, ext.x2) - 1.0, max(ext.x1, ext.x2) + 1.0, min(ext.y1, ext.y2) - 1.0, max(ext.y1, ext.y2) + 1.0
    walls = np.asarray(walls, dtype=float)
    walls = walls[(walls[:, 0] >= x1) & (walls[:, 0] <= x2) & (walls[:, 1] >= y1) & (walls[:, 1] <= y2)]
    solid = {cv.cell_of(x, y) for x, y in walls}
    targets = cv.targets(solid, where[::5])
    grid = cv.Grid(cv.Grid.around(np.vstack([where, walls]) if len(walls) else where, 0.5), solid)
    seen = np.zeros(grid.occ.shape, dtype=np.uint16)
    last = np.full(grid.occ.shape, -1, dtype=np.int32)
    places = np.zeros(grid.occ.shape, dtype=np.int16)
    by_place: dict[int, set] = {}
    at: dict[int, list] = {}
    turn_place: dict[int, int] = {}
    for v, place, turn in vs:
        hits = grid.first_hits(v, reach=settings.clear_within_m)
        if not len(hits):
            continue
        ii, jj = hits[:, 0] - grid.i0, hits[:, 1] - grid.j0
        np.bitwise_or.at(seen, (ii, jj), _bins(hits, v.x, v.y))
        new = last[ii, jj] != place
        places[ii[new], jj[new]] += 1
        last[ii[new], jj[new]] = place
        by_place.setdefault(place, set()).update(map(tuple, hits.tolist()))
        at.setdefault(place, []).append((v.x, v.y))
        if turn is not None:
            turn_place[turn] = place
    seen = _dilate(seen)
    good, weak, missed = [], [], []
    for c in sorted(targets):
        i, j = c[0] - grid.i0, c[1] - grid.j0
        dirs = POPCOUNT[seen[i, j]]
        n = int(places[max(0, i - 1):i + 2, max(0, j - 1):j + 2].max())  # the surface's neighbourhood, as for directions
        if dirs >= settings.clear_views and n >= 2:
            good.append(c)
        elif dirs > 0:
            weak.append(c)
        else:
            missed.append(c)
    centre = {p: np.mean(xy, axis=0) for p, xy in at.items()}
    lonely = []
    for k, mine in turn_place.items():
        t, cells = plan.turns[k], by_place[mine]
        near = [o for o in by_place if o != mine and math.hypot(*(centre[o] - (t.x, t.y))) <= NEAR_TURN_M]
        best = max((len(cells & by_place[o]) / max(1, min(len(cells), len(by_place[o]))) for o in near), default=0.0)
        if best < SHARED_MIN:
            lonely.append((round(t.x, 2), round(t.y, 2)))
    total = len(targets)
    return P.CaptureForecast(version=plan.version, cell=cv.CELL, good=good, weak=weak, missed=missed,
                             share=round(len(good) / total, 3) if total else 0.0, lonely=lonely,
                             seconds=round(time.time() - t0, 1))
