"""Collision checks against a real Kachaka scan taken on the dock (2026-11-06): a cabinet about 22 cm to
the right of the robot center, partitions and a bin 1.4-1.6 m ahead."""
import json
import pathlib

import numpy as np

from amr_cockpit import safety
from amr_cockpit.adapters.kachaka import KachakaAdapter

FIX = pathlib.Path(__file__).parent / "fixtures" / "kachaka_scan_docked.json"
BODY, LIDAR = KachakaAdapter.body, KachakaAdapter.lidar


def docked_points():
    s = json.loads(FIX.read_text())
    return safety.scan_to_points(s["angle_min"], s["angle_increment"], s["range_min"], s["range_max"], s["ranges"], LIDAR)


def test_scan_sees_cabinet_on_the_right():
    pts = docked_points()
    right = pts[(pts[:, 0] > 0.05) & (pts[:, 0] < 0.35) & (pts[:, 1] < 0)]
    assert len(right) > 5
    assert -0.27 < right[:, 1].max() < -0.20


def test_forward_is_free_when_partition_is_far():
    v, w, s = safety.limit(0.2, 0.0, docked_points(), BODY)
    assert s == 1.0 and v == 0.2


def test_turning_right_into_cabinet_is_blocked():
    assert safety.limit(0.0, -0.6, docked_points(), BODY)[2] < 0.5


def test_turning_left_away_from_cabinet_is_allowed():
    assert safety.limit(0.0, 0.6, docked_points(), BODY)[2] == 1.0


def test_stops_before_wall_ahead():
    wall = np.array([[0.30, y] for y in np.linspace(-0.3, 0.3, 13)])
    assert safety.limit(0.2, 0.0, wall, BODY)[2] == 0.0


def test_can_back_away_from_a_too_close_wall():
    wall = np.array([[0.27, y] for y in np.linspace(-0.3, 0.3, 13)])
    assert safety.limit(0.1, 0.0, wall, BODY)[2] == 0.0
    assert safety.limit(-0.05, 0.0, wall, BODY)[2] == 1.0


def test_turning_with_something_right_beside_is_blocked():
    side = np.array([[x, -0.15] for x in np.linspace(0.0, 0.2, 9)])
    assert safety.limit(0.0, 0.6, side, BODY)[2] < 1.0


def test_blind_spot_memory_blocks_turning_into_unseen_wall():
    behind = np.array([[-0.25, y] for y in np.linspace(-0.2, 0.2, 9)])
    assert safety.is_blind(behind, LIDAR).all()
    assert safety.limit(0.0, 0.6, np.empty((0, 2)), BODY)[2] == 1.0
    mem = safety.PointMemory(LIDAR)
    mem.add(0.0, behind, (0.0, 0.0, 0.0))
    remembered = mem.blind_points((0.0, 0.0, 0.0))
    assert len(remembered) == len(behind)
    assert safety.limit(0.0, 0.6, remembered, BODY)[2] < 1.0


def test_memory_follows_odometry():
    mem = safety.PointMemory(LIDAR)
    mem.add(0.0, np.array([[0.5, 0.3]]), (0.0, 0.0, 0.0))
    pts = mem.blind_points((1.0, 0.0, 0.0))  # drove 1 m forward, the point is now behind
    np.testing.assert_allclose(pts, [[-0.5, 0.3]], atol=1e-9)


def test_full_circle_lidar_has_no_blind_spot():
    lidar = safety.LidarSpec()
    assert not lidar.rear_blind
    mem = safety.PointMemory(lidar)
    mem.add(0.0, np.array([[-0.3, 0.0]]), (0.0, 0.0, 0.0))
    assert len(mem.blind_points((0.0, 0.0, 0.0))) == 0


def test_a_robot_moving_faster_than_asked_slows_down_sooner():
    # Before calibration a Kachaka ran 1.4 times faster than asked; the prediction starts from the actual motion.
    wall = np.array([[BODY.x1 + 0.18, y] for y in np.linspace(-0.3, 0.3, 31)])
    assert safety.limit(0.1, 0.0, wall, BODY)[2] == 1.0
    assert safety.limit(0.1, 0.0, wall, BODY, actual=(0.0, 0.0))[2] == 1.0  # standing still: same as before
    assert safety.limit(0.1, 0.0, wall, BODY, actual=(0.3, 0.0))[2] < 1.0


def test_clearance_to_cabinet_is_about_10cm():
    assert 0.08 < safety.clearance(docked_points(), BODY) < 0.12
