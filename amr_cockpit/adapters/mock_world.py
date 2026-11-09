"""A small simulated office for the mock adapter: occupancy grid, lidar, first-person camera, path planner."""
from __future__ import annotations

import heapq
import io
import math

import numpy as np
from PIL import Image

RES = 0.05  # m per cell
WIDTH_M, HEIGHT_M = 16.0, 11.0
ORIGIN = (-0.5, -0.5)  # map coordinates of the bottom-left corner
WALL_H = 1.0

FREE, OCCUPIED, UNKNOWN = 0, 1, 2
COLORS = np.array([[253, 253, 253], [191, 170, 155], [244, 232, 219]], dtype=np.uint8)


def build_office() -> np.ndarray:
    """Occupancy grid, row 0 = top (largest y)."""
    cols, rows = int(round((WIDTH_M + 1) / RES)), int(round((HEIGHT_M + 1) / RES))
    grid = np.full((rows, cols), UNKNOWN, dtype=np.uint8)

    def box(x0, y0, x1, y1, value):
        c0, c1 = int(round((x0 - ORIGIN[0]) / RES)), int(round((x1 - ORIGIN[0]) / RES))
        r1, r0 = rows - int(round((y0 - ORIGIN[1]) / RES)), rows - int(round((y1 - ORIGIN[1]) / RES))
        grid[max(r0, 0):max(r1, 0), max(c0, 0):max(c1, 0)] = value

    box(0, 0, WIDTH_M, HEIGHT_M, FREE)
    for x0, y0, x1, y1 in [
        (-0.1, -0.1, WIDTH_M + 0.1, 0.0), (-0.1, HEIGHT_M, WIDTH_M + 0.1, HEIGHT_M + 0.1),  # outer walls
        (-0.1, -0.1, 0.0, HEIGHT_M + 0.1), (WIDTH_M, -0.1, WIDTH_M + 0.1, HEIGHT_M + 0.1),
        (8.0, 0.0, 8.1, 3.0), (8.0, 4.2, 8.1, 7.0),  # wall with a door between the two halves
        (8.0, 7.0, 11.0, 7.1), (12.2, 7.0, 16.0, 7.1),  # meeting room wall with a door
        (1.5, 6.5, 2.9, 7.2), (3.6, 6.5, 5.0, 7.2), (1.5, 8.6, 2.9, 9.3), (3.6, 8.6, 5.0, 9.3),  # desks
        (5.0, 2.8, 5.4, 3.2), (11.8, 3.6, 12.2, 4.0),  # pillars
        (13.0, 8.5, 15.0, 9.5),  # meeting table
    ]:
        box(x0, y0, x1, y1, OCCUPIED)
    return grid


def map_png(grid: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(COLORS[grid]).save(buf, format="PNG", optimize=True)
    return buf.getvalue()


class World:
    def __init__(self) -> None:
        self.grid = build_office()
        self.rows, self.cols = self.grid.shape
        self.solid = self.grid != FREE  # unknown counts as solid for the simulation

    def cell(self, x, y):
        c = np.floor((np.asarray(x) - ORIGIN[0]) / RES).astype(int)
        r = self.rows - 1 - np.floor((np.asarray(y) - ORIGIN[1]) / RES).astype(int)
        return r, c

    def blocked(self, x, y) -> np.ndarray:
        r, c = self.cell(x, y)
        inside = (r >= 0) & (r < self.rows) & (c >= 0) & (c < self.cols)
        out = np.ones(np.shape(r), dtype=bool)
        out[inside] = self.solid[r[inside], c[inside]]
        return out

    def raycast(self, x: float, y: float, angles: np.ndarray, max_range: float = 8.0, step: float = 0.02) -> np.ndarray:
        steps = np.arange(step, max_range, step)
        xs = x + np.cos(angles)[None, :] * steps[:, None]
        ys = y + np.sin(angles)[None, :] * steps[:, None]
        hit = self.blocked(xs, ys)
        first = np.argmax(hit, axis=0)
        d = steps[first]
        d[~hit.any(axis=0)] = np.inf
        return d

    # ---------- camera ----------
    @staticmethod
    def intrinsics(width: int, height: int, hfov_deg: float) -> tuple[float, float, float]:
        fx = (width / 2) / math.tan(math.radians(hfov_deg) / 2)
        return fx, width / 2, height / 2

    def render(self, x: float, y: float, yaw: float, cam_h: float, light: int,
               width: int = 480, height: int = 270, hfov_deg: float = 100.0) -> bytes:
        """First-person JPEG from a camera at (x, y) looking along yaw, cam_h above the floor."""
        f, cx, cy = self.intrinsics(width, height, hfov_deg)
        u = np.arange(width) + 0.5
        ang = np.arctan((cx - u) / f)  # left positive
        dirs = yaw + ang
        z_wall = self.raycast(x, y, dirs, max_range=12.0) * np.cos(ang)
        v = np.arange(height)[:, None] + 0.5
        img = np.empty((height, width, 3), dtype=np.float32)

        # ceiling and floor
        img[:] = np.array([0.80, 0.82, 0.86])
        below = v[:, 0] > cy
        zf = f * cam_h / (v[below] - cy)  # distance along the optical axis to the floor
        dist = zf / np.cos(ang)[None, :]
        fx_, fy_ = x + dist * np.cos(dirs)[None, :], y + dist * np.sin(dirs)[None, :]
        tile = (np.floor(fx_ / 0.6) + np.floor(fy_ / 0.6)) % 2
        floor = np.where(tile[..., None] > 0, np.array([0.62, 0.50, 0.38]), np.array([0.70, 0.57, 0.44]))
        img[below] = floor * np.exp(-dist / 18)[..., None]

        # walls
        top = cy - f * (WALL_H - cam_h) / z_wall
        bottom = cy + f * cam_h / z_wall
        wall = (v >= top[None, :]) & (v <= bottom[None, :])
        shade = np.clip(1.15 - z_wall / 9, 0.35, 1.0)
        img[wall] = (np.array([0.88, 0.89, 0.92])[None, :] * shade[None, :, None].repeat(height, 0)[wall])

        # lights: brighten what is close
        depth = np.where(wall, z_wall[None, :], np.inf)
        depth[below] = np.minimum(depth[below], zf)
        boost = 1.0 + (light / 255) * 0.9 * np.exp(-np.nan_to_num(depth, posinf=99) / 1.5)
        img = np.clip(img * (0.78 * boost)[..., None], 0, 1)
        buf = io.BytesIO()
        Image.fromarray((img * 255).astype(np.uint8)).save(buf, format="JPEG", quality=75)
        return buf.getvalue()

    # ---------- planning (for the simulated navigation) ----------
    def plan(self, start, goal, clearance: float = 0.18) -> list[tuple[float, float]] | None:
        """Shortest path on a 0.1 m grid that keeps `clearance` from walls."""
        k = 2  # 0.1 m cells
        solid = self.solid
        r = int(math.ceil(clearance / RES))
        grown = solid.copy()
        for dr in range(-r, r + 1):
            for dc in range(-r, r + 1):
                if dr * dr + dc * dc <= r * r:
                    grown |= np.roll(np.roll(solid, dr, 0), dc, 1)
        h, w = grown.shape[0] // k, grown.shape[1] // k
        coarse = grown[:h * k, :w * k].reshape(h, k, w, k).any(axis=(1, 3))

        def to_cell(p):
            rr, cc = self.cell(p[0], p[1])
            return int(rr) // k, int(cc) // k

        def to_xy(rc):
            rr, cc = rc
            return (ORIGIN[0] + (cc + 0.5) * k * RES, ORIGIN[1] + (self.rows - (rr + 0.5) * k) * RES)

        s, g = to_cell(start), to_cell(goal)
        if not (0 <= g[0] < h and 0 <= g[1] < w) or coarse[g]:
            return None
        coarse[s] = False  # the robot may start next to a wall (the dock)
        dist = {s: 0.0}
        prev = {}
        heap = [(0.0, s)]
        moves = [(-1, 0, 1), (1, 0, 1), (0, -1, 1), (0, 1, 1), (-1, -1, 1.414), (-1, 1, 1.414), (1, -1, 1.414), (1, 1, 1.414)]
        while heap:
            _, cur = heapq.heappop(heap)
            if cur == g:
                break
            for dr, dc, cost in moves:
                n = (cur[0] + dr, cur[1] + dc)
                if not (0 <= n[0] < h and 0 <= n[1] < w) or coarse[n]:
                    continue
                nd = dist[cur] + cost
                if nd < dist.get(n, math.inf):
                    dist[n], prev[n] = nd, cur
                    heapq.heappush(heap, (nd + math.hypot(n[0] - g[0], n[1] - g[1]), n))
        if g not in dist:
            return None
        cells = [g]
        while cells[-1] != s:
            cells.append(prev[cells[-1]])
        cells.reverse()

        def clear(a, b):  # no grown cell on the straight line between two cells (the start may sit in one)
            n = max(abs(b[0] - a[0]), abs(b[1] - a[1])) * 2
            for i in range(1, n):
                rc = (round(a[0] + (b[0] - a[0]) * i / n), round(a[1] + (b[1] - a[1]) * i / n))
                if coarse[rc] and rc != s:
                    return False
            return True

        # Straight lines between corners, as a real robot's planner drives: following the grid's staircase made the
        # simulated robot weave, and a weaving robot keeps turning toward whatever is beside its way.
        corners, anchor = [cells[0]], 0
        for i in range(2, len(cells)):
            if not clear(cells[anchor], cells[i]):
                corners.append(cells[i - 1])
                anchor = i - 1
        corners.append(cells[-1])
        path = [to_xy(c) for c in corners[1:]] or [to_xy(cells[-1])]
        path[-1] = (goal[0], goal[1])
        return path
