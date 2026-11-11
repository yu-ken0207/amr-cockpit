"""A capture plan's default path over an area of the map (docs/capture-plans.md, "The default path: an area").

Where the robot's centre may be (the planner's grid: walls and unknown space grown by the body's half width and the
planner's margin, keep-out zones by their room) is thinned to its centre lines, so a corridor, an aisle or the way
round a desk island each become a line, joined where they meet. Branches that only run into a room's corners are
dropped (shorter than SPUR_K times their junction's clearance), small obstacles are ignored (the robot drives round
them by itself), and what lies outside the rectangle is cut off. Then each line:
- wall to wall at least `two_lane_m` (and room for lanes LANE_GAP_M apart): two lanes, each in the middle of its
  half, out along one and back along the other;
- narrower: one lane down the middle, out and back;
- a narrow dead end (an aisle between desks) is left out unless `dead_ends`; a wide one is a corridor's end and stays.
The tour is Tarry's walk of the lines from the one nearest the start: every line once each way, keeping right at
junctions, so on a two-lane line each lane is driven once. Turns: every `lane_every` m on each lane of a two-lane
line, the lanes staggered by half that; every `single_every` m on a one-lane line (on the way out only); one at each
junction and at each end. Pieces of the area the rectangle leaves unconnected are toured one after another.
Where two lanes meet at a junction, one may overshoot the start of the next: the short back-and-forth between them
is taken out (`tidy`), since the robot drives the path as it is.

`zigzag` sweeps a rectangle back and forth instead, in lines along its longer side.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from . import planner as pl
from .adapters.base import MapData
from .protocol import Zone

PAD_M = 2.0  # the lines are worked out this far beyond the rectangle, so a corridor it cuts keeps its middle
HOLE_M2 = 1.0  # grown obstacles smaller than this (chairs, pillars) are driven round, not toured round
SPUR_K = 1.5  # a branch to an end shorter than this many times its junction's clearance runs into a corner
SPUR_MIN_M = 0.3
LANE_GAP_M = 0.2  # two lanes at least this far apart, or one
LANE_WALL_M = 0.03  # a lane keeps this much inside the room the planner leaves from walls
END_GAP_M = 0.3  # no lane turn this close to a lane's ends (the junction's or the end's own turn is there)
MERGE_M = 0.35  # a turn this close to an earlier one is the same turn
SPLIT_MIN_M = 0.6  # a line changes between two lanes and one only for a stretch at least this long
SMOOTH = 5  # points either side when smoothing a line for its direction
SIMPLIFY_M = 0.05
ZIG_M = 0.8  # a link this short between two sharp turns (the lanes overshooting each other at a junction)...
ZIG_TURN = math.radians(130)  # ...turning back by more than this at both ends: the link becomes its midpoint
ZIGZAG_MIN_M = 0.3  # a zigzag line with less free run than this is left out

Point = tuple[float, float]
Cell = tuple[int, int]
RING = ((-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1))  # clockwise from straight up
NEIGH = ((-1, 0), (0, 1), (1, 0), (0, -1), (-1, 1), (1, 1), (1, -1), (-1, -1))  # 4-neighbours first


@dataclass
class Edge:
    a: int  # node at the first point
    b: int  # node at the last point
    pts: np.ndarray  # K x 2, world, from a to b
    clear: np.ndarray  # K: how far the centre may move sideways at each point (m)
    cells: list[Cell] = field(default_factory=list)  # the line cells between the two nodes

    @property
    def length(self) -> float:
        return float(np.hypot(*np.diff(self.pts, axis=0).T).sum()) if len(self.pts) > 1 else 0.0


@dataclass
class Graph:
    nodes: list[Point]
    kinds: list[str]  # "junction", "end" (a dead end), "cut" (where the rectangle cuts a line), "loop"
    clear: list[float]  # clearance at each node (m)
    cells: list[list[Cell]]  # the cells of each node
    edges: list[Edge] = field(default_factory=list)

    def degree(self, n: int) -> int:
        return sum((e.a == n) + (e.b == n) for e in self.edges)


@dataclass
class Turn:
    x: float
    y: float
    heading: float  # the way the tour goes there


@dataclass
class AreaLayout:
    pieces: list[list[Point]]  # the tour, one polyline per piece of the area, in the order driven
    turns: list[Turn]  # in the order the tour reaches them
    left_out: list[list[Point]]  # narrow dead ends not toured (dead_ends off), centre lines
    two_lane_m: float  # metres of line toured as two lanes...
    one_lane_m: float  # ...and as one


# ---------- grid helpers ----------
def _shift(a: np.ndarray, dr: int, dc: int) -> np.ndarray:
    out = np.zeros_like(a)
    h, w = a.shape
    out[max(0, dr):h + min(0, dr), max(0, dc):w + min(0, dc)] = a[max(0, -dr):h + min(0, -dr), max(0, -dc):w + min(0, -dc)]
    return out


def dilate(a: np.ndarray, eight: bool = True) -> np.ndarray:
    out = a.copy()
    for dr, dc in NEIGH[:8 if eight else 4]:
        out |= _shift(a, dr, dc)
    return out


def clearance(free: np.ndarray) -> np.ndarray:
    """Cells from each free cell to the nearest blocked one (octagonal distance: 4- and 8-steps in turn)."""
    d = np.zeros(free.shape, dtype=float)
    reached = ~free
    frontier = reached.copy()
    k = 0
    while True:
        k += 1
        new = dilate(frontier, eight=k % 2 == 0) & ~reached
        if not new.any():
            return d
        d[new] = k
        reached |= new
        frontier = new


def components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """8-connected components of `mask`: labels (0 outside it) and how many."""
    lab = np.zeros(mask.shape, dtype=np.int32)
    h, w = mask.shape
    n = 0
    for r0, c0 in zip(*np.nonzero(mask)):
        if lab[r0, c0]:
            continue
        n += 1
        lab[r0, c0] = n
        todo = [(r0, c0)]
        while todo:
            r, c = todo.pop()
            for dr, dc in NEIGH:
                rr, cc = r + dr, c + dc
                if 0 <= rr < h and 0 <= cc < w and mask[rr, cc] and not lab[rr, cc]:
                    lab[rr, cc] = n
                    todo.append((rr, cc))
    return lab, n


def fill_small(blocked: np.ndarray, max_cells: int) -> np.ndarray:
    """Blocked blobs of at most `max_cells` that do not touch the border, made free."""
    lab, n = components(blocked)
    if not n:
        return blocked
    sizes = np.bincount(lab.ravel(), minlength=n + 1)
    border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])).tolist())
    small = np.array([False] + [bool(sizes[i] <= max_cells and i not in border) for i in range(1, n + 1)])
    return blocked & ~small[lab]


# ---------- centre lines ----------
def thin(img: np.ndarray) -> np.ndarray:
    """Zhang-Suen thinning, then cells no line needs taken out: one-cell-wide centre lines, connected as before."""
    img = img.astype(np.uint8).copy()
    while True:
        changed = False
        for step in (0, 1):
            p = np.pad(img, 1)
            n = [p[1 + dr:p.shape[0] - 1 + dr, 1 + dc:p.shape[1] - 1 + dc] for dr, dc in RING]
            b = sum(x.astype(np.int16) for x in n)
            a = sum(((n[i] == 0) & (n[(i + 1) % 8] == 1)).astype(np.int16) for i in range(8))
            up, right, down, left = n[0], n[2], n[4], n[6]
            c1, c2 = (up * right * down, right * down * left) if step == 0 else (up * right * left, up * down * left)
            gone = (img == 1) & (b >= 2) & (b <= 6) & (a == 1) & (c1 == 0) & (c2 == 0)
            if gone.any():
                img[gone] = 0
                changed = True
        if not changed:
            return minimal(img.astype(bool))


def _nbrs(sk: np.ndarray, r: int, c: int) -> list[Cell]:
    h, w = sk.shape
    return [(r + dr, c + dc) for dr, dc in NEIGH if 0 <= r + dr < h and 0 <= c + dc < w and sk[r + dr, c + dc]]


def _hang_together(cells: list[Cell]) -> bool:
    """Whether cells (all next to one cell) are 8-connected among themselves."""
    seen, todo = {cells[0]}, [cells[0]]
    while todo:
        r, c = todo.pop()
        for q in cells:
            if q not in seen and abs(q[0] - r) <= 1 and abs(q[1] - c) <= 1:
                seen.add(q)
                todo.append(q)
    return len(seen) == len(cells)


def minimal(sk: np.ndarray) -> np.ndarray:
    """Cells whose neighbours hang together without them (the corners of staircases), taken out one at a time."""
    sk = sk.copy()
    changed = True
    while changed:
        changed = False
        for r, c in np.argwhere(sk):
            nb = _nbrs(sk, int(r), int(c))
            if len(nb) >= 2 and _hang_together(nb):
                sk[r, c] = False
                changed = True
    return sk


def graph(sk: np.ndarray, d: np.ndarray, to_world, cut_at: np.ndarray | None = None) -> Graph:
    """The line cells as a graph: clumps of cells with other than two neighbours (junctions, ends) are nodes, the runs
    between them edges. `d`: clearance (m) per cell; `cut_at`: cells where the rectangle cut a line."""
    count = np.zeros(sk.shape, dtype=np.int16)
    for dr, dc in NEIGH:
        count += _shift(sk, dr, dc).astype(np.int16)
    count = np.where(sk, count, 0)
    is_node = sk & (count != 2)
    lab, n = components(is_node)
    g = Graph([], [], [], [])
    node_of: dict[Cell, int] = {}
    for k in range(1, n + 1):
        cells = [(int(r), int(c)) for r, c in np.argwhere(lab == k)]
        mid = np.mean(cells, axis=0)
        rep = min(cells, key=lambda q: (q[0] - mid[0]) ** 2 + (q[1] - mid[1]) ** 2)
        g.nodes.append(to_world(rep))
        g.kinds.append("junction" if any(count[q] >= 3 for q in cells) else
                       ("cut" if cut_at is not None and any(cut_at[q] for q in cells) else "end"))
        g.clear.append(float(d[rep]))
        g.cells.append(cells)
        for q in cells:
            node_of[q] = k - 1
    seen: set[Cell] = set()

    def run_from(a: int, first: Cell) -> None:
        run, cur = [first], first
        seen.add(first)
        while True:
            nxt = [q for q in _nbrs(sk, *cur) if q not in node_of and q not in seen]
            if not nxt:
                break
            cur = nxt[0]
            seen.add(cur)
            run.append(cur)
        ends = [node_of[q] for q in _nbrs(sk, *cur) if q in node_of]
        others = [x for x in ends if x != a]
        if others:
            b = others[0]
        elif a in ends and len(run) > 1:  # round and back to its own node
            b = a
        else:
            return
        pts = np.array([g.nodes[a]] + [to_world(q) for q in run] + [g.nodes[b]], dtype=float)
        clear = np.array([g.clear[a]] + [float(d[q]) for q in run] + [g.clear[b]], dtype=float)
        g.edges.append(Edge(a, b, pts, clear, run))

    for q0, a in list(node_of.items()):
        for q in _nbrs(sk, *q0):
            if q not in node_of and q not in seen:
                run_from(a, q)
    for r, c in np.argwhere(sk):  # closed loops with no node: a node made on them
        q = (int(r), int(c))
        if q in node_of or q in seen:
            continue
        g.nodes.append(to_world(q))
        g.kinds.append("loop")
        g.clear.append(float(d[q]))
        g.cells.append([q])
        a = len(g.nodes) - 1
        node_of[q] = a
        rest = [x for x in _nbrs(sk, *q) if x not in node_of and x not in seen]
        if rest:
            run_from(a, rest[0])
    return g


def prune_spurs(sk: np.ndarray, d: np.ndarray, to_world) -> np.ndarray:
    """Branches that only run into a corner taken out: an end whose run to a junction is shorter than SPUR_K times
    the junction's clearance (plus SPUR_MIN_M), again until none is left."""
    sk = sk.copy()
    while True:
        g = graph(sk, d, to_world)
        deg = [g.degree(i) for i in range(len(g.nodes))]
        removed = False
        for e in g.edges:
            for leaf, junction in ((e.a, e.b), (e.b, e.a)):
                if g.kinds[leaf] == "end" and deg[leaf] == 1 and deg[junction] >= 3 \
                        and e.length < SPUR_K * g.clear[junction] + SPUR_MIN_M:
                    for q in e.cells + g.cells[leaf]:
                        sk[q] = False
                    removed = True
                    break
        if not removed:
            return minimal(sk)


def _two_lane(clear: np.ndarray, inflate: float, two_lane_m: float) -> np.ndarray:
    """Per point: wide enough for two lanes LANE_GAP_M apart."""
    width = 2 * (clear + inflate)
    off = np.minimum(width / 4, np.maximum(clear - LANE_WALL_M, 0.0))
    return (width >= two_lane_m) & (2 * off >= LANE_GAP_M)


def split_by_width(g: Graph, inflate: float, two_lane_m: float) -> Graph:
    """Edges cut where they change between two lanes and one (a corridor narrowing into an aisle), at a "joint"
    node, so each piece is one or the other. Stretches shorter than SPLIT_MIN_M go with the stretch before."""
    out = Graph(list(g.nodes), list(g.kinds), list(g.clear), list(g.cells))
    for e in g.edges:
        wide = _two_lane(e.clear, inflate, two_lane_m)
        s = arc(e.pts)
        runs: list[list] = []  # [first, last, wide], short ones joined to the one before
        for k in range(len(wide)):
            if runs and (wide[k] == runs[-1][2] or s[k] - s[runs[-1][0]] < SPLIT_MIN_M):
                runs[-1][1] = k
            else:
                runs.append([k, k, bool(wide[k])])
        if len(runs) > 1 and s[runs[-1][1]] - s[runs[-1][0]] < SPLIT_MIN_M:  # a short last one: with the one before
            last = runs.pop()
            runs[-1][1] = last[1]
        cuts = [r[0] for r in runs[1:]]
        if not cuts or e.a == e.b:
            out.edges.append(e)
            continue
        a = e.a
        bounds = [0, *cuts, len(e.pts) - 1]
        for i in range(len(bounds) - 1):
            lo, hi = bounds[i], bounds[i + 1]
            if i < len(bounds) - 2:
                out.nodes.append((float(e.pts[hi][0]), float(e.pts[hi][1])))
                out.kinds.append("joint")
                out.clear.append(float(e.clear[hi]))
                out.cells.append([e.cells[hi - 1]] if 0 < hi <= len(e.cells) else [])
                b = len(out.nodes) - 1
            else:
                b = e.b
            out.edges.append(Edge(a, b, e.pts[lo:hi + 1], e.clear[lo:hi + 1], e.cells[max(lo - 1, 0):max(hi - 1, 0)]))
            a = b
    return out


def drop_dead_ends(g: Graph, wide) -> tuple[Graph, list[Edge]]:
    """Narrow branches that end nowhere, left out: an edge from an end (not a cut) to the rest of the lines that is
    not `wide`, again while new ones appear. Returns the graph without them and what was left out."""
    left: list[Edge] = []
    edges = list(g.edges)
    while True:
        deg: dict[int, int] = {}
        for e in edges:
            deg[e.a] = deg.get(e.a, 0) + 1
            deg[e.b] = deg.get(e.b, 0) + 1
        drop = next((e for e in edges for leaf, other in ((e.a, e.b), (e.b, e.a))
                     if e.a != e.b and deg[leaf] == 1 and g.kinds[leaf] in ("end", "joint")
                     and deg.get(other, 0) >= 2 and not wide(e)), None)
        if drop is None:
            kinds = [("end" if deg.get(i) == 1 and k in ("junction", "joint") else k) for i, k in enumerate(g.kinds)]
            return Graph(g.nodes, kinds, g.clear, g.cells, edges), left
        edges.remove(drop)
        left.append(drop)


# ---------- lanes ----------
def _smooth(pts: np.ndarray, k: int = SMOOTH) -> np.ndarray:
    if len(pts) < 3:
        return pts.copy()
    pad = np.concatenate([np.repeat(pts[:1], k, axis=0), pts, np.repeat(pts[-1:], k, axis=0)])
    kern = np.ones(2 * k + 1) / (2 * k + 1)
    out = np.stack([np.convolve(pad[:, i], kern, mode="valid") for i in range(pts.shape[1])], axis=1)
    out[0], out[-1] = pts[0], pts[-1]
    return out


def unloop(pts: np.ndarray) -> np.ndarray:
    """A polyline without the loops it makes where it crosses itself (a lane on the inside of a bend sharper than
    its distance from the middle line folds back over itself): cut from the first crossing to where it comes back."""
    out = [pts[0]]
    i = 0
    while i < len(pts) - 1:
        p, r = pts[i], pts[i + 1] - pts[i]
        q, s = pts[i + 2:-1], pts[i + 3:] - pts[i + 2:-1]  # later segments, not the next (they share a point)
        cross = r[0] * s[:, 1] - r[1] * s[:, 0]
        ok = np.abs(cross) > 1e-12
        safe = np.where(ok, cross, 1.0)
        u = ((q[:, 0] - p[0]) * s[:, 1] - (q[:, 1] - p[1]) * s[:, 0]) / safe
        v = ((q[:, 0] - p[0]) * r[1] - (q[:, 1] - p[1]) * r[0]) / safe
        hit = np.flatnonzero(ok & (u >= 0) & (u <= 1) & (v >= 0) & (v <= 1))
        if len(hit):
            j = int(hit[-1]) + i + 2  # the last crossing: the whole loop goes
            out.append(p + r * u[hit[-1]])
            i = j
            out.append(pts[i + 1])
            i += 1
            continue
        out.append(pts[i + 1])
        i += 1
    return np.asarray(out)


def lanes(e: Edge, inflate: float, two_lane_m: float) -> tuple[np.ndarray, np.ndarray] | None:
    """The two lanes of an edge (left and right of it, from a to b), or None for one lane. A lane runs in the middle
    of its half (a quarter of the width from its wall), never closer to the wall than the planner's room."""
    width = 2 * (e.clear + inflate)
    if len(e.pts) < 3 or float(np.median(width)) < two_lane_m:
        return None
    off = np.minimum(width / 4, np.maximum(e.clear - LANE_WALL_M, 0.0))
    if float(np.median(off)) * 2 < LANE_GAP_M:
        return None
    s = _smooth(e.pts)
    t = np.gradient(s, axis=0)
    t /= np.maximum(np.hypot(t[:, 0], t[:, 1]), 1e-9)[:, None]
    left = np.stack([-t[:, 1], t[:, 0]], axis=1)
    off = _smooth(off[:, None])[:, 0]
    return unloop(s + left * off[:, None]), unloop(s - left * off[:, None])


def _trim(pts: np.ndarray, a: Point, b: Point, gap: float) -> np.ndarray:
    """A lane without the bits within `gap` of its line's two ends (lanes cross at junctions)."""
    da = np.hypot(pts[:, 0] - a[0], pts[:, 1] - a[1])
    db = np.hypot(pts[:, 0] - b[0], pts[:, 1] - b[1])
    keep = (da >= gap) & (db >= gap)
    return pts[keep] if keep.sum() >= 2 else pts[[len(pts) // 2]]


def arc(pts: np.ndarray) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))]) if len(pts) > 1 else np.zeros(len(pts))


def at(pts: np.ndarray, s: np.ndarray, where: float) -> tuple[float, float, float]:
    """The point `where` m along a polyline, and its heading."""
    k = int(np.clip(np.searchsorted(s, where), 1, len(pts) - 1))
    seg = s[k] - s[k - 1]
    u = (where - s[k - 1]) / seg if seg > 0 else 0.0
    p = pts[k - 1] + (pts[k] - pts[k - 1]) * u
    return float(p[0]), float(p[1]), math.atan2(*(pts[k] - pts[k - 1])[::-1])


# ---------- the tour ----------
def _heading(e: Edge, fwd: bool, leaving: bool) -> float:
    pts = e.pts if fwd else e.pts[::-1]
    if leaving:
        q = pts[min(len(pts) - 1, 4)]
        return math.atan2(q[1] - pts[0][1], q[0] - pts[0][0])
    q = pts[max(0, len(pts) - 5)]
    return math.atan2(pts[-1][1] - q[1], pts[-1][0] - q[0])


def tarry(g: Graph, start: int) -> list[tuple[int, bool]]:
    """Tarry's walk from `start`: every edge once each way, back at the start. At a node it leaves by the edge it
    first came in by only when nothing else is left, and otherwise keeps right. Steps are (edge, forward)."""
    out: dict[int, list[tuple[int, bool]]] = {}
    for i, e in enumerate(g.edges):
        out.setdefault(e.a, []).append((i, True))
        out.setdefault(e.b, []).append((i, False))
    used: set[tuple[int, bool]] = set()
    first_in: dict[int, tuple[int, bool] | None] = {start: None}
    walk: list[tuple[int, bool]] = []
    u, heading = start, None
    while True:
        back = first_in.get(u)
        back_step = (back[0], not back[1]) if back else None
        cands = [s for s in out.get(u, []) if s not in used and s != back_step]
        if not cands:
            if back_step is None or back_step in used:
                return walk
            cands = [back_step]
        if heading is not None:  # rightmost first: the turn most clockwise from the way it came in
            cands.sort(key=lambda s: math.remainder(_heading(g.edges[s[0]], s[1], True) - heading, math.tau))
        step = cands[0]
        used.add(step)
        walk.append(step)
        e = g.edges[step[0]]
        v = e.b if step[1] else e.a
        if v not in first_in:
            first_in[v] = step
        heading = _heading(e, step[1], False)
        u = v


def simplify(pts: list[Point], tol: float = SIMPLIFY_M) -> list[Point]:
    """Douglas-Peucker, without recursion (a tour has thousands of points)."""
    if len(pts) < 3:
        return [tuple(map(float, p)) for p in pts]
    arr = np.asarray(pts, dtype=float)
    keep = np.zeros(len(arr), dtype=bool)
    keep[[0, -1]] = True
    todo = [(0, len(arr) - 1)]
    while todo:
        i, j = todo.pop()
        if j - i < 2:
            continue
        a, ab = arr[i], arr[j] - arr[i]
        rel = arr[i + 1:j] - a
        n = float(np.hypot(*ab))
        dist = np.abs(ab[0] * rel[:, 1] - ab[1] * rel[:, 0]) / n if n > 1e-9 else np.hypot(rel[:, 0], rel[:, 1])
        k = int(np.argmax(dist))
        if dist[k] > tol:
            keep[i + 1 + k] = True
            todo += [(i, i + 1 + k), (i + 1 + k, j)]
    return [tuple(map(float, p)) for p in arr[keep]]


def _pieces(g: Graph) -> list[set[int]]:
    adj: dict[int, set[int]] = {}
    for e in g.edges:
        adj.setdefault(e.a, set()).add(e.b)
        adj.setdefault(e.b, set()).add(e.a)
    left, out = set(adj), []
    while left:
        n = left.pop()
        piece, todo = {n}, deque([n])
        while todo:
            for v in adj[todo.popleft()]:
                if v not in piece:
                    piece.add(v)
                    left.discard(v)
                    todo.append(v)
        out.append(piece)
    return out


def onto(path: list[Point], x: float, y: float) -> Turn:
    """The point of a polyline nearest (x, y), with the polyline's heading there."""
    pts = np.asarray(path, dtype=float).reshape(-1, 2)
    if len(pts) < 2:
        return Turn(float(pts[0][0]), float(pts[0][1]), 0.0)
    a, ab = pts[:-1], np.diff(pts, axis=0)
    n2 = np.maximum((ab ** 2).sum(axis=1), 1e-12)
    u = np.clip(((x - a[:, 0]) * ab[:, 0] + (y - a[:, 1]) * ab[:, 1]) / n2, 0.0, 1.0)
    near = a + ab * u[:, None]
    k = int(np.argmin(np.hypot(near[:, 0] - x, near[:, 1] - y)))
    return Turn(float(near[k, 0]), float(near[k, 1]), math.atan2(ab[k, 1], ab[k, 0]))


def tour(g: Graph, start: int, inflate: float, two_lane_m: float, lane_every: float, single_every: float
         ) -> tuple[list[Point], list[Turn], float, float]:
    """One piece's tour from `start`: the lanes in Tarry's order, the turns on them, and the metres of two-lane and
    one-lane line. A junction's or an end's turn is where the path passes nearest its middle: where lanes run either
    side of the middle line, the middle is not on the path."""
    path: list[Point] = []
    turns: list[Turn] = []
    at_node: list[int] = []  # turns at a junction or an end, put onto the path once it is known
    toured: set[int] = set()
    reached: set[int] = set()
    two_m = one_m = 0.0
    for ei, fwd in tarry(g, start):
        e = g.edges[ei]
        a, b = (e.a, e.b) if fwd else (e.b, e.a)
        if a not in reached:
            reached.add(a)
            if g.kinds[a] != "loop" and g.degree(a) != 2:
                at_node.append(len(turns))
                turns.append(Turn(*g.nodes[a], _heading(e, fwd, True)))
        pair = lanes(e, inflate, two_lane_m)
        again = ei in toured
        toured.add(ei)
        if pair is not None:
            lane = _trim(pair[1] if fwd else pair[0][::-1], g.nodes[a], g.nodes[b], END_GAP_M)
            two_m += 0.0 if again else e.length
            phase, every_m, take = (lane_every / 2 if again else 0.0), lane_every, True
        else:
            lane = e.pts if fwd else e.pts[::-1]
            one_m += 0.0 if again else e.length
            phase, every_m, take = 0.0, single_every, not again
        path.extend(tuple(map(float, p)) for p in lane)
        if take and len(lane) > 1:  # counted from the edge's own first end, so the lanes interleave either way
            s = arc(lane)
            places = np.arange(END_GAP_M + phase, s[-1] - END_GAP_M + 1e-9, every_m)
            for where in (places if fwd else s[-1] - places[::-1]):  # in the order driven
                turns.append(Turn(*at(lane, s, float(where))))
        if b not in reached and g.kinds[b] in ("end", "cut"):
            reached.add(b)
            at_node.append(len(turns))
            turns.append(Turn(*g.nodes[b], _heading(e, fwd, False)))
    if path:
        for i in at_node:
            turns[i] = onto(path, turns[i].x, turns[i].y)
    return path, turns, two_m, one_m


def _turn_at(pts: list[Point], k: int) -> float:
    """How sharply a polyline turns at its point k (0: straight on, pi: straight back)."""
    (ax, ay), (bx, by), (cx, cy) = pts[k - 1], pts[k], pts[k + 1]
    return abs(math.remainder(math.atan2(cy - by, cx - bx) - math.atan2(by - ay, bx - ax), math.tau))


def tidy(pts: list[Point]) -> list[Point]:
    """A path without the back-and-forth where lanes overshoot each other at a junction: a link shorter than ZIG_M
    with a turn sharper than ZIG_TURN at both its ends becomes its midpoint; a lone point turning back that sharply
    between two links that short goes."""
    out = [tuple(map(float, p)) for p in pts]
    changed = True
    while changed and len(out) > 3:
        changed = False
        for k in range(1, len(out) - 2):
            if (math.dist(out[k], out[k + 1]) < ZIG_M and _turn_at(out, k) > ZIG_TURN
                    and _turn_at(out, k + 1) > ZIG_TURN):
                mid = ((out[k][0] + out[k + 1][0]) / 2, (out[k][1] + out[k + 1][1]) / 2)
                out[k:k + 2] = [mid]
                changed = True
                break
        else:
            for k in range(1, len(out) - 1):
                if (_turn_at(out, k) > ZIG_TURN and math.dist(out[k - 1], out[k]) < ZIG_M
                        and math.dist(out[k], out[k + 1]) < ZIG_M):
                    del out[k]
                    changed = True
                    break
    return out


def zigzag(m: MapData, zones: list[Zone], rect: tuple[float, float, float, float], half_width: float,
           spacing: float, start: Point, route: Callable[[Point, Point], list[Point] | None] | None = None,
           reach: Callable[[Point], bool] | None = None) -> list[Point]:
    """A rectangle swept back and forth: lines `spacing` apart along its longer side, each its longest stretch where
    the robot fits (the planner's grid) and, with `reach`, can get to from the dock, joined end to end, from the
    corner nearest `start`. Where the straight way from one line to the next is blocked (a zone cut a line short),
    `route(a, b)` gives the way round."""
    x1, x2 = sorted((rect[0], rect[2]))
    y1, y2 = sorted((rect[1], rect[3]))
    grid = pl.Grid(m, zones, half_width + pl.MARGIN, half_width + pl.MARGIN + pl.EXTRA_ROOM)  # zones: as the planner
    along_x = (x2 - x1) >= (y2 - y1)
    lo, hi = (y1, y2) if along_x else (x1, x2)  # the lines are this far apart, across...
    a0, a1 = (x1, x2) if along_x else (y1, y2)  # ...and run this way
    n = max(1, int((hi - lo) / spacing + 1e-9))  # each line in the middle of its band: none on the edges
    first = lo + ((hi - lo) - (n - 1) * spacing) / 2
    step = grid.cell / 2

    def free(a: float, c: float) -> bool:
        x, y = (a, c) if along_x else (c, a)
        r, col = grid.to_cell((x, y))
        return 0 <= r < grid.h and 0 <= col < grid.w and not grid.blocked[r * grid.w + col]

    def open_(a: float, c: float) -> bool:
        return free(a, c) and (reach is None or reach((a, c) if along_x else (c, a)))

    lines = []
    for i in range(n):
        c = first + i * spacing
        best, run = None, None
        for a in np.arange(a0, a1 + 1e-9, step):
            if open_(float(a), c):
                run = (run[0], float(a)) if run else (float(a), float(a))
                if best is None or run[1] - run[0] > best[1] - best[0]:
                    best = run
            else:
                run = None
        if best is not None and best[1] - best[0] >= ZIGZAG_MIN_M:
            lines.append((c, best))
    if not lines:
        return []

    def point(a: float, c: float) -> Point:
        return (a, c) if along_x else (c, a)

    ends = [point(lines[0][1][0], lines[0][0]), point(lines[0][1][1], lines[0][0]),
            point(lines[-1][1][0], lines[-1][0]), point(lines[-1][1][1], lines[-1][0])]
    nearest = min(range(4), key=lambda k: math.dist(ends[k], start))
    if nearest >= 2:
        lines.reverse()
    forward = nearest % 2 == 0

    def clear(p: Point, q: Point) -> bool:
        n = max(2, int(math.dist(p, q) / step) + 1)
        return all(free(*((p[0] + (q[0] - p[0]) * k / (n - 1), p[1] + (q[1] - p[1]) * k / (n - 1)) if along_x else
                          (p[1] + (q[1] - p[1]) * k / (n - 1), p[0] + (q[0] - p[0]) * k / (n - 1))))
                   for k in range(n))

    out: list[Point] = []
    for c, (a, b) in lines:
        here, there = (point(a, c), point(b, c)) if forward else (point(b, c), point(a, c))
        if out and not clear(out[-1], here) and route is not None:
            way = route(out[-1], here)
            out += [tuple(map(float, p)) for p in (way or [])[1:-1]]
        out += [here, there]
        forward = not forward
    return [(round(x, 3), round(y, 3)) for x, y in out]


def layout(m: MapData, zones: list[Zone], rect: tuple[float, float, float, float], half_width: float,
           start: Point, two_lane_m: float = 1.0, dead_ends: bool = False, lane_every: float = 1.0,
           single_every: float = 0.5, reach: Callable[[Point], bool] | None = None) -> AreaLayout:
    """The default tour of the rectangle (x1, y1, x2, y2), from the piece nearest `start` (the dock). With
    `reach` (planner.Planner.reachable), what the robot cannot get to from the dock is left out altogether: a piece
    cut off by keep-out zones or walls gets no path, no turns and no dead ends."""
    x1, x2 = sorted((rect[0], rect[2]))
    y1, y2 = sorted((rect[1], rect[3]))
    inflate = half_width + pl.MARGIN
    grid = pl.Grid(m, zones, inflate, half_width + pl.MARGIN + pl.EXTRA_ROOM)
    cell = grid.cell
    r0, c0 = grid.to_cell((x1 - PAD_M, y2 + PAD_M))
    r1, c1 = grid.to_cell((x2 + PAD_M, y1 - PAD_M))
    r0, c0, r1, c1 = max(r0, 0), max(c0, 0), min(r1, grid.h - 1), min(c1, grid.w - 1)
    if r1 <= r0 or c1 <= c0:
        return AreaLayout([], [], [], 0.0, 0.0)
    blocked = np.array(grid.blocked, dtype=bool).reshape(grid.h, grid.w)[r0:r1 + 1, c0:c1 + 1]
    free = ~fill_small(blocked, int(HOLE_M2 / (cell * cell)))
    d = clearance(free) * cell

    def to_world(rc) -> Point:
        return grid.to_world((rc[0] + r0, rc[1] + c0))

    sk = prune_spurs(thin(free), d, to_world)
    xs = grid.origin_x + (np.arange(c0, c1 + 1) + 0.5) * cell
    ys = grid.origin_y + grid.top - (np.arange(r0, r1 + 1) + 0.5) * cell
    inside = (xs[None, :] >= x1) & (xs[None, :] <= x2) & (ys[:, None] >= y1) & (ys[:, None] <= y2)
    cut_at = sk & inside & dilate(sk & ~inside)
    g = graph(sk & inside, d, to_world, cut_at)

    def wide(e: Edge) -> bool:
        return lanes(e, inflate, two_lane_m) is not None

    g = split_by_width(g, inflate, two_lane_m)
    g, left = (g, []) if dead_ends else drop_dead_ends(g, wide)
    pieces = _pieces(g)
    if reach is not None:
        def reached(pts) -> bool:
            return any(reach((float(x), float(y))) for x, y in pts)
        pieces = [p for p in pieces if reached(g.nodes[n] for n in p)]
        left = [e for e in left if reached(e.pts[::max(1, len(e.pts) // 4)])]
    out_pieces: list[list[Point]] = []
    turns: list[Turn] = []
    two_m = one_m = 0.0
    here = start
    while pieces:
        def dist(n):
            return math.hypot(g.nodes[n][0] - here[0], g.nodes[n][1] - here[1])
        piece = min(pieces, key=lambda p: min(map(dist, p)))
        pieces.remove(piece)
        path, ts, a, b = tour(g, min(piece, key=dist), inflate, two_lane_m, lane_every, single_every)
        if path:
            out_pieces.append(tidy(simplify(path)))
            here = path[-1]
        turns += ts
        two_m, one_m = two_m + a, one_m + b
    if out_pieces:  # tidy moved the path a little where lanes meet: every turn back onto it
        def back_on(t: Turn) -> Turn:
            return min((onto(p, t.x, t.y) for p in out_pieces), key=lambda o: math.hypot(o.x - t.x, o.y - t.y))
        turns = [back_on(t) for t in turns]
    kept: list[Turn] = []
    for t in turns:
        if all(math.hypot(t.x - k.x, t.y - k.y) >= MERGE_M for k in kept):
            kept.append(t)
    return AreaLayout(out_pieces, kept, [[tuple(map(float, p)) for p in e.pts] for e in left],
                      round(two_m, 1), round(one_m, 1))
