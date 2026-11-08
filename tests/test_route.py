"""Route following: corners become legs, and the simulated robot drives them."""
import math
import time

from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.protocol import Zone
from amr_cockpit.route_runner import RouteRunner, legs


def test_legs_face_the_next_corner_and_merge_close_ones():
    steps = legs([(0, 0), (1, 0), (1.1, 0.05), (1, 2)], final_yaw=None)
    assert [(round(x, 2), round(y, 2)) for x, y, _ in steps] == [(1, 0), (1, 2)]
    assert math.isclose(steps[0][2], math.pi / 2)  # facing the next corner
    assert math.isclose(steps[-1][2], math.pi / 2)  # keeps the direction of the last leg
    assert math.isclose(legs([(0, 0), (2, 0)], final_yaw=1.0)[-1][2], 1.0)


def test_goal_in_a_zone_is_refused():
    runner = RouteRunner(MockAdapter(), lambda: [Zone(id="z", x1=4, y1=4, x2=5, y2=5)])
    assert runner.start([(1, 1), (4.5, 4.5)], None, None, "pin").detail == "goal_in_zone"
    assert runner.progress is None


def test_drives_a_route_with_the_simulated_robot():
    robot = MockAdapter()
    robot.start()
    try:
        robot.depart_dock()
        deadline = time.time() + 10
        while robot.goal is not None and time.time() < deadline:
            time.sleep(0.05)
        x, y, _ = robot.pose
        runner = RouteRunner(robot, lambda: [])
        assert runner.start([(x, y), (x + 1.0, y), (x + 1.0, y + 1.5)], None, None, "test").ok
        assert runner.progress.legs == 2
        deadline = time.time() + 40
        while runner.progress is not None and time.time() < deadline:
            time.sleep(0.1)
        assert runner.progress is None
        assert math.hypot(robot.pose[0] - (x + 1.0), robot.pose[1] - (y + 1.5)) < 0.2
    finally:
        robot.cancel()


def test_cancel_stops_following():
    robot = MockAdapter()
    robot.start()
    try:
        robot.depart_dock()
        time.sleep(5)
        x, y, _ = robot.pose
        runner = RouteRunner(robot, lambda: [])
        runner.start([(x, y), (x + 2.0, y), (x + 2.0, y + 2.0)], None, None, "test")
        time.sleep(1.0)
        runner.cancel()
        robot.cancel()
        assert runner.progress is None
        time.sleep(1.0)
        assert robot.goal is None
    finally:
        robot.cancel()
