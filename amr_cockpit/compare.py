"""Comparing a run with earlier runs of its route at the same time of day (docs/patrol-v2.md, step 3).

Per cell of the coverage grid, each run's lidar says occupied, seen free or nothing (coverage.Scans). The reference
runs are the route's earlier runs that started within SAME_TIME_S of the same clock time, the latest first, up to
REFS of them. Against them, a cell within `reach` of this run's path is

- new: occupied in this run, and more reference runs saw it free than found anything within TOL cells of it;
- gone: seen free in this run with nothing occupied within TOL, and more reference runs found it occupied than
  saw it free.

Cells that flipped between occupied and free VARIES_FLIPS times or more across the reference runs and this one
usually vary (chairs at desks). Changed cells within TOL of each other make one change; a change smaller than the
minimum size is left out, a usually varying one needs twice that, and one that someone marked normal (its cells
accepted in the state they have now) is left out too.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from . import coverage as cv

SAME_TIME_S = 3600
REFS = 8  # the latest reference run ("last night") and seven before it
TOL = 2  # cells (10 cm): runs are localised a few centimetres apart
VARIES_FLIPS = 3
CHANGES_MAX = 200

Box = tuple[int, int, int, int]


def same_time(a: float, b: float) -> bool:
    """Whether two runs started within SAME_TIME_S of the same local clock time, on any days."""
    ta, tb = time.localtime(a), time.localtime(b)
    d = abs((ta.tm_hour * 3600 + ta.tm_min * 60 + ta.tm_sec) - (tb.tm_hour * 3600 + tb.tm_min * 60 + tb.tm_sec))
    return min(d, 86400 - d) <= SAME_TIME_S


@dataclass
class Snapshot:
    """One run's lidar on a box of cells: where it found something, and where its rays passed freely."""
    run: str
    occ: np.ndarray
    free: np.ndarray

    @staticmethod
    def of(run: str, rows: dict[str, np.ndarray], box: Box) -> Snapshot:
        i0, j0, i1, j1 = box
        shape = (i1 - i0 + 1, j1 - j0 + 1)
        counts = {}
        for name in ("hits", "free"):
            a = np.zeros(shape, dtype=np.int64)
            r = rows.get(name)
            if r is not None and len(r):
                i, j = r[:, 0] - i0, r[:, 1] - j0
                ok = (i >= 0) & (i < shape[0]) & (j >= 0) & (j < shape[1])
                a[i[ok], j[ok]] = r[ok, 2]
            counts[name] = a
        occ = counts["hits"] >= cv.MIN_HITS
        free = ~occ & (counts["free"] >= cv.FREE_MIN) & (counts["free"] >= 4 * counts["hits"])
        return Snapshot(run, occ, free)


def dilate(a: np.ndarray, r: int) -> np.ndarray:
    """Cells within r (square) of a set one."""
    out = a.copy()
    h, w = a.shape
    for di in range(-r, r + 1):
        for dj in range(-r, r + 1):
            if not (di or dj):
                continue
            out[max(di, 0):h + min(di, 0), max(dj, 0):w + min(dj, 0)] |= \
                a[max(-di, 0):h + min(-di, 0), max(-dj, 0):w + min(-dj, 0)]
    return out


def region(path: np.ndarray, reach: float) -> tuple[Box, np.ndarray]:
    """The box around a path and, in it, the cells within `reach` of the path."""
    box = cv.Grid.around(path, reach + 0.5)
    i0, j0, i1, j1 = box
    ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
    cells = np.column_stack((ii.ravel(), jj.ravel()))
    near = cv.path_distance(cells, path) <= reach
    return box, near.reshape(ii.shape)


@dataclass
class Change:
    kind: str  # "new" | "gone"
    cells: list[cv.Cell]
    x: float
    y: float
    size: float  # m across
    varies: bool
    refs: list[str] = field(default_factory=list)  # reference runs that saw it the other way, latest first


def changes(now: Snapshot, refs: list[Snapshot], near: np.ndarray, box: Box, min_size: float,
            accepted: dict[str, set[cv.Cell]] | None = None) -> list[Change]:
    """This run's changes against the reference runs (latest first), largest first. `accepted`: per kind, cells
    someone marked normal."""
    if not refs:
        return []
    occ_near = [dilate(r.occ, TOL) for r in refs]
    ref_occ_near = np.sum(occ_near, axis=0)
    ref_free_clear = np.sum([r.free & ~o for r, o in zip(refs, occ_near)], axis=0)
    ref_occ = np.sum([r.occ for r in refs], axis=0)
    ref_free = np.sum([r.free & ~r.occ for r in refs], axis=0)
    new = now.occ & near & (ref_free_clear > ref_occ_near)
    gone = now.free & ~dilate(now.occ, TOL) & near & (ref_occ >= 1) & (ref_occ > ref_free)
    varies = _flips([*reversed(refs), now]) >= VARIES_FLIPS
    out = []
    for kind, mask in (("new", new), ("gone", gone)):
        ok = set(accepted.get(kind, set())) if accepted else set()
        for group in _groups(mask, box):
            xs = [(c[0] + 0.5) * cv.CELL for c in group]
            ys = [(c[1] + 0.5) * cv.CELL for c in group]
            size = max(max(xs) - min(xs), max(ys) - min(ys)) + cv.CELL
            at = [(c[0] - box[0], c[1] - box[1]) for c in group]
            vary = sum(bool(varies[a]) for a in at) * 2 > len(group)
            if size < min_size * (2 if vary else 1):
                continue
            if ok and sum(c in ok for c in group) * 2 > len(group):
                continue
            other = [r.run for r, o in zip(refs, occ_near)
                     if sum(bool((r.free[a] and not o[a]) if kind == "new" else r.occ[a]) for a in at) * 2 > len(group)]
            out.append(Change(kind, group, round(float(np.mean(xs)), 2), round(float(np.mean(ys)), 2), round(size, 2),
                              vary, other))
    out.sort(key=lambda c: -len(c.cells))
    return out[:CHANGES_MAX]


def _flips(snaps: list[Snapshot]) -> np.ndarray:
    """How often each cell went from occupied to free or back, oldest run first (cells with nothing seen skip)."""
    last = np.full(snaps[0].occ.shape, -1, dtype=np.int8)
    flips = np.zeros(snaps[0].occ.shape, dtype=np.int16)
    for s in snaps:
        occ = dilate(s.occ, TOL)
        state = np.where(occ, 1, np.where(s.free, 0, -1)).astype(np.int8)
        seen = state >= 0
        flips += (seen & (last >= 0) & (state != last)).astype(np.int16)
        last = np.where(seen, state, last)
    return flips


def _groups(mask: np.ndarray, box: Box) -> list[list[cv.Cell]]:
    """Set cells in groups: cells within TOL of each other belong together."""
    left = set(zip(*np.nonzero(mask)))
    out = []
    while left:
        stack, group = [left.pop()], []
        while stack:
            i, j = stack.pop()
            group.append((int(i) + box[0], int(j) + box[1]))
            for di in range(-TOL, TOL + 1):
                for dj in range(-TOL, TOL + 1):
                    n = (i + di, j + dj)
                    if n in left:
                        left.remove(n)
                        stack.append(n)
        out.append(group)
    return out


def best_frame(frames, x: float, y: float, fovs: dict[str, float], near_to=None):
    """The frame that shows (x, y) best: inside its field of view and within light range, the closest and most
    head-on; with `near_to` (a frame of another run), the one taken from the most similar spot and heading."""
    best, score = None, float("inf")
    for f in frames:
        if not f.photo or f.camera not in fovs:
            continue
        d = float(np.hypot(x - f.x, y - f.y))
        off = abs(float(np.remainder(np.arctan2(y - f.y, x - f.x) - f.yaw + np.pi, 2 * np.pi) - np.pi))
        if d < 0.2 or d > cv.LIGHT_M + 0.5 or off > fovs[f.camera] / 2 - 0.05:
            continue
        if near_to is not None:
            turn = abs(float(np.remainder(f.yaw - near_to.yaw + np.pi, 2 * np.pi) - np.pi))
            s = float(np.hypot(f.x - near_to.x, f.y - near_to.y)) + 0.6 * turn
        else:
            s = d + 0.6 * off
        if s < score:
            best, score = f, s
    return best


def moved_rows(rows: dict[str, np.ndarray], move) -> dict[str, np.ndarray]:
    """A run's lidar rows (i, j, n) from the map it ran on onto another one (maps.Move); cells that land together
    keep the larger count."""
    out = {}
    for name, r in rows.items():
        if r is None or not len(r):
            out[name] = r
            continue
        pts = move.points((r[:, :2].astype(float) + 0.5) * cv.CELL)
        cells = np.floor(pts / cv.CELL).astype(np.int64)
        merged: dict[tuple[int, int], int] = {}
        for (i, j), n in zip(cells.tolist(), r[:, 2].tolist()):
            merged[(i, j)] = max(merged.get((i, j), 0), int(n))
        out[name] = np.array([(i, j, n) for (i, j), n in merged.items()], dtype=np.int32).reshape(-1, 3)
    return out
