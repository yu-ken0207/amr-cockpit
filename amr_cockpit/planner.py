"""Route planning on the robot's map: around walls, unknown space and keep-out zones.

It runs on the server because the robot is also routed with no page open (going home on low battery,
patrols). The page asks the server for routes, so what it shows is what the robot will drive.

The map is coarsened (2 x 2 map cells per planning cell), walls and unknown space are grown by the body's
half width plus a margin, zones are grown the same way, and an 8-connected A* finds the path. Corners that a
straight line can skip are dropped.

Walls and zones are treated differently. The robot avoids walls by itself, and maps carry clutter that was
there when they were made (chair legs next to a dock once closed its only way out), so the room kept from walls
is relaxed step by step until a route exists, but never tighter than the normal room beside a zone (unless right
by the start or the goal): on 2026-11-09 a route led a robot carrying a shelf through a squeeze between a wall and a
zone, the robot would not drive it and took the open way instead, straight into the zone. Away from zones a squeeze
is fine: at worst the robot finds its own way round, or reports it cannot pass and the route stops.
Zones are only known to the cockpit: the robot's own driving between corners drifts toward open space and does
not know a zone is there, so zones always keep the generous room, and cells near a zone cost extra, so a wide
way round wins over a gap between a zone and a wall.
"""
from __future__ import annotations

import copy
import heapq
import math
import threading
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .adapters.base import MapData
from .protocol import Zone

COARSE = 2  # map cells per planning cell, each way
MARGIN = 0.05  # m beyond the body's half width
EXTRA_ROOM = 0.12  # m: plan with this much more room first so corners stay off walls and zones
# Room kept from walls, beyond the half width, tried in turn: generous, normal, then tighter for map clutter.
WALL_ROOM = (MARGIN + EXTRA_ROOM, MARGIN, -0.05, None)  # None: only the walls themselves
# Room tighter than MARGIN is allowed away from zones (beyond a zone's room plus this), and anywhere this close
# to the start or the goal (clutter by a dock or a saved place).
ZONE_SQUEEZE_M = 1.0
ENDS_SQUEEZE_M = 1.0
ZONE_NEAR = 0.3  # m beyond a zone's room: cells this close cost extra...
NEAR_COST = 2.0  # ...per cell, so a route squeezing past a zone needs to save this much to be chosen
ESCAPE_CELLS = 6  # a start inside grown space (next to a wall, on the dock) may cross this many grown cells
APPROACH_CELLS = 6  # how far from a goal in grown space to look for a free cell to approach it from
SQRT2 = math.sqrt(2)
MOVES = ((-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
         (-1, -1, SQRT2), (-1, 1, SQRT2), (1, -1, SQRT2), (1, 1, SQRT2))

Point = tuple[float, float]


@dataclass(frozen=True)
class Route:
    points: list[Point]  # from the start to the goal
    length: float  # m


class Grid:
    """Blocked planning cells for one map, zone set and margin."""

    def __init__(self, m: MapData, zones: list[Zone], wall_inflate: float, zone_inflate: float):
        k = COARSE
        occ = m.occupancy
        self.h, self.w = occ.shape[0] // k, occ.shape[1] // k
        self.cell = m.resolution * k
        self.origin_x, self.origin_y = m.origin_x, m.origin_y
        self.top = occ.shape[0] * m.resolution  # map height in metres
        solid = (occ[: self.h * k, : self.w * k] != 0).reshape(self.h, k, self.w, k).any(axis=(1, 3))
        rad = math.ceil(wall_inflate / self.cell - 1e-9)
        padded = np.pad(solid, rad)
        walls = np.zeros_like(solid)
        for dr in range(-rad, rad + 1):
            for dc in range(-rad, rad + 1):
                if dr * dr + dc * dc <= rad * rad:
                    walls |= padded[rad + dr: rad + dr + self.h, rad + dc: rad + dc + self.w]
        fenced, near = np.zeros_like(solid), np.zeros_like(solid)
        for z in zones:
            for mask, grow in ((fenced, zone_inflate), (near, zone_inflate + ZONE_NEAR)):
                r0, c0 = self.to_cell((min(z.x1, z.x2) - grow, max(z.y1, z.y2) + grow))
                r1, c1 = self.to_cell((max(z.x1, z.x2) + grow, min(z.y1, z.y2) - grow))
                mask[max(0, r0): min(self.h - 1, r1) + 1, max(0, c0): min(self.w - 1, c1) + 1] = True
        self.near = near.ravel().tolist()
        self.solid = solid.ravel().tolist()  # the walls themselves: never crossed
        self.fenced = fenced.ravel().tolist()  # zones: never crossed, never a goal
        self.hard = (solid | fenced).ravel().tolist()  # walls and zones: nothing goes through them to a goal
        self.blocked = (walls | fenced).ravel().tolist()

    def tight_away_from_zones(self, base: Grid, near_zone: list[bool], ends: list[Point], radius: float) -> Grid:
        """This grid, but as `base` (more room from walls) where `near_zone` is set, except within `radius` of
        the given ends."""
        out = copy.copy(self)
        out.blocked = [b if z else t for t, b, z in zip(self.blocked, base.blocked, near_zone)]
        rad = math.ceil(radius / self.cell)
        for p in ends:
            r0, c0 = self.to_cell(p)
            for dr in range(-rad, rad + 1):
                for dc in range(-rad, rad + 1):
                    r, c = r0 + dr, c0 + dc
                    if dr * dr + dc * dc <= rad * rad and self.inside(r, c):
                        out.blocked[r * self.w + c] = self.blocked[r * self.w + c]
        return out

    def to_cell(self, p: Point) -> tuple[int, int]:
        return math.floor((self.top - (p[1] - self.origin_y)) / self.cell), math.floor((p[0] - self.origin_x) / self.cell)

    def to_world(self, rc: tuple[int, int]) -> Point:
        return self.origin_x + (rc[1] + 0.5) * self.cell, self.origin_y + self.top - (rc[0] + 0.5) * self.cell

    def inside(self, r: int, c: int) -> bool:
        return 0 <= r < self.h and 0 <= c < self.w

    def clear_line(self, a: tuple[int, int], b: tuple[int, int], cells: list[bool], free: set[int] = frozenset()) -> bool:
        """No blocked cell strictly between two cells (cells in `free` count as open)."""
        n = max(abs(b[0] - a[0]), abs(b[1] - a[1])) * 2
        for i in range(1, n):
            r, c = round(a[0] + (b[0] - a[0]) * i / n), round(a[1] + (b[1] - a[1]) * i / n)
            idx = r * self.w + c
            if cells[idx] and idx not in free:
                return False
        return True

    def astar(self, start: tuple[int, int], goal: tuple[int, int]) -> tuple[list[tuple[int, int]], set[int]] | None:
        """Shortest 8-connected path between two cells, without cutting corners, and the grown cells it used to
        leave the start. The start may be in grown space (the robot is there); it leaves through grown cells
        only, never through a wall."""
        w, b, solid, near = self.w, self.blocked, self.solid, self.near
        if not self.inside(*start) or not self.inside(*goal) or b[goal[0] * w + goal[1]]:
            return None
        s, g = start[0] * w + start[1], goal[0] * w + goal[1]

        def heuristic(i: int) -> float:
            dr, dc = abs(i // w - goal[0]), abs(i % w - goal[1])
            return max(dr, dc) + (SQRT2 - 1) * min(dr, dc)

        dist, prev, escape = {s: 0.0}, {s: -1}, {s}
        heap = [(heuristic(s), s)]
        done: set[int] = set()
        while heap:
            _, cur = heapq.heappop(heap)
            if cur == g:
                break
            if cur in done:
                continue
            done.add(cur)
            r, c = divmod(cur, w)
            leaving = cur in escape
            for dr, dc, cost in MOVES:
                nr, nc = r + dr, c + dc
                if not self.inside(nr, nc):
                    continue
                n = nr * w + nc
                from_escape = (leaving and b[n] and not solid[n]
                               and max(abs(nr - start[0]), abs(nc - start[1])) <= ESCAPE_CELLS)
                if b[n] and not from_escape:
                    continue
                if dr and dc and not leaving and (b[r * w + nc] or b[nr * w + c]):
                    continue
                nd = dist[cur] + cost + (NEAR_COST if near[n] else 0.0)
                if nd < dist.get(n, math.inf):
                    dist[n], prev[n] = nd, cur
                    if from_escape:
                        escape.add(n)
                    heapq.heappush(heap, (nd + heuristic(n), n))
        if g not in dist:
            return None
        cells, i = [], g
        while i != -1:
            cells.append(divmod(i, w))
            i = prev[i]
        return cells[::-1], escape

    def flood(self, start: tuple[int, int]) -> bytearray:
        """Per cell: whether `astar` from `start` gets there (the same moves, the same way out of grown space)."""
        w, b, solid = self.w, self.blocked, self.solid
        seen = bytearray(self.h * w)
        if not self.inside(*start):
            return seen
        s = start[0] * w + start[1]
        seen[s], escape, todo = 1, {s}, [s]
        while todo:
            cur = todo.pop()
            r, c = divmod(cur, w)
            leaving = cur in escape
            for dr, dc, _ in MOVES:
                nr, nc = r + dr, c + dc
                if not self.inside(nr, nc):
                    continue
                n = nr * w + nc
                if seen[n]:
                    continue
                from_escape = (leaving and b[n] and not solid[n]
                               and max(abs(nr - start[0]), abs(nc - start[1])) <= ESCAPE_CELLS)
                if b[n] and not from_escape:
                    continue
                if dr and dc and not leaving and (b[r * w + nc] or b[nr * w + c]):
                    continue
                seen[n] = 1
                if from_escape:
                    escape.add(n)
                todo.append(n)
        return seen

    def simplify(self, cells: list[tuple[int, int]], escape: set[int]) -> list[tuple[int, int]]:
        """Drop cells that a straight line can skip, so the route has few corners."""
        if len(cells) <= 2:
            return cells
        out, anchor = [cells[0]], 0
        for i in range(2, len(cells)):
            if not self.clear_line(cells[anchor], cells[i], self.blocked, escape):
                out.append(cells[i - 1])
                anchor = i - 1
        out.append(cells[-1])
        return out

    def approach(self, goal: tuple[int, int]) -> tuple[int, int] | None:
        """The nearest free cell near a goal that sits in grown space, with no zone in between."""
        best = None
        for dr in range(-APPROACH_CELLS, APPROACH_CELLS + 1):
            for dc in range(-APPROACH_CELLS, APPROACH_CELLS + 1):
                r, c = goal[0] + dr, goal[1] + dc
                if not self.inside(r, c) or self.blocked[r * self.w + c]:
                    continue
                d = dr * dr + dc * dc
                if (best is None or d < best[0]) and self.clear_line((r, c), goal, self.hard):
                    best = (d, (r, c))
        return best[1] if best else None

    def route(self, start: Point, goal: Point, reach: bool) -> Route | None:
        s, g = self.to_cell(start), self.to_cell(goal)
        if not self.inside(*g) or self.fenced[g[0] * self.w + g[1]]:
            return None
        end = g
        if self.blocked[g[0] * self.w + g[1]]:
            if not reach:
                return None
            end = self.approach(g)
            if end is None:
                return None
        found = self.astar(s, end)
        if found is None:
            return None
        cells, escape = found
        corners = [self.to_world(c) for c in self.simplify(cells, escape)[1:-1]]
        if end != g:
            corners.append(self.to_world(end))
        points = [start, *corners, goal]
        length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))
        return Route(points=points, length=length)


class Planner:
    """Plans on the current map; grids are cached per zone set."""

    def __init__(self, half_width: float):
        self.half_width = half_width
        self.lock = threading.Lock()
        self.map: MapData | None = None
        self.cache: dict[tuple, Grid] = {}
        self.reach_cache: dict[tuple, Callable[[Point], bool]] = {}

    def set_map(self, m: MapData | None) -> None:
        with self.lock:
            self.map, self.cache, self.reach_cache = m, {}, {}

    def _grid(self, zones: list[Zone], wall_inflate: float, zone_inflate: float) -> Grid | None:
        key = (wall_inflate, zone_inflate, tuple((z.x1, z.y1, z.x2, z.y2) for z in zones))
        with self.lock:
            if self.map is None:
                return None
            grid = self.cache.get(key)
            if grid is None:
                if len(self.cache) > 12:
                    self.cache = {}
                grid = self.cache[key] = Grid(self.map, zones, wall_inflate, zone_inflate)
            return grid

    def plan(self, start: Point, goal: Point, zones: list[Zone], reach: bool = False,
             half_width: float | None = None) -> Route | None:
        """Route from start to goal, or None. With `reach` the goal may sit close to walls (the robot's own
        command does the last bit, e.g. docking); a goal inside a zone is never reached. `half_width` replaces
        the robot's own, for a wider load such as a shelf."""
        half = self.half_width if half_width is None else half_width
        zone_inflate = half + MARGIN + EXTRA_ROOM
        for room in WALL_ROOM:
            wall_inflate = 0.0 if room is None else half + room
            grid = self._grid(zones, wall_inflate, zone_inflate)
            if grid is None:
                return None
            if room is None or room < MARGIN:  # tight for map clutter, but not beside a zone
                normal = self._grid(zones, half + MARGIN, zone_inflate)
                beside = self._grid(zones, half + MARGIN, zone_inflate + ZONE_SQUEEZE_M)
                if normal is None or beside is None:
                    return None
                grid = grid.tight_away_from_zones(normal, beside.fenced, [start, goal], ENDS_SQUEEZE_M)
            route = grid.route(start, goal, reach)
            if route is not None:
                return route
        return None

    def reachable(self, start: Point, zones: list[Zone]) -> Callable[[Point], bool] | None:
        """Whether `plan(start, goal, zones, reach=True)` finds a way to a goal, for many goals at once: what the
        roomiest grid it tries reaches from `start`. A place cut off by keep-out zones or walls is not. (`plan` also
        squeezes past a zone within ENDS_SQUEEZE_M of the goal; this does not, so a goal reached only through such
        a squeeze counts as cut off.) None without a map."""
        half = self.half_width
        zone_inflate = half + MARGIN + EXTRA_ROOM
        tight = self._grid(zones, 0.0, zone_inflate)
        normal = self._grid(zones, half + MARGIN, zone_inflate)
        beside = self._grid(zones, half + MARGIN, zone_inflate + ZONE_SQUEEZE_M)
        if tight is None or normal is None or beside is None:
            return None
        s = tight.to_cell(start)
        key = (s, tuple((z.x1, z.y1, z.x2, z.y2) for z in zones))
        with self.lock:
            hit = self.reach_cache.get(key)
        if hit is not None:
            return hit
        grid = tight.tight_away_from_zones(normal, beside.fenced, [start], ENDS_SQUEEZE_M)
        seen, w = grid.flood(s), grid.w

        def ok(p: Point) -> bool:
            r, c = grid.to_cell(p)
            if not grid.inside(r, c) or grid.fenced[r * w + c]:
                return False
            if not grid.blocked[r * w + c]:
                return bool(seen[r * w + c])
            near = grid.approach((r, c))
            return near is not None and bool(seen[near[0] * w + near[1]])

        with self.lock:
            if len(self.reach_cache) > 8:
                self.reach_cache = {}
            self.reach_cache[key] = ok
        return ok
