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

import math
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


OTHER_CAMERA_M = 1.0  # matching another run's frame: a different camera counts as standing this much farther away


def best_frame(frames, x: float, y: float, fovs: dict[str, float], near_to=None):
    """The frame that shows (x, y) best: inside its field of view and within light range, the closest and most
    head-on; with `near_to` (a frame of another run), the one taken from the most similar spot and heading, by the
    same camera when one took a near enough view (cameras differ in exposure and light: on 2026-11-13 a front photo
    lit by the headlight against a back one in the dark showed nothing an agent could compare)."""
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
            s += OTHER_CAMERA_M if f.camera != near_to.camera else 0.0
        else:
            s = d + 0.6 * off
        if s < score:
            best, score = f, s
    return best


BOX_HEIGHT_M = (0.02, 0.3, 0.6)  # a change is marked from just above the floor up to about its width, within these
# (the lidar sees no heights: a bin 0.3 m across stood 0.3 m high, a chair 0.65 m across needs the most)
BOX_PAD_PX = 12


def box_in_photo(frame, x: float, y: float, size: float, cam, intr, photo_size: tuple[int, int] | None = None):
    """Where a change at (x, y), `size` m across, stands in a frame's photo: (x0, y0, x1, y1) pixels, or None when it
    is not in view. `frame` has where the camera stood and looked on the map (x, y, yaw); `cam` its height and tilt
    (adapters.base.Camera); `intr` its intrinsics, or None for a typical field of view. On 2026-11-13 agents
    comparing two photos of a change named the wrong thing (a chair for a bin): nothing said where to look."""
    w, h = photo_size or ((intr.width, intr.height) if intr else (1280, 720))
    if intr is not None:
        sx, sy = w / intr.width, h / intr.height
        fx, cx, fy, cy = intr.K[0] * sx, intr.K[2] * sx, intr.K[4] * sy, intr.K[5] * sy
        dist = np.array(intr.D, dtype=np.float64) if any(intr.D) else None
    else:
        fx = fy = w / (2 * math.tan(math.radians(103) / 2))
        cx, cy, dist = w / 2, h / 2, None
    th = getattr(cam, "pitch", 0.0)  # tilted down
    c, s = math.cos(frame.yaw), math.sin(frame.yaw)
    pts = []
    top = min(max(size, BOX_HEIGHT_M[1]), BOX_HEIGHT_M[2])
    for side in (-size / 2, size / 2):
        for z in (BOX_HEIGHT_M[0], top):
            dx, dy = x - frame.x, y - frame.y
            fwd, left = c * dx + s * dy, -s * dx + c * dy
            left += side
            up = z - getattr(cam, "z", 0.07)
            zo = fwd * math.cos(th) - up * math.sin(th)
            if zo < 0.1:  # behind the camera or right at it
                return None
            pts.append((-left / zo, (-fwd * math.sin(th) - up * math.cos(th)) / zo))
    xy = np.array(pts, dtype=np.float64)
    if dist is not None:
        try:
            import cv2
            k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], dtype=np.float64)
            obj = np.column_stack([xy, np.ones(len(xy))])
            uv = cv2.projectPoints(obj, np.zeros(3), np.zeros(3), k, dist)[0].reshape(-1, 2)
        except ImportError:
            uv = np.column_stack([xy[:, 0] * fx + cx, xy[:, 1] * fy + cy])
    else:
        uv = np.column_stack([xy[:, 0] * fx + cx, xy[:, 1] * fy + cy])
    x0, y0 = uv.min(axis=0) - BOX_PAD_PX
    x1, y1 = uv.max(axis=0) + BOX_PAD_PX
    if x1 < 0 or y1 < 0 or x0 > w or y0 > h:
        return None
    return (int(max(0, x0)), int(max(0, y0)), int(min(w, x1)), int(min(h, y1)))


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


# ---------- looks (patrol-v2.md, 3b): the same spot, a different look ----------

LOOK_SIM = 0.4  # a patch this unlike every patch near it in the reference frame has changed
LOOK_PATCHES = 3  # changed patches touching, at least
LOOK_FRAMES = 2  # frames that saw the same change
LOOK_POSE_M, LOOK_TURN = 0.25, math.radians(10)  # how close the reference frame's pose must be
LOOK_NEAR = (1, 3)  # rows and columns around a patch searched in the reference frame (the poses differ a little)
LOOK_SAME_M = 0.4  # changes seen this close together are one


@dataclass
class LookChange:
    x: float
    y: float
    size: float
    photo: str
    ref_photo: str
    frames: int


def near_best(a: np.ndarray, b: np.ndarray, near: tuple[int, int] = LOOK_NEAR) -> np.ndarray:
    """For each patch of `a` (h x w x d, unit length), its best similarity to the patches of `b` around it."""
    h, w, d = a.shape
    s = a.reshape(-1, d).astype(np.float32) @ b.reshape(-1, d).astype(np.float32).T
    r, c = np.divmod(np.arange(h * w), w)
    window = (np.abs(r[:, None] - r[None, :]) <= near[0]) & (np.abs(c[:, None] - c[None, :]) <= near[1])
    return np.where(window, s, -1.0).max(axis=1).reshape(h, w)


def masked_patches(regions, size: tuple[int, int], shape: tuple[int, int], margin: int = 1) -> np.ndarray:
    """Patches (h x w) that a frame's masked areas (x0, y0, x1, y1 in its pixels) touch, and `margin` around."""
    out = np.zeros(shape, dtype=bool)
    sw, sh = shape[1] / size[0], shape[0] / size[1]
    for x0, y0, x1, y1 in regions:
        c0, c1 = max(0, int(x0 * sw) - margin), min(shape[1], int(np.ceil(x1 * sw)) + margin)
        r0, r1 = max(0, int(y0 * sh) - margin), min(shape[0], int(np.ceil(y1 * sh)) + margin)
        out[r0:r1, c0:c1] = True
    return out


def look_changes(now_frames, now_feats: dict, ref_frames, ref_feats: dict, grid: cv.Grid, fovs: dict[str, float],
                 sizes: dict[str, tuple[int, int]], skip: list[tuple[float, float]] = (),
                 min_size: float = 0.15) -> list[LookChange]:
    """Places that look different from the reference run's photos of them, though their shape did not change:
    each frame against the reference frame taken from about the same pose, patch by patch; changed patches
    placed on the map along their bearing; kept when LOOK_FRAMES frames saw them. `skip`: changes already found
    by shape."""
    pool: dict[str, list] = {}
    for g in ref_frames:
        if g.photo in ref_feats:
            pool.setdefault(g.camera, []).append(g)
    seen = []
    for f in now_frames:
        if f.photo not in now_feats or f.camera not in fovs or f.camera not in sizes:
            continue
        g = min(pool.get(f.camera, []), default=None,
                key=lambda g: math.hypot(g.x - f.x, g.y - f.y) + 0.6 * abs(math.remainder(g.yaw - f.yaw, math.tau)))
        if g is None or math.hypot(g.x - f.x, g.y - f.y) > LOOK_POSE_M \
                or abs(math.remainder(g.yaw - f.yaw, math.tau)) > LOOK_TURN:
            continue
        a, b = now_feats[f.photo], ref_feats[g.photo]
        changed = near_best(a, b) < LOOK_SIM
        changed &= ~masked_patches(f.masked, sizes[f.camera], changed.shape)
        changed &= ~masked_patches(g.masked, sizes[g.camera], changed.shape)
        h, w = changed.shape
        for group in _groups(changed, (0, 0, h - 1, w - 1)):
            if len(group) < LOOK_PATCHES:
                continue
            cols = [c for _, c in group]
            bearing = (w / 2 - (np.mean(cols) + 0.5)) / (w / 2) * math.tan(fovs[f.camera] / 2)
            angle = f.yaw + math.atan(bearing)
            at = grid.ray(f.x, f.y, angle, cv.LIGHT_M + 0.5)
            if at is None:
                continue
            dist = math.hypot(at[0] - f.x, at[1] - f.y)
            size = (max(cols) - min(cols) + 1) * fovs[f.camera] / w * dist
            seen.append((at[0], at[1], size, f.photo, g.photo, len(group)))
    out: list[LookChange] = []
    for x, y, size, photo, ref, n in sorted(seen, key=lambda s: -s[5]):
        if any(math.hypot(x - sx, y - sy) < LOOK_SAME_M for sx, sy in skip):
            continue
        same = next((c for c in out if math.hypot(c.x - x, c.y - y) < LOOK_SAME_M), None)
        if same is None:
            out.append(LookChange(round(x, 2), round(y, 2), round(size, 2), photo, ref, 1))
        else:
            same.frames += 1
            same.size = max(same.size, round(size, 2))
    return [c for c in out if c.frames >= LOOK_FRAMES and c.size >= min_size]


# ---------- the fast layer (patrol-v2.md, 3c): changes noticed while driving ----------

LIVE_EVERY_S = 2.0
LIVE_SAME_M = 0.5  # a change this close to one already handed out is the same one


class LiveShape:
    """While a run drives: cells within `reach` of the robot that the lidar now finds occupied where the reference
    runs saw free floor (the rule for new above, on the run's lidar so far). A group that reaches the minimum size
    is offered on every check until it is handed out, so one the caller has no room for yet comes back; one that
    someone marked normal is left out, as at the end.

    Only new: seen free from the part of a run driven so far, a cell is often rays passing under furniture or past
    a dark surface the laser does not come back from, and later scans from elsewhere find it occupied. On a real
    run on 2026-11-09, all 21 gone groups offered while driving were occupied by the end, while the one gone change
    the end found was right. So something gone is reported when the run ends."""

    def __init__(self, refs: list[Snapshot], box: Box, min_size: float, reach: float,
                 accepted: set[cv.Cell] | None = None):
        self.box, self.min_size, self.reach = box, min_size, reach
        occ_near = [dilate(r.occ, TOL) for r in refs]
        self.new_ok = np.sum([r.free & ~o for r, o in zip(refs, occ_near)], axis=0) > np.sum(occ_near, axis=0)
        self.accepted = accepted or set()  # cells someone marked normal with something there
        self.handed: list[tuple[float, float]] = []

    def check(self, scans: cv.Scans, x: float, y: float) -> list[Change]:
        """The changes within reach of (x, y) big enough and not handed out yet, from the run's lidar so far."""
        i0, j0 = self.box[0], self.box[1]
        h, w = self.new_ok.shape
        r = math.ceil(self.reach / cv.CELL)
        ci, cj = math.floor(x / cv.CELL), math.floor(y / cv.CELL)
        # the square around the robot, in cells, inside both this box and the scans' own
        lo_i = max(ci - r, i0, scans.i0)
        hi_i = min(ci + r, i0 + h - 1, scans.i0 + scans.hits.shape[0] - 1)
        lo_j = max(cj - r, j0, scans.j0)
        hi_j = min(cj + r, j0 + w - 1, scans.j0 + scans.hits.shape[1] - 1)
        if lo_i > hi_i or lo_j > hi_j:
            return []
        a0, a1, b0, b1 = lo_i - i0, hi_i - i0 + 1, lo_j - j0, hi_j - j0 + 1
        si, sj = lo_i - scans.i0, lo_j - scans.j0
        ii, jj = np.meshgrid(np.arange(lo_i, hi_i + 1), np.arange(lo_j, hi_j + 1), indexing="ij")
        within = np.hypot((ii + 0.5) * cv.CELL - x, (jj + 0.5) * cv.CELL - y) <= self.reach
        occ = scans.hits[si:si + a1 - a0, sj:sj + b1 - b0] >= cv.MIN_HITS
        sub = (a0 + i0, b0 + j0, a1 - 1 + i0, b1 - 1 + j0)
        out = []
        for group in _groups(occ & within & self.new_ok[a0:a1, b0:b1], sub):
            xs = [(c[0] + 0.5) * cv.CELL for c in group]
            ys = [(c[1] + 0.5) * cv.CELL for c in group]
            size = max(max(xs) - min(xs), max(ys) - min(ys)) + cv.CELL
            cx, cy = float(np.mean(xs)), float(np.mean(ys))
            if size < self.min_size or any(math.hypot(hx - cx, hy - cy) < LIVE_SAME_M for hx, hy in self.handed):
                continue
            if self.accepted and sum(c in self.accepted for c in group) * 2 > len(group):
                continue
            out.append(Change("new", group, round(cx, 2), round(cy, 2), round(size, 2), False))
        return out

    def hand(self, c: Change) -> None:
        """`c` went out: it is not offered again, nor anything within LIVE_SAME_M of it."""
        self.handed.append((c.x, c.y))
