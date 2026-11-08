"""Retrace to dock: back straight onto the dock along the line the robot just drove out on.

A fallback for robots that cannot return home on their own (for example before a map exists).
Only allowed when the robot left the dock with "depart" and has not turned since.
dock_pose is the odometry pose recorded when "depart" was pressed, i.e. the pose on the dock.
"""
import math

import numpy as np

from .geometry import to_robot, to_world, wrap
from .protocol import Note
from .safety import Body, DockSpec

MAX_DIST = 0.50  # do not retrace from farther than 50 cm
MAX_LATERAL = 0.02  # must be within 2 cm of the line to start
MAX_YAW = math.radians(3)
ABORT_LATERAL = 0.03  # stop if it drifts 3 cm while backing
ABORT_YAW = math.radians(5)
SPEED, SLOW_SPEED, SLOW_ZONE = 0.03, 0.015, 0.03  # slower for the last 3 cm
K_YAW = 1.0
WAIT_CHARGE_SEC = 3.0  # how long to wait on the dock for charging to start


def offset(dock_pose, pose) -> tuple[float, float, float]:
    """Robot relative to the dock pose: (forward, left, heading difference)."""
    dx, dy = to_robot(np.array([pose[:2]]), *dock_pose)[0]
    return float(dx), float(dy), wrap(pose[2] - dock_pose[2])


def ready(dock_pose, pose) -> tuple[bool, Note | None]:
    if dock_pose is None:
        return False, Note(code="retrace_not_departed")
    if pose is None:
        return False, Note(code="retrace_no_odom")
    dx, dy, dyaw = offset(dock_pose, pose)
    if abs(dyaw) > MAX_YAW:
        return False, Note(code="retrace_turned", params={"deg": round(math.degrees(dyaw))})
    if abs(dy) > MAX_LATERAL:
        return False, Note(code="retrace_drifted", params={"cm": round(abs(dy) * 100)})
    if dx > MAX_DIST:
        return False, Note(code="retrace_too_far", params={"cm": round(dx * 100), "max": round(MAX_DIST * 100)})
    if dx < 0.005:
        return False, Note(code="retrace_at_dock")
    return True, None


def command(dock_pose, pose) -> tuple[float, float, str | Note]:
    """Velocity for this tick and a status: "driving", "arrived", or a Note explaining the stop."""
    dx, dy, dyaw = offset(dock_pose, pose)
    if abs(dy) > ABORT_LATERAL or abs(dyaw) > ABORT_YAW:
        return 0.0, 0.0, Note(code="retrace_off_path",
                              params={"cm": round(abs(dy) * 100, 1), "deg": round(math.degrees(dyaw), 1)})
    if dx <= 0.0:
        return 0.0, 0.0, "arrived"
    return -(SLOW_SPEED if dx < SLOW_ZONE else SPEED), -K_YAW * dyaw, "driving"


def without_dock(obstacles: np.ndarray, dock_pose, pose, body: Body, dock: DockSpec) -> np.ndarray:
    """Drop points that belong to the dock (we want to touch it); keep everything else for collision checks."""
    if len(obstacles) == 0:
        return obstacles
    d = to_robot(to_world(obstacles, *pose), *dock_pose)
    pad = 0.03
    in_dock = ((d[:, 0] >= body.x0 - dock.depth - pad) & (d[:, 0] <= body.x0 + pad)
               & (np.abs(d[:, 1]) <= dock.width / 2 + pad))
    return obstacles[~in_dock]
