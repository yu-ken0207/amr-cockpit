"""Retrace to dock: when it is allowed and what it sends."""
import math

import numpy as np

from amr_cockpit import retrace, safety
from amr_cockpit.adapters.kachaka import KachakaAdapter
from amr_cockpit.geometry import to_robot, to_world

DOCK = (0.4, 1.2, math.radians(30))
BODY, DOCK_SPEC = KachakaAdapter.body, KachakaAdapter.dock


def ahead(dist, lateral=0.0, dyaw=0.0):
    x, y, yaw = DOCK
    c, s = math.cos(yaw), math.sin(yaw)
    return (x + c * dist - s * lateral, y + s * dist + c * lateral, yaw + dyaw)


def test_offset_roundtrip():
    dx, dy, dyaw = retrace.offset(DOCK, ahead(0.12, 0.01, math.radians(2)))
    assert math.isclose(dx, 0.12, abs_tol=1e-9) and math.isclose(dy, 0.01, abs_tol=1e-9)
    assert math.isclose(dyaw, math.radians(2), abs_tol=1e-9)


def test_ready_when_straight_out():
    assert retrace.ready(DOCK, ahead(0.10)) == (True, None)


def test_not_ready_cases():
    assert retrace.ready(None, ahead(0.1))[1].code == "retrace_not_departed"
    assert retrace.ready(DOCK, ahead(0.1, dyaw=math.radians(10)))[1].code == "retrace_turned"
    assert retrace.ready(DOCK, ahead(0.1, lateral=0.05))[1].code == "retrace_drifted"
    assert retrace.ready(DOCK, ahead(0.8))[1].code == "retrace_too_far"
    assert retrace.ready(DOCK, ahead(0.0))[1].code == "retrace_at_dock"


def test_command_reverses_and_slows_near_dock():
    v, w, st = retrace.command(DOCK, ahead(0.10))
    assert st == "driving" and v == -retrace.SPEED and w == 0
    assert retrace.command(DOCK, ahead(0.02))[0] == -retrace.SLOW_SPEED
    assert retrace.command(DOCK, ahead(-0.001))[2] == "arrived"


def test_command_corrects_heading_and_aborts_when_off():
    assert retrace.command(DOCK, ahead(0.1, dyaw=math.radians(2)))[1] < 0
    assert retrace.command(DOCK, ahead(0.1, lateral=0.05))[2].code == "retrace_off_path"


def test_without_dock_keeps_other_points():
    pose = ahead(0.10)
    dock_pts = to_robot(to_world(safety.dock_outline(BODY, DOCK_SPEC), *DOCK), *pose)
    other = np.array([[0.5, 0.0], [0.0, -0.25]])
    kept = retrace.without_dock(np.vstack([dock_pts, other]), DOCK, pose, BODY, DOCK_SPEC)
    np.testing.assert_allclose(kept, other)
