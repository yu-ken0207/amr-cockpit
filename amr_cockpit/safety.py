"""Collision avoidance for manual driving.

Predict where the body will sweep over the next second; if it would get closer than MARGIN to any
obstacle point, scale the speed down, and stop when even the lowest scale collides. Points the lidar
cannot see (behind the robot on some models) are filled in from what it saw a few seconds ago.
"""
import math
import threading
from collections import deque
from dataclasses import dataclass

import numpy as np

from .geometry import rect_perimeter, to_robot, to_world

MARGIN = 0.05  # keep at least 5 cm from obstacles
HORIZON, DT = 1.0, 0.1  # look 1 s ahead in 0.1 s steps
# How long the robot keeps its current motion before a new command takes over. A Kachaka starts moving
# 0.33 s after a command and stops 0.45 s after a zero one (2026-11-08).
LAG = 0.4
SCALES = (1.0, 0.75, 0.5, 0.3, 0.15)
NEAR = 1.5  # only points within 1.5 m matter


@dataclass(frozen=True)
class Body:
    """Rectangular footprint in base_link, meters."""
    x0: float
    x1: float
    y0: float
    y1: float


def carrying(body: Body, width: float, depth: float) -> Body:
    """The footprint with a shelf on board: the shelf (width across the robot, depth along it) sits centred
    over the body, and whichever sticks out further counts."""
    cx = (body.x0 + body.x1) / 2
    return Body(x0=min(body.x0, cx - depth / 2), x1=max(body.x1, cx + depth / 2),
                y0=min(body.y0, -width / 2), y1=max(body.y1, width / 2))


def half_width(body: Body) -> float:
    return max(abs(body.y0), abs(body.y1))


@dataclass(frozen=True)
class LidarSpec:
    x: float = 0.0  # position along base_link x
    yaw: float = 0.0  # mounting yaw
    see_left: float = math.pi  # visible angle to the left of straight ahead, seen from the lidar
    see_right: float = math.pi

    @property
    def rear_blind(self) -> bool:
        return self.see_left + self.see_right < math.tau - 1e-6


@dataclass(frozen=True)
class DockSpec:
    width: float
    depth: float  # the robot backs onto it; it sits right behind the rear edge


def scan_to_points(angle_min, angle_increment, range_min, range_max, ranges, lidar: LidarSpec) -> np.ndarray:
    r = np.asarray(ranges, dtype=float)
    a = angle_min + np.arange(len(r)) * angle_increment + lidar.yaw
    ok = (r > range_min) & (r < range_max)
    return np.column_stack((lidar.x + r[ok] * np.cos(a[ok]), r[ok] * np.sin(a[ok])))


def is_blind(pts: np.ndarray, lidar: LidarSpec) -> np.ndarray:
    a = np.arctan2(pts[:, 1], pts[:, 0] - lidar.x)
    return (a > lidar.see_left) | (a < -lidar.see_right)


def dock_outline(body: Body, dock: DockSpec, step: float = 0.02) -> np.ndarray:
    """Outline of the dock when the robot sits on it (base_link). It may be lower than the lidar."""
    return rect_perimeter(body.x0 - dock.depth, body.x0, -dock.width / 2, dock.width / 2, step)


class PointMemory:
    """Points seen in the last few seconds, kept in the odometry frame, used only for the blind spot."""

    def __init__(self, lidar: LidarSpec, keep_sec: float = 10.0, every_sec: float = 0.2):
        self.lidar, self.keep_sec, self.every_sec = lidar, keep_sec, every_sec
        self.items: deque = deque()
        self.lock = threading.Lock()

    def add(self, t: float, pts_base: np.ndarray, odom_pose) -> None:
        near = pts_base[np.hypot(pts_base[:, 0], pts_base[:, 1]) < NEAR]
        with self.lock:
            if self.items and t - self.items[-1][0] < self.every_sec:
                return
            self.items.append((t, to_world(near, *odom_pose)))
            while self.items and t - self.items[0][0] > self.keep_sec:
                self.items.popleft()

    def blind_points(self, odom_pose) -> np.ndarray:
        if not self.lidar.rear_blind:
            return np.empty((0, 2))
        with self.lock:
            stored = [p for _, p in self.items]
        if not stored:
            return np.empty((0, 2))
        pts = to_robot(np.vstack(stored), *odom_pose)
        return pts[is_blind(pts, self.lidar) & (np.hypot(pts[:, 0], pts[:, 1]) < NEAR)]


def penetration(pts: np.ndarray, body: Body, margin: float = MARGIN) -> np.ndarray:
    """How deep each point is inside the body box grown by `margin`; negative outside."""
    return np.minimum.reduce([
        pts[:, 0] - (body.x0 - margin), (body.x1 + margin) - pts[:, 0],
        pts[:, 1] - (body.y0 - margin), (body.y1 + margin) - pts[:, 1],
    ])


def advance(x: float, y: float, th: float, v: float, w: float, dt: float) -> tuple[float, float, float]:
    """Pose after driving at (v, w) for dt along an exact arc."""
    if abs(w) > 1e-6:
        return x + v / w * (math.sin(th + w * dt) - math.sin(th)), y - v / w * (math.cos(th + w * dt) - math.cos(th)), th + w * dt
    return x + v * dt * math.cos(th), y + v * dt * math.sin(th), th


def _collides(v: float, w: float, pts: np.ndarray, body: Body, start_pen: np.ndarray,
              actual: tuple[float, float] | None) -> bool:
    # Points already too close are fine as long as they do not get deeper, so the robot can back away.
    allowed = np.maximum(start_pen, 0) + 1e-3
    phases = ([(actual, LAG)] if actual else []) + [((v, w), HORIZON)]
    x = y = th = 0.0
    for (pv, pw), duration in phases:
        for _ in range(round(duration / DT)):
            x, y, th = advance(x, y, th, pv, pw, DT)
            if np.any(penetration(to_robot(pts, x, y, th), body) > allowed):
                return True
    return False


def limit(v: float, w: float, pts: np.ndarray, body: Body,
          actual: tuple[float, float] | None = None) -> tuple[float, float, float]:
    """Safe (v, w, scale); scale 0 means stopped. `actual` is how the robot moves right now (odometry): it
    keeps that motion for LAG seconds before (v, w) takes over, which matters when it runs faster than asked."""
    if v == 0 and w == 0:
        return 0.0, 0.0, 1.0
    pts = pts[np.hypot(pts[:, 0], pts[:, 1]) < NEAR]
    if len(pts) == 0:
        return v, w, 1.0
    start_pen = penetration(pts, body)
    for s in SCALES:
        if not _collides(s * v, s * w, pts, body, start_pen, actual):
            return s * v, s * w, s
    return 0.0, 0.0, 0.0


def clearance(pts: np.ndarray, body: Body) -> float | None:
    """Distance from the body outline to the nearest point (m)."""
    if len(pts) == 0:
        return None
    dx = np.maximum.reduce([body.x0 - pts[:, 0], np.zeros(len(pts)), pts[:, 0] - body.x1])
    dy = np.maximum.reduce([body.y0 - pts[:, 1], np.zeros(len(pts)), pts[:, 1] - body.y1])
    return float(np.min(np.hypot(dx, dy)))
