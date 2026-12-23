"""Showing someone the way (guide.py) with the simulated robot and someone following it about the simulated office."""
import math
import time

import pytest

from amr_cockpit import guide as gd
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit

DESK = (3.3, 5.6)


def started(tmp_path, **mock):
    robot = MockAdapter(**mock)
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


def phase(ck):
    live = ck.guide.live
    return live.phase if live else None


@pytest.mark.slow
def test_it_leads_waits_when_they_fall_behind_and_goes_home_once_there(tmp_path):
    robot, ck = started(tmp_path, trailer=[2.4, 1.2])  # someone standing in front of the dock
    assert "guide" in ck.robot_info().capabilities.features
    r = ck.handle("me", P.GuideStartMsg(t="guide_start", place="desk", lang="zh-TW"))
    assert r is not None and r.ok, r
    assert wait(lambda: phase(ck) == "leading", 20), ck.guide.state()
    assert not ck.start_patrol("r").ok and ck.departure_blocker() == ("guide_running", False)
    assert ck.handle("me", P.GotoMsg(t="goto", id="printer")).error.note.code == "guide_running"
    time.sleep(4)
    robot.trailing = False  # they stop to look at something
    assert wait(lambda: phase(ck) == "waiting", 25), ck.guide.state()
    person = robot.trailer
    x, y, _ = robot.pose
    assert math.hypot(person.x - x, person.y - y) > ck.guide_store.get().wait_m - 0.3
    time.sleep(1.5)
    x2, y2, _ = robot.pose
    assert math.hypot(x2 - x, y2 - y) < 0.15 and phase(ck) == "waiting"  # it stands and waits
    robot.trailing = True
    assert wait(lambda: phase(ck) == "leading", 20), ck.guide.state()
    assert wait(lambda: ck.guide.live is None, 90), ck.guide.state()
    assert ck.guide.state()[1].reason == "arrived"
    x, y, _ = robot.pose
    assert math.hypot(x - DESK[0], y - DESK[1]) < 0.5
    assert wait(lambda: robot.get("status")[1]["power"] in ("charging", "full"), 90)  # set off from the dock: back


def test_with_nobody_in_front_it_ends_and_goes_back_on_the_dock(tmp_path, monkeypatch):
    monkeypatch.setattr(gd, "ACQUIRE_S", 2.0)
    robot, ck = started(tmp_path, walker=[(9.0, 9.0, 600.0)])  # far away in the meeting room
    assert ck.handle("me", P.GuideStartMsg(t="guide_start", x=4.0, y=2.0, lang="en")).ok
    assert wait(lambda: ck.guide.live is None, 20)
    assert ck.guide.state()[1].reason == "nobody"
    assert wait(lambda: robot.get("status")[1]["power"] in ("charging", "full"), 30)


def test_anyone_may_stop_it_where_it_is(tmp_path):
    robot, ck = started(tmp_path, trailer=[2.4, 1.2])
    ck.guide_store.put(P.GuideSettings(speak=False))
    assert ck.handle("me", P.GuideStartMsg(t="guide_start", place="printer", lang="en")).ok
    assert wait(lambda: phase(ck) == "leading", 20), ck.guide.state()
    time.sleep(2)
    ck.handle("someone else", P.GuideStopMsg(t="guide_stop"))
    assert wait(lambda: ck.guide.live is None, 3)
    assert ck.guide.state()[1].reason == "stopped"
    time.sleep(1.0)
    x, y, _ = robot.pose
    time.sleep(1.0)
    assert math.hypot(robot.pose[0] - x, robot.pose[1] - y) < 0.05 and ck.route.progress is None  # stopped there
