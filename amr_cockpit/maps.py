"""Maps the cockpit has seen, and lining a new map up with an old one.

Making a new map on the robot (after furniture moved, say) gives it a new id and, usually, a frame of its own: the
same desk sits at other coordinates. Everything the cockpit keeps is in map coordinates: keep-out zones, patrol
stops, accepted changes, and the records earlier runs are compared with. So every map is kept here when it is
loaded (data/maps/<id>/), and `align` finds the turn and shift that puts the old map's walls onto the new one's:
every 2 degrees, the best shift by cross-correlation (FFT), then finer around the best, scored by how many of the
old walls land within TOL_M of a new wall. A move, once someone has confirmed it, is kept (moves.json), so records
made on the old map can still be compared with runs on the new one.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .adapters.base import MapData, Place

GRID_M = 0.1  # alignment works on this coarser grid
TOL_M = 0.1
COARSE = math.radians(2.0)
FINE = math.radians(0.25)
STILL_M = 0.02  # a saved place this close to where it stood on the old map was not brought over with it
SHIFT_M = 0.1  # a move that takes a place less far than this leaves it where it belongs anyway


@dataclass
class Move:
    """Map coordinates on the old map to the new one: turn by theta about the origin, then shift by (x, y)."""
    x: float
    y: float
    theta: float

    def point(self, x: float, y: float) -> tuple[float, float]:
        c, s = math.cos(self.theta), math.sin(self.theta)
        return self.x + c * x - s * y, self.y + s * x + c * y

    def points(self, pts: np.ndarray) -> np.ndarray:
        c, s = math.cos(self.theta), math.sin(self.theta)
        return np.column_stack((self.x + c * pts[:, 0] - s * pts[:, 1], self.y + s * pts[:, 0] + c * pts[:, 1]))

    def yaw(self, yaw: float) -> float:
        return math.remainder(yaw + self.theta, math.tau)

    def inverse(self) -> Move:
        c, s = math.cos(self.theta), math.sin(self.theta)
        return Move(-(c * self.x + s * self.y), -(-s * self.x + c * self.y), -self.theta)

    def then(self, other: Move) -> Move:
        """This move followed by `other`."""
        x, y = other.point(self.x, self.y)
        return Move(x, y, math.remainder(self.theta + other.theta, math.tau))


def moved_zone(move: Move, z):
    """A rectangle (a keep-out zone, an area: x1, y1, x2, y2) moved, as the box around it once turned."""
    c = move.points(np.array([[z.x1, z.y1], [z.x2, z.y1], [z.x2, z.y2], [z.x1, z.y2]]))
    lo, hi = c.min(axis=0), c.max(axis=0)
    return z.model_copy(update={"x1": round(float(lo[0]), 2), "y1": round(float(lo[1]), 2),
                                "x2": round(float(hi[0]), 2), "y2": round(float(hi[1]), 2)})


def walls(m: MapData) -> np.ndarray:
    """The map's occupied cells as points (map frame, cell centres)."""
    rows, cols = np.nonzero(m.occupancy == 1)
    h = m.occupancy.shape[0]
    return np.column_stack((m.origin_x + (cols + 0.5) * m.resolution, m.origin_y + (h - rows - 0.5) * m.resolution))


def surfaces(m: MapData) -> np.ndarray:
    """The occupied cells next to free ones (map frame, cell centres): what aligning goes by. The inside of a
    filled block matches itself one cell over just as well, which would let an alignment settle a cell off."""
    occ, free = m.occupancy == 1, m.occupancy == 0
    near = np.zeros_like(free)
    near[1:, :] |= free[:-1, :]
    near[:-1, :] |= free[1:, :]
    near[:, 1:] |= free[:, :-1]
    near[:, :-1] |= free[:, 1:]
    rows, cols = np.nonzero(occ & near)
    h = m.occupancy.shape[0]
    return np.column_stack((m.origin_x + (cols + 0.5) * m.resolution, m.origin_y + (h - rows - 0.5) * m.resolution))


def align(old: np.ndarray, new: np.ndarray) -> tuple[Move, float]:
    """The move that best puts `old` wall points onto `new` ones, and the share of old points it brings within
    TOL_M of a new one (0 to 1)."""
    if not len(old) or not len(new):
        return Move(0.0, 0.0, 0.0), 0.0
    lo = new.min(axis=0) - 2.0
    size = np.ceil((new.max(axis=0) + 2.0 - lo) / GRID_M).astype(int) + 1
    shape = tuple(int(2 ** math.ceil(math.log2(n + 64))) for n in size)
    target = np.zeros(shape, dtype=bool)
    ti = np.floor((new - lo) / GRID_M).astype(int)
    target[ti[:, 0], ti[:, 1]] = True
    tf = np.fft.rfft2(_grow(target, 1).astype(float))
    old_c, centre = old.mean(axis=0), new.mean(axis=0)  # turn the old walls about their middle, start on the new middle

    def placed(theta: float) -> tuple[float, Move]:
        c, s = math.cos(theta), math.sin(theta)
        turned_c = np.array([c * old_c[0] - s * old_c[1], s * old_c[0] + c * old_c[1]])
        start = Move(float(centre[0] - turned_c[0]), float(centre[1] - turned_c[1]), theta)
        src = np.zeros(shape)
        si = np.floor((start.points(old) - lo) / GRID_M).astype(int) % np.array(shape)
        src[si[:, 0], si[:, 1]] = 1.0
        corr = np.fft.irfft2(tf * np.conj(np.fft.rfft2(src)), s=shape)
        k = np.unravel_index(int(np.argmax(corr)), shape)
        di = k[0] if k[0] < shape[0] // 2 else k[0] - shape[0]
        dj = k[1] if k[1] < shape[1] // 2 else k[1] - shape[1]
        return float(corr[k]), Move(start.x + di * GRID_M, start.y + dj * GRID_M, theta)

    _, t0 = max((placed(t)[0], t) for t in np.arange(-math.pi, math.pi, COARSE))
    fine = [placed(t)[1] for t in np.arange(t0 - COARSE, t0 + COARSE + 1e-9, FINE)]
    move = _refine(max(fine, key=lambda m: share_near(m, old[::4], new)), old, new)
    return move, share_near(move, old, new)


def _refine(move: Move, old: np.ndarray, new: np.ndarray) -> Move:
    """Rounds of matching each old point to its nearest new one and solving for the best turn and shift, on finer
    and finer grids (10, 5, then 2.5 cm): walls are lines, and a coarse match slides along them."""
    pts = old[::2] if len(old) > 4000 else old
    for cell, rounds in ((0.10, 6), (0.05, 6), (0.025, 4)):
        grid: dict[tuple[int, int], list[int]] = {}
        for k, (i, j) in enumerate(np.floor(new / cell).astype(int).tolist()):
            grid.setdefault((i, j), []).append(k)
        for _ in range(rounds):
            src, dst = [], []
            for p, (x, y) in zip(pts, move.points(pts).tolist()):
                ci, cj = math.floor(x / cell), math.floor(y / cell)
                best, bd = None, (1.5 * cell) ** 2
                for di in (-1, 0, 1):
                    for dj in (-1, 0, 1):
                        for k in grid.get((ci + di, cj + dj), ()):
                            d = (new[k, 0] - x) ** 2 + (new[k, 1] - y) ** 2
                            if d < bd:
                                best, bd = k, d
                if best is not None:
                    src.append(p)
                    dst.append(new[best])
            if len(src) < 10:
                break
            a, b = np.array(src), np.array(dst)
            ma, mb = a.mean(axis=0), b.mean(axis=0)
            h = (a - ma).T @ (b - mb)
            theta = math.atan2(h[0, 1] - h[1, 0], h[0, 0] + h[1, 1])
            c, s_ = math.cos(theta), math.sin(theta)
            t = mb - np.array([c * ma[0] - s_ * ma[1], s_ * ma[0] + c * ma[1]])
            move = Move(float(t[0]), float(t[1]), float(theta))
    return move


def _grow(a: np.ndarray, r: int) -> np.ndarray:
    out = a.copy()
    h, w = a.shape
    for di in range(-r, r + 1):
        for dj in range(-r, r + 1):
            if di or dj:
                out[max(di, 0):h + min(di, 0), max(dj, 0):w + min(dj, 0)] |= \
                    a[max(-di, 0):h + min(-di, 0), max(-dj, 0):w + min(-dj, 0)]
    return out


def left_behind(old: list[Place], now: list[Place], move: Move) -> list[tuple[Place, tuple[float, float, float]]]:
    """The robot's saved places that stayed where they stood on the old map although the map moved under them, and
    where each belongs now (x, y, theta). A Kachaka map updated in its app keeps the places' coordinates (2026-11-16:
    the printer 1.4 m off on the new drawing), and no API moves them: someone drags them in the app. A place moved
    since, saved again, or gone is not listed."""
    here = {p.id: p for p in now}
    out = []
    for o in old:
        to = move.point(o.x, o.y)
        if math.hypot(to[0] - o.x, to[1] - o.y) < SHIFT_M:
            continue
        p = here.get(o.id)
        if p is not None and math.hypot(p.x - o.x, p.y - o.y) < STILL_M:
            out.append((p, (to[0], to[1], move.yaw(o.theta))))
    return out


def share_near(move: Move, old: np.ndarray, new: np.ndarray) -> float:
    """How many of the old wall points the move brings within TOL_M of a new one (0 to 1)."""
    if not len(old):
        return 0.0
    cells = {(int(x), int(y)) for x, y in np.floor(new / TOL_M).astype(int)}
    landed = np.floor(move.points(old) / TOL_M).astype(int)
    hit = sum(any((x + dx, y + dy) in cells for dx in (-1, 0, 1) for dy in (-1, 0, 1)) for x, y in landed)
    return hit / len(old)


SAFE = re.compile(r"[^A-Za-z0-9_.-]")


class MapArchive:
    """Every map the cockpit loaded (data/maps/<id>/map.png and meta.json), and the confirmed moves between them."""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "maps"
        self.lock = threading.Lock()

    def _path(self, map_id: str) -> Path:
        return self.dir / SAFE.sub("_", map_id)

    def keep(self, m: MapData, as_id: str | None = None, again: bool = False) -> None:
        """Keep a map (under its id, or `as_id`); one kept already stays unless `again`."""
        p = self._path(as_id or m.map_id)
        if (p / "meta.json").exists() and not again:
            return
        p.mkdir(parents=True, exist_ok=True)
        (p / "map.png").write_bytes(m.png)
        np.save(p / "occupancy.npy", m.occupancy)
        (p / "meta.json").write_text(json.dumps({"map_id": as_id or m.map_id, "resolution": m.resolution,
                                                 "origin_x": m.origin_x, "origin_y": m.origin_y, "version": m.version,
                                                 "kept": time.time()}), encoding="utf-8")

    def ids(self) -> list[str]:
        """The maps kept (their ids as kept, old drawings with their version)."""
        out = []
        for p in sorted(self.dir.glob("*/meta.json")) if self.dir.exists() else []:
            try:
                out.append(json.loads(p.read_text(encoding="utf-8"))["map_id"])
            except (OSError, ValueError, KeyError):
                continue
        return out

    def load(self, map_id: str) -> MapData | None:
        p = self._path(map_id)
        try:
            meta = json.loads((p / "meta.json").read_text(encoding="utf-8"))
            return MapData(map_id=meta["map_id"], png=(p / "map.png").read_bytes(), occupancy=np.load(p / "occupancy.npy"),
                           resolution=meta["resolution"], origin_x=meta["origin_x"], origin_y=meta["origin_y"],
                           version=meta.get("version"))
        except (OSError, ValueError, KeyError):
            return None

    def keep_places(self, map_id: str, places: list[Place]) -> None:
        """The robot's saved places as they stand on this map (places.json): to tell, once the map is moved, which
        of them stayed behind."""
        p = self._path(map_id)
        if not (p / "meta.json").exists():
            return
        tmp = p / f"places.{threading.get_ident()}.tmp"  # two at once: when the map and the places arrive together
        tmp.write_text(json.dumps([{"id": q.id, "name": q.name, "x": q.x, "y": q.y, "theta": q.theta} for q in places],
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(p / "places.json")

    def places(self, map_id: str) -> list[Place] | None:
        try:
            rows = json.loads((self._path(map_id) / "places.json").read_text(encoding="utf-8"))
            return [Place(r["id"], r["name"], r["x"], r["y"], r["theta"]) for r in rows]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def drawn_on(self, width: int, height: int, resolution: float, origin_x: float, origin_y: float) -> list[str]:
        """The kept maps with this grid (size, cells, origin): which drawing a map made from one of them (the office
        twin's) is in the frame of."""
        out = []
        for map_id in self.ids():
            m = self.load(map_id)
            if m is not None and m.occupancy.shape == (height, width) and abs(m.resolution - resolution) <= 1e-6 \
                    and abs(m.origin_x - origin_x) <= 1e-3 and abs(m.origin_y - origin_y) <= 1e-3:
                out.append(map_id)
        return out

    def last_move_to(self, map_id: str) -> tuple[str, Move] | None:
        """The map most lately brought over onto `map_id`, and the move it took."""
        into = [m for m in self.moves() if m["to"] == map_id]
        if not into:
            return None
        m = max(into, key=lambda m: m.get("at", 0))
        return m["from"], Move(m["x"], m["y"], m["theta"])

    def mark_current(self, map_id: str) -> None:
        """The map the robot is on now, for when it cannot be asked (current.json)."""
        if map_id == self.current():
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / "current.json.tmp"
        tmp.write_text(json.dumps({"map_id": map_id, "at": time.time()}), encoding="utf-8")
        tmp.replace(self.dir / "current.json")

    def current(self) -> str | None:
        """The map the robot was on when it last answered."""
        try:
            return json.loads((self.dir / "current.json").read_text(encoding="utf-8")).get("map_id") or None
        except (OSError, ValueError, AttributeError):
            return None

    def moves(self) -> list[dict]:
        try:
            return json.loads((self.dir / "moves.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def add_move(self, old: str, new: str, move: Move, share: float) -> None:
        with self.lock:
            moves = [m for m in self.moves() if m["from"] != old]
            moves.append({"from": old, "to": new, "x": move.x, "y": move.y, "theta": move.theta, "share": round(share, 3),
                          "at": time.time()})
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self.dir / "moves.tmp"
            tmp.write_text(json.dumps(moves, indent=1), encoding="utf-8")
            tmp.replace(self.dir / "moves.json")

    def move_between(self, old: str, new: str) -> Move | None:
        """The confirmed move from map `old` to map `new`, following moves made in between; None if there is none."""
        if old == new:
            return Move(0.0, 0.0, 0.0)
        step = {m["from"]: m for m in self.moves()}
        total, at, seen = Move(0.0, 0.0, 0.0), old, set()
        while at in step and at not in seen:
            seen.add(at)
            m = step[at]
            total = total.then(Move(m["x"], m["y"], m["theta"]))
            at = m["to"]
            if at == new:
                return total
        return None
