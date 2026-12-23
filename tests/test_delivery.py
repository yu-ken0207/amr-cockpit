"""Bringing a shelf to someone (delivery.py) with the simulated robot and its one shelf."""
import math
import time

import pytest

from amr_cockpit import delivery as dv
from amr_cockpit import protocol as P
from amr_cockpit.adapters.base import CommandResult
from amr_cockpit.adapters.mock import SHELF, MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit

DESK = (3.3, 5.6)


def started(tmp_path):
    robot = MockAdapter()
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), robot)
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    assert ck.teleop.take("me")
    return robot, ck


def wait(cond, secs):
    deadline = time.time() + secs
    while not cond() and time.time() < deadline:
        time.sleep(0.1)
    return cond()


def at_rest(robot) -> bool:
    x, y, _ = robot.pose
    time.sleep(0.3)
    return math.hypot(robot.pose[0] - x, robot.pose[1] - y) < 0.005


def phase(ck):
    live = ck.delivery.live
    return live.phase if live else None


@pytest.mark.slow
def test_it_waits_there_with_the_shelf_until_someone_presses_received_then_takes_it_home(tmp_path):
    robot, ck = started(tmp_path)
    req = P.DeliveryRequest(shelf="cart", to="desk", wait_s=120, remind_s=0, lang="zh-TW")
    r = ck.handle("me", P.DeliveryStartMsg(t="delivery_start", request=req))
    assert r is not None and r.ok, r
    assert phase(ck) == "fetching"
    assert not ck.start_patrol("r").ok and ck.departure_blocker() == ("delivery_running", False)
    assert ck.handle("me", P.HomeMsg(t="home")).error.note.code == "delivery_running"
    assert wait(lambda: phase(ck) == "carrying", 60), ck.delivery.state()
    assert wait(lambda: phase(ck) == "waiting", 90), ck.delivery.state()
    x, y, _ = robot.pose
    assert robot.aboard == "cart" and math.hypot(x - DESK[0], y - DESK[1]) < 0.3  # there, the shelf on board
    run = ck.delivery.live.run
    assert ck.handle("someone", P.DeliveryReceivedMsg(t="delivery_received", run="20000101-000000")
                     ).error.note.code == "not_waiting"  # an old page's press
    assert ck.handle("someone at the desk", P.DeliveryReceivedMsg(t="delivery_received", run=run)).ok
    assert wait(lambda: ck.delivery.live is None, 150), ck.delivery.state()
    done = ck.delivery_store.runs()[0]
    assert done.outcome == "received" and done.received_by == "someone at the desk" and done.why is None
    assert done.arrived and done.received >= done.arrived
    assert robot.aboard is None and math.hypot(robot.shelf[0] - SHELF.x, robot.shelf[1] - SHELF.y) < 0.15  # home
    assert robot.get("status")[1]["power"] in ("charging", "full")


def test_stopped_on_the_way_it_stays_where_it_is(tmp_path):
    robot, ck = started(tmp_path)
    req = P.DeliveryRequest(shelf="cart", to="meeting")
    assert ck.handle("me", P.DeliveryStartMsg(t="delivery_start", request=req)).ok
    assert wait(lambda: phase(ck) == "carrying", 60), ck.delivery.state()
    time.sleep(2)
    x0, y0, _ = robot.pose
    ck.handle("someone else", P.DeliveryStopMsg(t="delivery_stop"))
    assert wait(lambda: ck.delivery.live is None, 15)
    assert ck.delivery_store.runs()[0].outcome == "stopped"
    # it comes to rest where it was stopped: on a busy machine (Isaac running beside the tests) the simulated robot
    # slowed down late and was still rolling when its pose was first taken (2026-11-17)
    assert wait(lambda: at_rest(robot), 10)
    x, y, _ = robot.pose
    assert math.hypot(x - x0, y - y0) < 1.0  # not on to the meeting room
    time.sleep(1.5)
    assert math.hypot(robot.pose[0] - x, robot.pose[1] - y) < 0.05 and robot.aboard == "cart"


class Mover:
    """A shelf move that is done at once."""
    job = 0

    def wait(self, job, timeout=None):
        return True, None


def test_nobody_presses_received_and_it_goes_back_all_the_same(tmp_path):
    said, moves = [], []

    def move(shelf, place, keep):
        moves.append((shelf, place, keep))
        return CommandResult(ok=True)
    d = dv.Delivery(MockAdapter(), dv.DeliveryStore(tmp_path), move, Mover(), go_home=lambda: CommandResult(ok=True),
                    route_done=lambda timeout: "arrived", halt=lambda: None, say=said.append)
    req = P.DeliveryRequest(shelf="cart", to="desk", wait_s=10, remind_s=4, message="小明，你的包裹到了")
    assert d.start(req, "Cart", "Desk area").ok
    assert wait(lambda: d.live is None, 20)
    done = d.store.runs()[0]
    assert done.outcome == "not_received" and done.received is None
    assert moves == [("cart", "desk", True), ("cart", None, False)]  # there and kept on board, then home
    time.sleep(0.2)
    assert said.count("小明，你的包裹到了") == 3 and said[-1] == dv.SAY["unclaimed"]["en"]  # on arrival, 4 s, 8 s


@pytest.mark.parametrize("rocks,outcome", [(True, "received"), (False, "not_received")])
def test_rocking_the_shelf_is_as_good_as_received_unless_it_is_turned_off(tmp_path, monkeypatch, rocks, outcome):
    monkeypatch.setattr(dv, "SETTLE_S", 0.2)
    robot, back = MockAdapter(), []
    robot.start()

    def move(shelf, place, keep):
        if place is None:
            back.append(time.time())
        return CommandResult(ok=True)
    d = dv.Delivery(robot, dv.DeliveryStore(tmp_path), move, Mover(), go_home=lambda: CommandResult(ok=True),
                    route_done=lambda timeout: "arrived", halt=lambda: None)
    try:
        assert d.start(P.DeliveryRequest(shelf="cart", to="desk", wait_s=10, shake=rocks), "Cart", "Desk area").ok
        assert wait(lambda: d.live is not None and d.live.phase == "waiting", 5) and d.live.shake is rocks
        time.sleep(1.5)
        assert d.taken is None  # standing there is not enough
        robot.rocked_until = time.time() + 5
        assert wait(lambda: d.live is None, 25)
        done = d.store.runs()[0]
        assert done.outcome == outcome and done.received_by is None
        if rocks:
            assert back[0] - done.received >= dv.HANDS_OFF_S - 0.2  # whoever rocked it has let go
            assert wait(lambda: robot.store.viewers["imu"] == 0, 2)
    finally:
        robot.close()
