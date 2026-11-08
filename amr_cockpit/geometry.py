"""2D frame helpers. base_link: x forward, y left, meters."""
import math

import numpy as np


def to_world(pts: np.ndarray, x: float, y: float, yaw: float) -> np.ndarray:
    """Points in the robot frame to the frame the pose (x, y, yaw) is expressed in."""
    c, s = math.cos(yaw), math.sin(yaw)
    return np.column_stack((x + c * pts[:, 0] - s * pts[:, 1], y + s * pts[:, 0] + c * pts[:, 1]))


def to_robot(pts: np.ndarray, x: float, y: float, yaw: float) -> np.ndarray:
    """Inverse of to_world."""
    c, s = math.cos(yaw), math.sin(yaw)
    dx, dy = pts[:, 0] - x, pts[:, 1] - y
    return np.column_stack((c * dx + s * dy, -s * dx + c * dy))


def wrap(angle: float) -> float:
    return math.remainder(angle, math.tau)


def rect_perimeter(x0: float, x1: float, y0: float, y1: float, step: float) -> np.ndarray:
    """Points along the outline of an axis-aligned rectangle, at most `step` apart."""
    nx = max(2, int(math.ceil((x1 - x0) / step)) + 1)
    ny = max(2, int(math.ceil((y1 - y0) / step)) + 1)
    xs, ys = np.linspace(x0, x1, nx), np.linspace(y0, y1, ny)
    return np.vstack([
        np.column_stack((xs, np.full(nx, y0))), np.column_stack((xs, np.full(nx, y1))),
        np.column_stack((np.full(ny, x0), ys)), np.column_stack((np.full(ny, x1), ys)),
    ])
