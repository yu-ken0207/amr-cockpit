"""A small simulated office for the mock adapter: occupancy grid, lidar, first-person camera, path planner."""
from __future__ import annotations

import heapq
import io
import math
import time
from dataclasses import dataclass

import numpy as np
from PIL import Image

from . import office_layout

RES = 0.05  # m per cell
WIDTH_M, HEIGHT_M = office_layout.WIDTH_M, office_layout.HEIGHT_M
ORIGIN = (-0.5, -0.5)  # map coordinates of the bottom-left corner
WALL_H = 1.0

FREE, OCCUPIED, UNKNOWN = 0, 1, 2
COLORS = np.array([[253, 253, 253], [191, 170, 155], [244, 232, 219]], dtype=np.uint8)
PERSON_R, PERSON_H = 0.18, 1.7  # a simulated person: a column this wide (radius) and tall, seen by lidar and cameras
LEGS_H, HEAD_H = 0.85, 1.5  # trousers up to here, the shirt up to the head
TROUSERS, SKIN = np.array([0.18, 0.22, 0.40]), np.array([0.85, 0.66, 0.55])


@dataclass
class Person:
    x: float
    y: float
    shirt: tuple[float, float, float] = (0.80, 0.22, 0.20)
    height: float = PERSON_H  # crouching: about 1 m
    clap_hz: float = 0.0  # claps a second, hands in front of them at mid height (cute.py)
    lies: float | None = None  # lying on the floor, their feet that way (map angle); drawn in the 3D office only


HAND_M = 0.07  # half a hand across, as the cameras see it


def hands_together(p: Person, t: float) -> bool:
    return p.clap_hz > 0 and (t * p.clap_hz * 2) % 2 < 1


def clapping_hands(x: float, y: float, people, t: float) -> list[tuple[float, float, float]]:
    """Where the hands of those clapping are, as a camera at (x, y) sees them: in front of them, at mid height,
    apart, then together."""
    out = []
    for q in people:
        if q.clap_hz <= 0:
            continue
        d = math.hypot(x - q.x, y - q.y)
        if d <= PERSON_R + 0.1:
            continue
        ux, uy = (x - q.x) / d, (y - q.y) / d  # toward the camera
        hx, hy = q.x + ux * (PERSON_R + 0.05), q.y + uy * (PERSON_R + 0.05)
        for off in ((0.0,) if hands_together(q, t) else (-0.16, 0.16)):
            out.append((hx - uy * off, hy + ux * off, q.height * 0.55))
    return out


def hit_people(x: float, y: float, angles: np.ndarray, people) -> np.ndarray:
    """How far along each ray from (x, y) it meets a person (inf where it does not)."""
    d = np.full(np.shape(angles), np.inf)
    c, s = np.cos(angles), np.sin(angles)
    for p in people:
        ox, oy = p.x - x, p.y - y
        along = ox * c + oy * s
        off2 = ox * ox + oy * oy - along * along
        inside = (off2 <= PERSON_R ** 2) & (along > 0)
        t = along - np.sqrt(np.maximum(PERSON_R ** 2 - off2, 0.0))
        d = np.where(inside & (t > 0) & (t < d), t, d)
    return d


def build_office() -> np.ndarray:
    """Occupancy grid, row 0 = top (largest y)."""
    cols, rows = int(round((WIDTH_M + 1) / RES)), int(round((HEIGHT_M + 1) / RES))
    grid = np.full((rows, cols), UNKNOWN, dtype=np.uint8)

    def box(x0, y0, x1, y1, value):
        c0, c1 = int(round((x0 - ORIGIN[0]) / RES)), int(round((x1 - ORIGIN[0]) / RES))
        r1, r0 = rows - int(round((y0 - ORIGIN[1]) / RES)), rows - int(round((y1 - ORIGIN[1]) / RES))
        grid[max(r0, 0):max(r1, 0), max(c0, 0):max(c1, 0)] = value

    box(0, 0, WIDTH_M, HEIGHT_M, FREE)
    for x0, y0, x1, y1 in office_layout.SOLID:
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
        self._said_3d = False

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

    def raycast(self, x: float, y: float, angles: np.ndarray, max_range: float = 8.0, step: float = 0.02,
                people=()) -> np.ndarray:
        steps = np.arange(step, max_range, step)
        xs = x + np.cos(angles)[None, :] * steps[:, None]
        ys = y + np.sin(angles)[None, :] * steps[:, None]
        hit = self.blocked(xs, ys)
        first = np.argmax(hit, axis=0)
        d = steps[first]
        d[~hit.any(axis=0)] = np.inf
        if people:
            p = hit_people(x, y, angles, people)
            d = np.where(p < np.minimum(d, max_range), p, d)
        return d

    # ---------- camera ----------
    @staticmethod
    def intrinsics(width: int, height: int, hfov_deg: float) -> tuple[float, float, float]:
        fx = (width / 2) / math.tan(math.radians(hfov_deg) / 2)
        return fx, width / 2, height / 2

    def render(self, x: float, y: float, yaw: float, cam_h: float, light: int,
               width: int = 480, height: int = 270, hfov_deg: float = 100.0, people=()) -> bytes:
        """First-person JPEG from a camera at (x, y) looking along yaw, cam_h above the floor, with `people`: the
        office in 3D (office3d.py) when it can be drawn here, else the flat office."""
        from . import office3d
        r = office3d.renderer()
        if r is not None:
            try:
                return r.render(x, y, yaw, cam_h, light, width, height, hfov_deg, people,
                                clapping_hands(x, y, people, time.time()))
            except Exception as e:  # noqa: BLE001  the flat office keeps the cameras going
                if not self._said_3d:
                    self._said_3d = True
                    print(f"{time.strftime('%H:%M:%S')} simulated cameras: a 3D frame failed ({e}); "
                          "drawing the flat office for it", flush=True)
        return self.render_flat(x, y, yaw, cam_h, light, width, height, hfov_deg, people)

    def render_flat(self, x: float, y: float, yaw: float, cam_h: float, light: int,
                    width: int = 480, height: int = 270, hfov_deg: float = 100.0, people=()) -> bytes:
        """The office as walls of one height and a tiled floor, people as columns: drawn with numpy alone."""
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
        depth = np.where(wall, z_wall[None, :], np.inf)

        # people, in front of the walls they stand before
        if people:
            zp = hit_people(x, y, dirs, people) * np.cos(ang)
            zp = np.where(zp < z_wall, zp, np.inf)
            here = np.isfinite(zp)
            if here.any():
                zc = np.where(here, zp, 1.0)
                up = cam_h + (cy - v) * zc[None, :] / f  # how high each pixel's ray meets them
                tops = np.array([q.height for q in people], dtype=np.float32)
                who = np.argmin([np.where(here, np.hypot(x + zc / np.cos(ang) * np.cos(dirs) - q.x,
                                                         y + zc / np.cos(ang) * np.sin(dirs) - q.y), np.inf)
                                 for q in people], axis=0)
                top = tops[who][None, :]
                body = here[None, :] & (up >= 0) & (up <= top)
                shirts = np.array([q.shirt for q in people], dtype=np.float32)[who]
                share = up / top  # trousers, shirt and head at the same shares of anyone's height
                colour = np.where((share < LEGS_H / PERSON_H)[..., None], TROUSERS,
                                  np.where((share < HEAD_H / PERSON_H)[..., None], shirts[None, :, :], SKIN))
                shade_p = np.clip(1.15 - zc / 9, 0.35, 1.0)[None, :, None]
                img = np.where(body[..., None], colour * shade_p, img)
                depth = np.where(body, zc[None, :], depth)
            now = time.time()
            for q in people:  # hands clapping in front of them: apart, then together
                if q.clap_hz <= 0:
                    continue
                dx, dy = q.x - x, q.y - y
                fwd = dx * math.cos(yaw) + dy * math.sin(yaw)
                if fwd <= PERSON_R + 0.1:
                    continue
                side = -dx * math.sin(yaw) + dy * math.cos(yaw)
                zh = fwd - PERSON_R - 0.05  # just in front of them
                hy = q.height * 0.55
                for off in ((0.0,) if hands_together(q, now) else (-0.16, 0.16)):
                    uc = cx - f * (side + off) / zh
                    vc = cy - f * (hy - cam_h) / zh
                    r = f * HAND_M / zh
                    u0, u1 = int(max(0, uc - r)), int(min(width, uc + r))
                    v0, v1 = int(max(0, vc - r)), int(min(height, vc + r))
                    if u1 > u0 and v1 > v0:
                        img[v0:v1, u0:u1] = SKIN

        # lights: brighten what is close
        depth[below] = np.minimum(depth[below], zf)
        boost = 1.0 + (light / 255) * 0.9 * np.exp(-np.nan_to_num(depth, posinf=99) / 1.5)
        img = np.clip(img * (0.78 * boost)[..., None], 0, 1)
        buf = io.BytesIO()
        Image.fromarray((img * 255).astype(np.uint8)).save(buf, format="JPEG", quality=75)
        return buf.getvalue()

    # ---------- planning (for the simulated navigation) ----------
    def plan(self, start, goal) -> list[tuple[float, float]] | None:
        """The shortest path with room to turn on the spot everywhere, else the one its body fits through."""
        return self._plan(start, goal, 0.27) or self._plan(start, goal, 0.18)

    def _plan(self, start, goal, clearance: float) -> list[tuple[float, float]] | None:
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
