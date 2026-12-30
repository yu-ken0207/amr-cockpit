"""Route following: corners become legs, and the simulated robot drives them."""
import math
import threading
import time

import pytest

from amr_cockpit import route_runner
from amr_cockpit.adapters.base import CommandResult
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.protocol import Zone
from amr_cockpit.route_runner import Finish, RouteRunner, before_goal, legs, onward

ZONE = Zone(id="z", x1=0.5, y1=0.5, x2=1.5, y2=1.5)


def test_without_zones_in_the_way_the_robot_plans_the_whole_way():
    # 2026-11-08: forcing a Kachaka through every corner of the cockpit's plan sent it into a blocked gap.
    far = Zone(id="far", x1=3, y1=3, x2=4, y2=4)
    steps = legs([(0, 0), (1, 0), (1.1, 0.05), (1, 2)], final_yaw=None, zones=[far], room=0.27)
    assert [(round(x, 2), round(y, 2)) for x, y, _ in steps] == [(1, 2)]
    assert math.isclose(steps[0][2], math.atan2(2, 1))  # the direction it came from
    assert math.isclose(legs([(0, 0), (2, 0)], final_yaw=1.0)[-1][2], 1.0)


def test_corners_that_steer_around_a_zone_stay_and_close_ones_merge():
    steps = legs([(0, 0), (0, 2), (0.1, 2.05), (2, 2)], final_yaw=None, zones=[ZONE], room=0.27)
    assert [(round(x, 2), round(y, 2)) for x, y, _ in steps] == [(0, 2), (2, 2)]
    assert math.isclose(steps[0][2], 0.0)  # facing the next corner


def _stuck_robot(fake, errors=()):
    r = fake(command="move_to_pose_command", pose=(0.0, 0.0, 0.0))
    r.data["status"]["errors"] = [{"code": c, "texts": {}} for c in errors]
    r.move_to_pose = lambda x, y, yaw: CommandResult(ok=True)
    return r


def _wait(runner):
    deadline = time.time() + 5
    while runner.progress is not None and time.time() < deadline:
        time.sleep(0.05)


def test_gives_up_when_the_robot_keeps_reporting_an_error(fake, monkeypatch):
    # The same Kachaka kept trying for 50 s while reporting 22002 ("the road is too narrow").
    monkeypatch.setattr(route_runner, "ERROR_GRACE_S", 0.3)
    r = _stuck_robot(fake, errors=[22002])
    runner = RouteRunner(r, lambda: [])
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    _wait(runner)
    assert runner.alert.code == "route_blocked" and runner.alert.params["codes"] == "22002"
    assert runner.alert.params["leg"] == 1 and r.cancelled == 1


def test_gives_up_when_the_robot_gets_no_closer(fake, monkeypatch):
    monkeypatch.setattr(route_runner, "STUCK_S", 0.4)
    r = _stuck_robot(fake)
    runner = RouteRunner(r, lambda: [])
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    _wait(runner)
    assert runner.alert.code == "route_stuck" and r.cancelled == 1


def test_a_detour_the_robots_own_navigation_reports_is_not_taken_for_being_stuck(fake, monkeypatch):
    monkeypatch.setattr(route_runner, "STUCK_S", 0.4)
    r = _stuck_robot(fake)  # it gets no closer as the crow flies...
    left = [9.0]

    def status():  # ...but its own path keeps getting shorter, until it arrives
        left[0] -= 0.3  # more than PROGRESS_M a look
        done = left[0] <= 0
        if done:
            r.data["pose"] = (2.0, 0.0, 0.0)
        return {"battery": None, "power": "unknown", "command": None if done else "move_to_pose", "manual": False,
                "shelf": None, "errors": [], "remaining": left[0]}

    r.get = lambda name: (time.time(), status()) if name == "status" else (time.time(), r.data.get(name))
    runner = RouteRunner(r, lambda: [])
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    deadline = time.time() + 20
    while runner.progress is not None and time.time() < deadline:
        time.sleep(0.05)
    assert runner.alert is None and r.cancelled == 0


def test_a_route_cancelled_as_it_starts_is_not_waited_for(fake):
    # The sentry started a route to look closer and a halt cancelled it before the sentry read which run to wait
    # for: it read the number after it, which no route had, and waited the leg's whole timeout.
    r = _stuck_robot(fake)
    runner = RouteRunner(r, lambda: [])
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    started = runner.run_id
    runner.cancel()
    t = time.time()
    assert runner.wait(runner.run_id, 5.0) == ("cancelled", None)
    assert runner.wait(started, 5.0) == ("cancelled", None)
    assert time.time() - t < 1.0
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok  # the next route is waited for as before
    assert runner.wait(runner.run_id, 0.3) == ("running", None)
    runner.cancel()


def test_a_state_read_before_the_leg_went_out_is_not_taken_for_its_answer(fake):
    # 2026-12-19: Stop cancelled the sentry's walk and it set off home; the robot's state, read before the way home
    # went out, still said the walk's command ran, the next said none (the robot had not started the new one yet),
    # and the leg was taken as over, far from the dock: the robot stood there for ten minutes.
    r = fake(command=None, pose=(0.0, 0.0, 0.0))
    sent = {}
    r.move_to_pose = lambda x, y, yaw: sent.setdefault("at", time.time()) and CommandResult(ok=True)

    def get(name):
        now = time.time()
        ts = now - sent["at"] if "at" in sent else -1.0
        if name == "pose":
            return now, (2.0, 0.0, 0.0) if ts >= 1.5 else (0.0, 0.0, 0.0)
        if name != "status":
            return now, r.data.get(name)
        st = dict(r.data["status"])
        if ts < 0.3:  # read before the command went out: the walk's command still ran
            st.update(command="move_to_pose_command", command_at=sent.get("at", now) - 1.0)
        else:
            st.update(command="move_to_pose_command" if 0.8 <= ts < 1.5 else None, command_at=now)
        return now, st
    r.get = get
    runner = RouteRunner(r, lambda: [])
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "home").ok
    assert runner.wait(runner.run_id, 10.0)[0] == "arrived"


def test_goal_in_a_zone_is_refused():
    runner = RouteRunner(MockAdapter(), lambda: [Zone(id="z", x1=4, y1=4, x2=5, y2=5)])
    assert runner.start([(1, 1), (4.5, 4.5)], Finish(kind="point"), "pin").detail == "goal_in_zone"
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
        # a zone on the straight line keeps the corner, so the robot drives two legs
        zone = Zone(id="z", x1=x + 0.4, y1=y + 0.6, x2=x + 0.6, y2=y + 0.9)
        runner = RouteRunner(robot, lambda: [zone])
        assert runner.start([(x, y), (x + 1.0, y), (x + 1.0, y + 1.5)], Finish(kind="point"), "test").ok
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
        runner.start([(x, y), (x + 2.0, y), (x + 2.0, y + 2.0)], Finish(kind="point"), "test")
        time.sleep(1.0)
        runner.cancel()
        robot.cancel()
        assert runner.progress is None
        time.sleep(1.0)
        assert robot.goal is None
    finally:
        robot.cancel()


def _recording_robot(fake, goal=(2, 2)):
    """Every command runs for 0.3 s and ends where it was sent (docking and places at `goal`)."""
    r = fake(pose=(0.0, 0.0, 0.0))
    r.calls = []

    def arrive(call, x, y):
        r.calls.append(call)
        r.data["status"]["command"] = call[0]
        r.data["pose"] = (x, y, 0.0)
        threading.Timer(0.3, lambda: r.data["status"].update(command=None)).start()
        return CommandResult(ok=True)
    r.move_to_pose = lambda x, y, yaw: arrive(("pose", round(x, 2), round(y, 2)), x, y)
    r.move_to_location = lambda place: arrive(("place", place), *goal)
    def dock():  # a robot on its dock charges
        threading.Timer(0.35, lambda: r.data["status"].update(power="charging")).start()
        return arrive(("home",), *goal)
    r.return_home = dock
    r.move_shelf = lambda shelf, place: arrive(("shelf", shelf, place), *goal)
    r.return_shelf = lambda shelf: arrive(("shelf home", shelf), *goal)
    return r


def test_the_last_leg_is_the_robots_own_docking_or_drive_to_a_place(fake):
    # Going home: legs around the zone with "go to pose", then the robot's own docking for the last metre (the
    # zone is near the way in).
    for finish, last in ((Finish(kind="home"), ("home",)), (Finish(kind="place", place="printer"), ("place", "printer"))):
        r = _recording_robot(fake)
        runner = RouteRunner(r, lambda: [ZONE])
        assert runner.start([(0, 0), (0, 2), (2, 2)], finish, "x").ok
        assert runner.progress.kind == finish.kind
        _wait(runner)
        assert r.calls == [("pose", 0, 2), ("pose", 1.0, 2.0), last]


def test_a_shelf_is_set_down_by_the_robots_own_command_at_the_end(fake):
    for finish, last in ((Finish(kind="shelf", place="printer", shelf="s1"), ("shelf", "s1", "printer")),
                         (Finish(kind="shelf", shelf="s1"), ("shelf home", "s1"))):
        r = _recording_robot(fake)
        runner = RouteRunner(r, lambda: [ZONE])
        assert runner.start([(0, 0), (0, 2), (2, 2)], finish, "x", half_width=0.2).ok
        _wait(runner)
        assert r.calls == [("pose", 0, 2), ("pose", 1.0, 2.0), last]


def test_a_wider_load_keeps_a_corner_a_narrow_robot_could_skip(fake):
    # From (0, 0.2) to (2, 0.2) past a zone whose edge is 0.3 m off that line: the robot alone has room, a
    # 37 cm wide shelf does not, so the route keeps the corner (2 m from the zone) that steers it away.
    zone = Zone(id="z", x1=0.8, y1=0.5, x2=1.2, y2=1.0)
    points = [(0.0, 0.2), (1.0, -1.5), (2.0, 0.2)]
    assert legs(points, None, [zone], 0.12 + route_runner.ROOM_M) == [(2.0, 0.2, 0.0)]
    assert len(legs(points, None, [zone], 0.185 + route_runner.ROOM_M)) == 2


def test_corners_near_a_zone_are_always_driven_to():
    # The straight line from (0, 0) to (6, 0) clears the zone by 1 m, but the robot drives its own way between
    # corners: within a metre of a zone's room, it is sent to the planned corners instead.
    zone = Zone(id="z", x1=1.5, y1=1.0, x2=2.5, y2=2.0)
    points = [(0.0, 0.0), (2.0, 0.0), (4.0, 0.0), (6.0, 0.0)]
    assert [(x, y) for x, y, _ in legs(points, None, [zone], 0.27)] == [(2.0, 0.0), (6.0, 0.0)]
    assert [(x, y) for x, y, _ in legs(points, None, [], 0.27)] == [(6.0, 0.0)]


def test_near_a_zone_the_robots_own_command_drives_only_the_last_metre(fake):
    assert before_goal([(0.0, 0.0), (3.0, 0.0), (3.0, 0.5)], 1.0) == [(0.0, 0.0), (2.5, 0.0), (3.0, 0.0), (3.0, 0.5)]
    assert before_goal([(0.0, 0.0), (0.6, 0.0)], 1.0) == [(0.0, 0.0), (0.6, 0.0)]
    for zones, calls in (([Zone(id="z", x1=2.0, y1=0.5, x2=2.5, y2=1.0)], [("pose", 2.0, 0), ("home",)]),
                         ([], [("home",)])):
        r = _recording_robot(fake, goal=(3, 0))
        runner = RouteRunner(r, lambda: zones)
        assert runner.start([(0, 0), (3, 0)], Finish(kind="home"), "x").ok
        _wait(runner)
        assert r.calls == calls


def test_tells_the_watchdog_where_each_leg_ends(fake):
    r = _recording_robot(fake)
    seen = []
    move = r.move_to_pose
    r.move_to_pose = lambda x, y, yaw: seen.append(runner.leg_target) or move(x, y, yaw)
    runner = RouteRunner(r, lambda: [ZONE])
    runner.start([(0, 0), (0, 2), (2, 2)], Finish(kind="point"), "x")
    _wait(runner)
    assert seen == [(0, 2), (2, 2)] and runner.leg_target is None


def test_a_corner_counts_once_the_robot_is_close(fake, monkeypatch):
    # 2026-11-08: a corner 15 cm from a wall; the robot got within 14 cm and kept fine-tuning until given up.
    monkeypatch.setattr(route_runner, "STUCK_S", 3.0)
    r = _recording_robot(fake)
    r.move_to_pose = lambda x, y, yaw: (r.calls.append(("pose", x, y)), r.data["status"].update(command="move"),
                                        r.data.update(pose=(x - 0.15, y, 0.0)))[-1] or CommandResult(ok=True)
    runner = RouteRunner(r, lambda: [ZONE])
    runner.start([(0, 0), (0, 2), (2, 2)], Finish(kind="home"), "x")
    t0 = time.time()
    _wait(runner)
    assert ("home",) in r.calls and time.time() - t0 < 2  # moved on at the corner, docked by itself


def test_docking_is_not_taken_for_being_stuck(fake, monkeypatch):
    # 2026-11-08: 27 cm from the dock the robot turned and backed for more than 30 s; the route gave up on it.
    monkeypatch.setattr(route_runner, "STUCK_S", 0.4)
    r = _recording_robot(fake)

    def dock():
        r.calls.append(("home",))
        r.data["status"]["command"] = "return_home"
        r.data["pose"] = (1.8, 2.0, 0.0)  # close, and staying there while it docks
        threading.Timer(1.2, lambda: (r.data.update(pose=(2.0, 2.0, 0.0)),
                                      r.data["status"].update(command=None, power="charging"))).start()
        return CommandResult(ok=True)
    r.return_home = dock
    runner = RouteRunner(r, lambda: [])
    runner.start([(0, 0), (2, 2)], Finish(kind="home"), "x")
    run = runner.run_id
    assert runner.wait(run, 5) == ("arrived", None)


def _missing_the_dock(fake, monkeypatch, misses):
    """A robot whose own docking ends beside the dock the first `misses` times (11802, "failed to charge")."""
    monkeypatch.setattr(route_runner, "DOCK_WAIT_S", 0.5)
    r = _recording_robot(fake)
    tries = []

    def dock():
        tries.append(1)
        r.data["status"]["command"] = "return_home"
        r.data["pose"] = (2.0, 2.3, 0.0)  # beside the dock
        charged = len(tries) > misses
        threading.Timer(0.3, lambda: r.data["status"].update(command=None, power="charging" if charged else "discharging")).start()
        return CommandResult(ok=True)
    r.return_home = dock
    return r, tries


def test_going_home_tries_the_dock_once_more_when_the_robot_is_not_charging(fake, monkeypatch):
    r, tries = _missing_the_dock(fake, monkeypatch, misses=1)
    runner = RouteRunner(r, lambda: [])
    runner.start([(0, 0), (2, 2)], Finish(kind="home"), "x")
    assert runner.wait(runner.run_id, 10) == ("arrived", None) and len(tries) == 2


def test_going_home_fails_when_the_robot_still_does_not_charge(fake, monkeypatch):
    r, tries = _missing_the_dock(fake, monkeypatch, misses=5)
    runner = RouteRunner(r, lambda: [])
    runner.start([(0, 0), (2, 2)], Finish(kind="home"), "x")
    outcome, note = runner.wait(runner.run_id, 10)
    assert outcome == "failed" and note.code == "dock_failed" and len(tries) == route_runner.DOCK_TRIES


def test_a_corner_out_of_reach_by_the_dock_is_left_for_the_robots_own_way_home(fake):
    # 2026-11-21: the corner 0.35 m before the dock was "too narrow" for a Kachaka; the route ended beside the dock.
    r = _recording_robot(fake)
    r.data["pose"] = (2.0, 1.0, 0.0)  # a metre from the dock at (2, 2)
    r.move_to_pose = lambda x, y, yaw: (r.calls.append(("pose", x, y)), CommandResult(ok=False, code=22002))[-1]
    runner = RouteRunner(r, lambda: [ZONE])
    runner.start([(2, 1), (1.9, 1.6), (2, 2)], Finish(kind="home"), "x")
    assert runner.wait(runner.run_id, 5) == ("arrived", None) and r.calls[-1] == ("home",)
    r.calls.clear()
    r.data["pose"] = (0.0, 0.0, 0.0)  # far from the dock the route fails as before
    runner.start([(0, 0), (0, 2), (2, 2)], Finish(kind="home"), "x")
    assert runner.wait(runner.run_id, 5)[0] == "failed" and ("home",) not in r.calls


def test_a_command_the_robot_does_not_answer_is_asked_again_and_then_the_route_ends_failed(fake, monkeypatch):
    # 2026-11-25: one "go to pose" timed out between two stops of a patrol; the exception ended the route's thread
    # without the route ending, the patrol waited for it all night and the robot stood there until it ran flat.
    monkeypatch.setattr(route_runner, "ASK_WAIT_S", 0.01)
    r = fake(pose=(0.0, 0.0, 0.0))
    asked = []

    def no_answer(x, y, yaw):
        asked.append(1)
        raise TimeoutError("Deadline Exceeded")
    r.move_to_pose = no_answer
    runner = RouteRunner(r, lambda: [])
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    outcome, why = runner.wait(runner.run_id, 5)
    assert (outcome, why.code, len(asked)) == ("failed", "robot_unreachable", route_runner.ASK_TRIES)
    assert runner.progress is None


def test_one_answer_missed_is_no_failure(fake, monkeypatch):
    monkeypatch.setattr(route_runner, "ASK_WAIT_S", 0.01)
    r = fake(pose=(2.0, 0.0, 0.0))  # there already: its command runs a moment and is done
    asked = []

    def second_time(x, y, yaw):
        asked.append(1)
        if len(asked) == 1:
            raise TimeoutError("Deadline Exceeded")
        r.data["status"]["command"] = "move_to_pose_command"
        threading.Timer(0.5, lambda: r.data["status"].update(command=None)).start()
        return CommandResult(ok=True)
    r.move_to_pose = second_time
    runner = RouteRunner(r, lambda: [])
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    assert runner.wait(runner.run_id, 5)[0] == "arrived" and len(asked) == 2


def test_a_bug_in_the_route_ends_it_failed_and_leaves_nobody_waiting(fake, monkeypatch):
    r = fake(pose=(0.0, 0.0, 0.0))
    r.move_to_pose = lambda x, y, yaw: CommandResult(ok=True)
    runner = RouteRunner(r, lambda: [])
    monkeypatch.setattr(runner, "_wait_leg", lambda *a, **k: 1 / 0)
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    outcome, why = runner.wait(runner.run_id, 5)
    assert (outcome, why.code) == ("failed", "route_failed") and runner.progress is None


def test_being_stuck_tells_the_errors_the_robot_said_on_the_way(fake, monkeypatch):
    # 2026-12-02: a Kachaka said 22002 ("the road is too narrow") a second before the leg was given up as stuck
    monkeypatch.setattr(route_runner, "STUCK_S", 0.4)
    r = _stuck_robot(fake, errors=[22002])
    runner = RouteRunner(r, lambda: [])
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    _wait(runner)
    assert runner.alert.code == "route_stuck" and runner.alert.params["codes"] == "22002"


def test_the_page_state_leaves_out_when_the_status_was_read(fake, tmp_path):
    # 2026-12-19: the Kachaka adapter's status said when it was read, and the page got no state at all.
    from amr_cockpit.config import Config
    from amr_cockpit.server import Cockpit
    r = fake(pose=(0.0, 0.0, 0.0))
    r.data["status"]["command_at"] = time.time()
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), r)
    try:
        assert ck.state().status is not None
    finally:
        ck.close()


def test_a_stop_that_comes_late_does_not_end_the_next_drive(fake):
    """The robot ends a drive as it begins it, by the stop before it: sent once more, and once only."""
    r = fake(pose=(0.0, 0.0, 0.0))
    asked = []

    def drive(x, y, yaw):
        asked.append((x, y))
        r.data["status"] = {**r.data["status"], "command": "go"}
        there = len(asked) > 1
        threading.Timer(0.4, lambda: r.data.update(status={**r.data["status"], "command": None}, **({"pose": (x, y, 0.0)} if there else {}))).start()
        return CommandResult(ok=True)
    r.move_to_pose = drive
    runner = RouteRunner(r, lambda: [])
    runner.cancel()
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    assert runner.wait(runner.run_id, 10.0)[0] == "arrived" and len(asked) == 2
    asked.clear()
    r.data["pose"] = (0.0, 0.0, 0.0)
    runner._cut_at = -100.0  # nobody stopped anything: it is not sent again
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    assert runner.wait(runner.run_id, 10.0)[0] == "failed" and len(asked) == 1


def test_a_command_on_its_way_when_the_route_is_cancelled_is_stopped_before_the_next_goes_out(fake):
    """2026-12-31: the cancelled route's command reached a simulated robot after the stop and the way home."""
    r = _recording_robot(fake)
    going, let = threading.Event(), threading.Event()
    arrive = r.move_to_pose

    def slow(x, y, yaw):
        if not going.is_set():
            going.set()
            let.wait(5)
        return arrive(x, y, yaw)
    r.move_to_pose = slow
    r.cancel = lambda: r.calls.append(("stop",)) or CommandResult(ok=True)
    runner = RouteRunner(r, lambda: [])
    assert runner.start([(0, 0), (5, 0)], Finish(kind="point"), "pin").ok
    assert going.wait(5)
    t0 = time.time()
    runner.cancel()
    r.cancel()
    assert time.time() - t0 < 0.5  # a stop does not wait for the command that is on its way
    assert runner.start([(0, 0), (2, 2)], Finish(kind="point"), "next").ok
    time.sleep(0.2)
    let.set()
    assert runner.wait(runner.run_id, 10)[0] == "arrived"
    assert r.calls == [("stop",), ("pose", 5, 0), ("stop",), ("pose", 2, 2)]


def test_a_cancelled_route_does_not_ask_again(fake, monkeypatch):
    monkeypatch.setattr(route_runner, "ASK_WAIT_S", 0.01)
    r = fake(pose=(0.0, 0.0, 0.0))
    runner, asked, stops = RouteRunner(r, lambda: []), [], []

    def cancelled_meanwhile(x, y, yaw):
        asked.append(1)
        runner.cancel()
        raise TimeoutError("Deadline Exceeded")
    r.move_to_pose = cancelled_meanwhile
    r.cancel = lambda: stops.append(1)
    assert runner.start([(0, 0), (2, 0)], Finish(kind="point"), "pin").ok
    time.sleep(0.5)
    assert len(asked) == 1 and len(stops) == 1  # it may have arrived all the same


def test_the_way_on_is_told_from_the_way_that_was_planned():
    way = [(0.0, 0.0), (0.0, 7.0), (5.0, 7.0)]
    assert onward(way, (0.1, 3.0, 0.0)) == pytest.approx(math.pi / 2, abs=0.15)
    assert onward(way, (0.0, 6.9, 2.0)) == pytest.approx(0.0, abs=0.15)  # round the corner, whichever way it looks
    assert onward(way, (4.98, 7.0, 0.0)) is None  # there already
    assert onward([], (0.0, 0.0, 0.0)) is None and onward(way, None) is None
