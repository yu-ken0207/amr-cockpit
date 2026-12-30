"""Moving shelves around keep-out zones: approach, the robot's own pick-up, carry with the wider load."""
import math
import time
from dataclasses import replace

import pytest

from amr_cockpit import safety, zones as zone_ops
from amr_cockpit import protocol as P
from amr_cockpit.adapters.base import CommandResult, Place, ShelfInfo
from amr_cockpit.adapters.kachaka import KachakaAdapter
from amr_cockpit.adapters.mock import SHELF, MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.protocol import Zone
from amr_cockpit.route_runner import RouteRunner
from amr_cockpit.server import Cockpit
from amr_cockpit.shelf_mover import ShelfMover, place_of


def test_a_shelf_on_board_widens_the_footprint():
    body = safety.carrying(KachakaAdapter.body, width=0.37, depth=0.32)
    assert (body.y0, body.y1) == (-0.185, 0.185)
    assert (body.x0, body.x1) == (KachakaAdapter.body.x0, KachakaAdapter.body.x1)  # shorter than the robot
    assert safety.carrying(KachakaAdapter.body, width=0.2, depth=0.6).x1 == pytest.approx(0.3435)


def test_the_place_a_shelf_stands_at():
    # The office shelf on 2026-11-09: 0.40 m behind its home place, or on another place it was set down at.
    shelf = ShelfInfo(id="S01", name="", x=1.694, y=0.151, home="S01_home", size=(0.37, 0.32, 1.5), theta=-3.112)
    home = Place("S01_home", "", 1.298, 0.150, -3.128)
    test = Place("L02", "", -2.006, -0.771, -3.105)
    assert place_of(shelf, [home, test]) == home
    assert place_of(replace(shelf, x=-2.044, y=-0.756), [home, test]) == test
    assert place_of(replace(shelf, x=0.4), [home, test]) is None


def test_a_shelf_still_on_board_at_the_end_is_reported(fake):
    # 2026-11-09: the robot's own move ended at the place with the shelf still on board, and nothing said so.
    r = fake(pose=(0.0, 0.0, 0.0))
    r.data["status"]["shelf"] = "S01"
    mover = ShelfMover(r, route=None, go=None, carried=None, out=None)
    mover.job = 1
    ok, why = mover._set_down(1)
    assert not ok and why.code == "shelf_not_set_down"
    r.data["status"]["shelf"] = None
    assert mover._set_down(1) == (True, None)


def test_a_fetch_cancelled_while_it_was_sent_is_stopped(fake):
    r = fake(pose=(0.0, 0.0, 0.0))
    mover = ShelfMover(r, route=RouteRunner(r, lambda: []), go=None, carried=None, out=None)
    mover.job, calls = 1, []

    def fetch(shelf):
        mover.cancel()
        calls.append("fetch")
        return CommandResult(ok=True)
    r.return_shelf = fetch
    r.cancel = lambda: calls.append("stop")
    assert mover._fetch(1, SHELF, None, True) == (False, None) and calls == ["fetch", "stop"]
    assert mover._fetch(1, SHELF, None, True) == (False, None) and calls == ["fetch", "stop"]  # nor sent at all


ZONES = [Zone(id="low", x1=3.5, y1=0.0, x2=4.5, y2=2.0),  # across the way from the dock to the shelf
         Zone(id="mid", x1=2.5, y1=3.6, x2=4.5, y2=4.4)]  # across the way from the shelf to the desks


def cockpit(tmp_path):
    robot = MockAdapter()
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), robot)
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    ck.zone_store.save("mock-office", ZONES)
    return ck, robot


def watch(ck, robot, until, timeout=150):
    """Poll until `until()` holds; returns the closest the body (with the shelf when on board) came to a zone."""
    closest, deadline = math.inf, time.time() + timeout
    while time.time() < deadline:
        _, pose = robot.get("pose")
        _, status = robot.get("status")
        body = ck._carrying(SHELF) if status["shelf"] else robot.body
        closest = min([closest] + [zone_ops.clearance(z, pose, body) for z in ZONES])
        if until():
            return closest
        time.sleep(0.05)
    raise AssertionError("timed out")


@pytest.mark.slow
def test_a_shelf_goes_to_a_place_and_back_home_without_entering_a_zone(tmp_path):
    ck, robot = cockpit(tmp_path)
    try:
        robot.depart_dock()
        time.sleep(2)
        assert ck.move_shelf("cart", "desk").ok
        closest = watch(ck, robot, lambda: ck.shelf_mover.shelf is None and not robot.get("status")[1]["command"])
        assert ck.shelf_mover.alert is None and ck.route.alert is None
        shelf = robot.shelves()[0]
        assert math.hypot(shelf.x - 3.3, shelf.y - 5.6) < 0.1  # set down on the desk place
        assert robot.get("status")[1]["shelf"] is None
        assert closest > 0, closest

        assert ck.move_shelf("cart", None).ok  # back home: picked up again, returned by the robot's own command
        closest = watch(ck, robot, lambda: ck.shelf_mover.shelf is None and not robot.get("status")[1]["command"])
        shelf = robot.shelves()[0]
        assert ck.shelf_mover.alert is None and math.hypot(shelf.x - SHELF.x, shelf.y - SHELF.y) < 0.1
        assert closest > 0, closest
    finally:
        ck.shelf_mover.cancel()
        ck.route.cancel()
        robot.cancel()


def test_refused_up_front_and_stopped_by_whoever_takes_over(tmp_path):
    ck, robot = cockpit(tmp_path)
    try:
        ck.zone_store.save("mock-office", ZONES + [Zone(id="desk", x1=3.0, y1=5.3, x2=3.6, y2=5.9)])
        assert ck.move_shelf("cart", "desk").detail == "goal_in_zone"
        assert ck.move_shelf("cart", "nowhere").detail == "place_missing"
        # the east half shut off (its door, and the way through the meeting room): refused before anything moves
        ck.zone_store.save("mock-office", ZONES + [Zone(id="door", x1=7.5, y1=2.8, x2=8.6, y2=4.4),
                                                   Zone(id="north", x1=7.5, y1=7.0, x2=8.6, y2=11.0)])
        assert ck.move_shelf("cart", "printer").detail == "no_route"
        assert ck.shelf_mover.shelf is None and robot.goal is None
        ck.zone_store.save("mock-office", ZONES)
        robot.depart_dock()
        time.sleep(2)
        assert ck.move_shelf("cart", "printer").ok
        time.sleep(1.5)
        assert ck.route.progress is not None and ck.route.progress.name == "Cart"
        ck.emergency_stop("me")
        time.sleep(0.5)
        assert ck.shelf_mover.shelf is None and ck.route.progress is None and robot.goal is None
        assert ck.shelf_mover.alert is None  # a stop somebody pressed is not a failure
    finally:
        ck.teleop.release_estop()
        robot.cancel()


@pytest.mark.slow
def test_a_shelf_pushed_off_its_place_is_fetched_by_the_robot_from_its_own_side(tmp_path):
    # 2026-12-23: the cockpit chose the side, drove to the wall behind the shelf and pushed it askew.
    ck, robot = cockpit(tmp_path)
    try:
        robot.depart_dock()
        time.sleep(2)
        with robot.lock:
            robot.shelf = [3.7, 5.3, 1.0]  # at no saved place
        near = ck._near_shelf(robot.shelves()[0])
        assert math.dist(near[:2], (3.7, 5.3)) == pytest.approx(1.0) and not ck._wall_between(near[:2], (3.7, 5.3), 0.185)
        assert ck.move_shelf("cart", None).ok
        closest = watch(ck, robot, lambda: ck.shelf_mover.shelf is None and not robot.get("status")[1]["command"])
        shelf = robot.shelves()[0]
        assert ck.shelf_mover.alert is None and math.hypot(shelf.x - SHELF.x, shelf.y - SHELF.y) < 0.1
        assert closest > 0, closest
    finally:
        ck.shelf_mover.cancel()
        robot.cancel()


@pytest.mark.slow
def test_without_zones_the_robot_does_it_all_and_is_driven_out_when_it_ends_under_the_shelf(tmp_path, monkeypatch):
    # 2026-12-23: its own return set the shelf down and ended under it (11003).
    ck, robot = cockpit(tmp_path)
    try:
        ck.zone_store.save("mock-office", [])
        robot.depart_dock()
        time.sleep(2)
        monkeypatch.setattr(robot, "_spots", lambda place: ((place.x, place.y), (place.x, place.y)))
        assert ck.move_shelf("cart", "desk").ok
        watch(ck, robot, lambda: ck.shelf_mover.shelf is None)
        _, pose = robot.get("pose")
        shelf = robot.shelves()[0]
        assert ck.shelf_mover.alert is None and math.dist((shelf.x, shelf.y), (3.3, 5.6)) < 0.1
        assert 0.35 < math.dist(pose[:2], (shelf.x, shelf.y)) < 0.6
        monkeypatch.setattr(ck, "_wall_between", lambda a, b, room: True)  # walls on both sides: it says so
        assert not ck._out_from_under(shelf, lambda: True)
    finally:
        ck.shelf_mover.cancel()
        robot.cancel()


def test_near_the_shelf_is_near_enough(tmp_path):
    # 2026-12-23: next to its dock the robot turned to and fro at the spot near the shelf until the route was given up.
    ck, robot = cockpit(tmp_path)
    try:
        robot.depart_dock()
        time.sleep(2)
        _, pose = robot.get("pose")
        robot.move_to_pose = lambda x, y, yaw: robot._navigate(pose[0], pose[1], None, "never_there") and robot.goal.update(
            then=lambda: dict(robot.goal)) or CommandResult(ok=True)
        fetched = []
        robot.move_shelf = lambda shelf, place: fetched.append(place) or CommandResult(ok=False)
        ck._near_shelf = lambda shelf: (pose[0] + 0.2, pose[1], 0.0)
        ck.shelves = {}
        assert ck.move_shelf("cart", "desk").ok
        deadline = time.time() + 5
        while not fetched and time.time() < deadline:
            time.sleep(0.1)
        assert fetched == ["desk"]
    finally:
        ck.shelf_mover.cancel()
        robot.cancel()


def test_a_shelf_it_cannot_pick_up_is_given_up_and_told(tmp_path, monkeypatch):
    ck, robot = cockpit(tmp_path)
    try:
        ck.zone_store.save("mock-office", [])
        told = []
        ck.alerts.channels.post = lambda mention, message, photo=None: told.append((message, photo))
        monkeypatch.setattr(robot, "move_shelf", lambda shelf, place: CommandResult(ok=False, code=1))
        assert ck.move_shelf("cart", "desk").ok
        deadline = time.time() + 10
        while not told and time.time() < deadline:
            time.sleep(0.1)
        assert ck.shelf_mover.alert.code == "shelf_not_docked"
        assert "could not pick up the shelf" in told[0][0]["description"] and "The robot: " in told[0][0]["description"]
    finally:
        robot.cancel()


@pytest.mark.slow
def test_the_assistant_says_so_when_the_shelf_did_not_get_there(tmp_path):
    ck, robot = cockpit(tmp_path)
    try:
        do = ck.assistant.do
        step = P.AssistantStep(do="move_shelf", shelf="cart", place="printer")
        ck.teleop.take("p")
        ck.shelf_mover.outcomes[7] = (False, P.Note(code="route_stuck"))
        ck.handle = lambda page, msg: setattr(ck.shelf_mover, "job", 7)  # the cockpit's own move, which got stuck
        got = do._move_shelf("p", step, lambda: False, "t")
        assert (got.result, got.reason) == ("failed", "stuck") and "not carried" in got.note
        ck.handle = lambda page, msg: ck.shelf_mover.cancel()  # the robot's own command, which ended with the shelf where it was
        got = do._move_shelf("p", step, lambda: False, "t")
        assert (got.result, got.reason) == ("failed", "shelf_not_there")
        assert do._return_shelf("p", P.AssistantStep(do="return_shelf", shelf="cart"), lambda: False, "t").result == "ok"  # it is home
    finally:
        robot.cancel()


@pytest.mark.slow
def test_a_shelf_goes_home_though_the_map_has_a_wall_there(tmp_path):
    # 2026-12-23: the home stands right against a partition, and its spot is wall on the map.
    ck, robot = cockpit(tmp_path)
    try:
        robot.depart_dock()
        time.sleep(2)
        ck.assistant.do.lang = lambda: "en"
        ck.teleop.take("p")
        carry = lambda do, **kw: getattr(ck.assistant.do, "_" + do)("p", P.AssistantStep(do=do, shelf="cart", **kw), lambda: False, "t")  # noqa: E731
        assert carry("move_shelf", place="desk").result == "ok"
        home = next(p for p in ck.robot_places if p.id == "cart_home")
        m = ck.map
        row, col = m.occupancy.shape[0] - 1 - int((home.y - m.origin_y) / m.resolution), int((home.x - m.origin_x) / m.resolution)
        walled = m.occupancy.copy()
        walled[row - 5:row + 6, col - 5:col + 6] = 1
        ck.map = replace(m, occupancy=walled)
        ck.planner.set_map(ck.map)
        assert ck.plan(home.x, home.y, reach=True) is None
        assert carry("return_shelf").result == "ok"
        shelf = robot.shelves()[0]
        assert math.hypot(shelf.x - SHELF.x, shelf.y - SHELF.y) < 0.1
    finally:
        ck.shelf_mover.cancel()
        robot.cancel()
