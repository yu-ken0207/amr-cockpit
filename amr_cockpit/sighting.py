"""Where something seen in a camera's picture stands on the map (looking for something, finder.py; the sentry,
sentry.py): its bearing from where it is in the picture, and the lidar's nearest return along it."""
from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image

from .adapters.base import RobotAdapter

AHEAD_DEG = 6.0  # the lidar's nearest return within this of the bearing it is seen at
FOV_DEFAULT = math.radians(100)  # a camera's field of view without intrinsics


def _info(robot: RobotAdapter, camera: str):
    try:
        return robot.camera_info(camera)
    except Exception:  # noqa: BLE001
        return None


def fov(robot: RobotAdapter, camera: str = "front") -> float:
    """The camera's horizontal field of view (rad), from its intrinsics; FOV_DEFAULT without them."""
    info = _info(robot, camera)
    if info and info.width and info.K and info.K[0] > 0:
        return 2 * math.atan(info.width / (2 * info.K[0]))
    return FOV_DEFAULT


def bearing(robot: RobotAdapter, jpg: bytes, box, camera: str = "front") -> float:
    """Where in `camera`'s picture `box` (x, y, w, h) is, as a bearing from the robot's heading (left positive);
    straight ahead of the camera without one."""
    yaw = next((c.yaw for c in robot.cameras if c.id == camera), 0.0)
    if not box:
        return yaw
    info = _info(robot, camera)
    width = info.width if info and info.width else Image.open(io.BytesIO(jpg)).width
    u, v = box[0] + box[2] / 2, box[1] + box[3] / 2
    if info and info.K and info.K[0] > 0:
        return yaw - math.atan(_undistorted((u - info.K[2]) / info.K[0], (v - info.K[5]) / info.K[4], info.D)[0])
    return yaw - math.atan((u - width / 2) / (width / (2 * math.tan(FOV_DEFAULT / 2))))


def _undistorted(x: float, y: float, d) -> tuple[float, float]:
    """Image coordinates without the lens's distortion (plumb_bob: k1 k2 p1 p2 k3). A Kachaka's wide lens bends what is at
    the edge of its picture 8 to 10 degrees inwards."""
    if not d or len(d) < 5 or not any(d):
        return x, y
    k1, k2, p1, p2, k3 = (float(k) for k in d[:5])
    xu, yu = x, y
    for _ in range(20):
        r2 = xu * xu + yu * yu
        f = 1 + r2 * (k1 + r2 * (k2 + r2 * k3))
        if f <= 0.2:  # beyond what the model holds for
            break
        xu, yu = ((x - 2 * p1 * xu * yu - p2 * (r2 + 2 * xu * xu)) / f, (y - p1 * (r2 + 2 * yu * yu) - 2 * p2 * xu * yu) / f)
    return xu, yu


def seen_at(robot: RobotAdapter, pose, jpg: bytes, box, camera: str = "front") -> tuple[float, float] | None:
    """About where what `camera` saw stands: the lidar's nearest return within AHEAD_DEG of its bearing; None when
    the lidar has nothing there."""
    _, pts = robot.get("scan")
    if pts is None or not len(pts):
        return None
    b = bearing(robot, jpg, box, camera)
    pts = np.asarray(pts, dtype=float)
    off = np.degrees(np.angle(np.exp(1j * (np.arctan2(pts[:, 1], pts[:, 0]) - b))))
    near = pts[(np.abs(off) <= AHEAD_DEG) & (np.hypot(pts[:, 0], pts[:, 1]) > 0.2)]
    if not len(near):
        return None
    d = float(np.min(np.hypot(near[:, 0], near[:, 1])))
    x, y, yaw = pose
    return round(x + d * math.cos(yaw + b), 2), round(y + d * math.sin(yaw + b), 2)
