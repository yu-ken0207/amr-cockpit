"""The simulated robot: planning, rendering, and that it actually drives and docks."""
import math
import time

import pytest

from amr_cockpit.adapters.mock import DOCK_POSE, HZ, MockAdapter
from amr_cockpit.adapters.mock_world import World
from amr_cockpit.geometry import rect_perimeter, to_world


def test_planner_goes_around_the_wall():
    w = World()
    path = w.plan((2.0, 2.0), (12.5, 2.0))  # through the door in the wall at x = 8
    assert path is not None and math.hypot(path[-1][0] - 12.5, path[-1][1] - 2.0) < 1e-9
    assert any(3.0 <= y <= 4.2 for x, y in path if 7.9 < x < 8.2)
    assert w.plan((2.0, 2.0), (8.05, 1.0)) is None  # inside the wall


def test_render_is_a_jpeg():
    jpg = World().render(2.0, 2.0, 0.0, 0.09, 0, 160, 90)
    assert jpg[:2] == b"\xff\xd8"


def test_departs_drives_and_returns_home():
    robot = MockAdapter()
    robot.start()
    try:
        time.sleep(0.3)
        assert robot.get("status")[1]["power"] == "charging"
        assert robot.depart_dock().ok
        deadline = time.time() + 10
        while robot.goal is not None and time.time() < deadline:
            time.sleep(0.05)
        x, y, _ = robot.pose
        assert math.hypot(x - DOCK_POSE[0], y - DOCK_POSE[1]) > 0.3
        assert robot.return_home().ok
        deadline = time.time() + 30
        while robot.goal is not None and time.time() < deadline:
            time.sleep(0.05)
        time.sleep(0.3)
        assert robot.get("status")[1]["power"] == "charging"
    finally:
        robot.cancel()


def test_frame_age_is_known_only_when_it_makes_sense():
    import time
    from amr_cockpit.adapters.base import StreamStore
    st = StreamStore()
    assert st.age("front") is None
    now = time.time()
    for k in range(5):
        st.put("front", b"jpg", taken=now - 0.11)
    assert abs(st.age("front") - 0.11) < 0.02
    st.put("back", b"jpg", taken=now + 3)  # the robot's clock is ahead: not a real age
    assert st.age("back") is None
    st.put("scan", [1, 2])  # nothing says when it was taken
    assert st.age("scan") is None


def test_the_simulated_cameras_can_show_the_office_late_as_real_ones_do():
    robot = MockAdapter(camera_delay=0.3)
    now = time.time()
    robot.poses.extend([(now - 0.5, 1.0, 1.0, 0.0), (now - 0.3, 1.0, 1.0, 0.2), (now - 0.1, 1.0, 1.0, 0.4)])
    assert robot._pose_at(now - 0.25) == (1.0, 1.0, 0.2)  # the latest pose by then
    assert robot._pose_at(now - 9) == tuple(robot.pose)  # nothing that old: where it is


def test_a_simulated_robot_can_be_a_twin_put_where_poses_say(monkeypatch):
    """follow_udp: each pose puts it there and it stands still; once they stop, it drives again."""
    import json
    import socket

    from amr_cockpit.adapters import mock as mock_mod

    monkeypatch.setattr(mock_mod, "PUT_QUIET_S", 0.3)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    robot = MockAdapter(follow_udp=f"127.0.0.1:{port}")
    robot.start()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(b"not a pose", ("127.0.0.1", port))
            s.sendto(json.dumps({"x": 3.0, "y": 2.0, "yaw": 1.0}).encode(), ("127.0.0.1", port))
            time.sleep(0.3)
            robot.set_velocity(0.2, 0.0)
            s.sendto(json.dumps({"x": 3.0, "y": 2.0, "yaw": 1.0}).encode(), ("127.0.0.1", port))
            time.sleep(0.15)
        _, pose = robot.get("pose")
        assert pose == pytest.approx((3.0, 2.0, 1.0), abs=1e-3)  # put there, not driven while being put
        time.sleep(0.4)
        for _ in range(20):
            robot.set_velocity(0.2, 0.0)
            time.sleep(0.05)
        _, pose = robot.get("pose")
        assert math.hypot(pose[0] - 3.0, pose[1] - 2.0) > 0.05  # left alone, it drives
    finally:
        robot.close()


def test_it_drives_round_the_end_of_a_wall():
    """From the printer to the dock through the door at x = 8: it cut that corner, touched the wall and stood there."""
    r = MockAdapter()
    r.pose = [12.6, 2.4, -0.15]
    assert r.return_home().ok
    dt = 1 / HZ
    for _ in range(100 * HZ):
        v, w = r._target(1e9)
        x, y, yaw = r.pose
        if r.goal.get("phase") == "back":
            return
        yaw += w * dt
        x, y = x + v * math.cos(yaw) * dt, y + v * math.sin(yaw) * dt
        body = to_world(rect_perimeter(r.body.x0, r.body.x1, r.body.y0, r.body.y1, 0.04), x, y, yaw)
        assert not r.world.blocked(body[:, 0], body[:, 1]).any(), (x, y)
        r.pose = [x, y, yaw]
    raise AssertionError("not home")
