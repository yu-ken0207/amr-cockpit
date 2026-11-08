"""Sensor mounting from a static transform tree, the way robots publish it for ROS (tf_static)."""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from .base import Camera

# child frame -> (parent frame, translation x y z, rotation quaternion x y z w)
Tree = dict[str, tuple[str, tuple[float, float, float], tuple[float, float, float, float]]]

# Camera axes (forward, left, up) expressed in its optical frame (x right, y down, z forward).
BODY_TO_OPTICAL = np.array([[0.0, -1.0, 0.0], [0.0, 0.0, -1.0], [1.0, 0.0, 0.0]])


def rotation(q: tuple[float, float, float, float]) -> np.ndarray:
    x, y, z, w = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def pose_in_base(tree: Tree, frame: str) -> tuple[np.ndarray, np.ndarray]:
    """Rotation and position of `frame` relative to the robot on the floor (base_footprint, else base_link).
    KeyError when the tree does not connect them."""
    root = "base_footprint" if any(parent == "base_footprint" for parent, _, _ in tree.values()) else "base_link"
    R, t = np.eye(3), np.zeros(3)
    for _ in range(len(tree) + 1):
        if frame == root:
            return R, t
        parent, xyz, q = tree[frame]
        Rp = rotation(q)
        R, t = Rp @ R, Rp @ t + np.asarray(xyz, dtype=float)
        frame = parent
    raise KeyError(f"loop in the transform tree at {frame}")


def yaw_pitch_roll(R: np.ndarray) -> tuple[float, float, float]:
    """Angles for R = Rz(yaw) Ry(pitch) Rx(roll), as ROS uses them."""
    return (math.atan2(R[1, 0], R[0, 0]), math.asin(max(-1.0, min(1.0, -R[2, 0]))), math.atan2(R[2, 1], R[2, 2]))


def mount_camera(cam: Camera, tree: Tree, optical_frame: str) -> Camera:
    """The camera with its mounting taken from its optical frame (z forward, x right, y down)."""
    R, t = pose_in_base(tree, optical_frame)
    yaw, pitch, roll = yaw_pitch_roll(R @ BODY_TO_OPTICAL)
    return replace(cam, x=float(t[0]), y=float(t[1]), z=float(t[2]), yaw=yaw, pitch=pitch, roll=roll)
