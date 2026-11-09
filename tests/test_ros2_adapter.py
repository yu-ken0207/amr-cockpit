"""The ROS 2 adapter's conversions (the adapter itself needs a ROS 2 install and a running robot or simulator)."""
import io
import math

import numpy as np
from PIL import Image

from amr_cockpit.adapters.base import Intrinsics
from amr_cockpit.adapters.ros2 import (
    Sweep, grid_to_map, image_to_jpeg, mount, resized, rotation, scaled, yaw_of,
)


def quaternion(yaw):
    return 0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2)


def optical(yaw, pitch):
    """An optical frame's axes in base_link for a camera turned by yaw and tilted down by pitch."""
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    fwd = np.array([cy * cp, sy * cp, -sp])
    left = np.array([-sy, cy, 0.0])
    up = np.cross(fwd, left)
    return np.column_stack((-left, -up, fwd))  # x right, y down, z forward


def test_headings_of_quaternions():
    assert math.isclose(yaw_of(*quaternion(0.7)), 0.7)
    assert math.isclose(yaw_of(*quaternion(-3.0)), -3.0)
    assert np.allclose(rotation(*quaternion(math.pi / 2)) @ [1, 0, 0], [0, 1, 0])


def test_where_a_camera_sits_from_its_optical_frame():
    x, y, z, yaw, pitch, roll = mount((0.2, 0.0, 0.3), optical(0.0, 0.2))
    assert (x, y, z) == (0.2, 0.0, 0.3)
    assert math.isclose(yaw, 0.0, abs_tol=1e-9) and math.isclose(pitch, 0.2) and math.isclose(roll, 0.0, abs_tol=1e-9)
    _, _, _, yaw, pitch, _ = mount((-0.6, 0.0, 0.3), optical(math.pi, 0.1))  # looking back
    assert math.isclose(abs(yaw), math.pi) and math.isclose(pitch, 0.1)
    _, _, _, yaw, pitch, roll = mount((0, 0, 0), np.eye(3), optical=False)  # a frame that looks along x
    assert (yaw, pitch, roll) == (0.0, 0.0, 0.0)


def test_a_scan_lands_in_the_robots_frame():
    pts = Sweep().add(0.0, [1.0, float("inf"), 2.0, 0.001], -math.pi / 2, math.pi / 2, 0.05, 10.0, (0.1, 0.0, math.pi),
                      (5.0, 5.0, 1.0))
    assert np.allclose(pts, [[0.1, 1.0], [0.1, -2.0]])  # a lidar mounted backwards: its right is the robot's left


def test_an_occupancy_grid_becomes_a_map_with_the_top_row_first():
    m = grid_to_map("m1", 3, 2, 0.05, (-1.0, 2.0), [0, 100, -1, 50, 70, 0])
    assert m.occupancy.tolist() == [[0, 1, 0], [0, 1, 2]]
    assert (m.origin_x, m.origin_y, m.resolution) == (-1.0, 2.0, 0.05)
    png = np.asarray(Image.open(io.BytesIO(m.png)).convert("RGB"))
    assert png.shape == (2, 3, 3) and tuple(png[1, 2]) == (244, 232, 219)  # unknown


def test_camera_frames_are_sent_as_jpeg_no_wider_than_960():
    bgr = np.zeros((100, 2000, 3), dtype=np.uint8)
    bgr[:, :, 2] = 255  # red, in BGR order
    jpg = image_to_jpeg("bgr8", 2000, 100, 2000 * 3, bgr.tobytes())
    img = Image.open(io.BytesIO(jpg)).convert("RGB")
    assert img.size == (960, 48) and img.getpixel((480, 24))[0] > 200 and img.getpixel((480, 24))[2] < 50
    assert image_to_jpeg("16UC1", 2, 2, 4, bytes(8)) is None
    info = scaled(Intrinsics(width=1920, height=1200, K=[960.0, 0, 960.0, 0, 960.0, 600.0, 0, 0, 1], D=[0.1] * 5), 960)
    assert (info.width, info.height) == (960, 600) and info.K[:6] == [480.0, 0, 480.0, 0, 480.0, 300.0]


def test_images_smaller_than_camera_info_says_keep_its_field_of_view_across():
    sim = Intrinsics(width=1920, height=1200, K=[957.8, 0, 960.0, 0, 957.8, 600.0, 0, 0, 1], D=[0.1] * 8)
    info = resized(sim, 640, 360)  # the simulator renders smaller than its camera_info says
    assert (info.width, info.height) == (640, 360) and info.D == sim.D
    assert math.isclose(info.K[0], 957.8 / 3) and math.isclose(info.K[4], 957.8 / 3)  # square pixels
    assert (info.K[2], info.K[5]) == (320.0, 180.0)
    assert resized(sim, 1920, 1200) is sim


def test_a_lidar_that_sends_part_of_a_turn_at_a_time_still_gives_all_round():
    sweep = Sweep(keep=0.4)
    inf = float("inf")
    lidar = (0.0, 0.0, 0.0)
    # three beams (right, ahead, left); each message has one of them, and the robot drives 0.1 m on in between
    sweep.add(0.0, [2.0, inf, inf], -math.pi / 2, math.pi / 2, 0.05, 10, lidar, (0.0, 0.0, 0.0))
    sweep.add(0.1, [inf, 3.0, inf], -math.pi / 2, math.pi / 2, 0.05, 10, lidar, (0.1, 0.0, 0.0))
    pts = sweep.add(0.2, [inf, inf, inf], -math.pi / 2, math.pi / 2, 0.05, 10, lidar, (0.2, 0.0, 0.0))  # an empty one
    assert np.allclose(sorted(map(tuple, pts.round(6))), [(-0.2, -2.0), (2.9, 0.0)])  # where they are now
    pts = sweep.add(0.55, [inf, inf, inf], -math.pi / 2, math.pi / 2, 0.05, 10, lidar, (0.2, 0.0, 0.0))
    assert len(pts) == 0  # too old to trust
