"""Stopped, held or interrupted, the robot itself stands: by where it is, not by what the cockpit says of it. On 2026-12-29 the
assistant said it had stopped and the robot drove 4.6 m on: only the cockpit's route had ended, not the robot's own command."""
import math
import threading
import time

import pytest

from amr_cockpit import protocol as P
from tests.test_assistant import Scripted, plan
from tests.test_modes import cockpit, until


@pytest.fixture
def ck(tmp_path):
    robot, ck = cockpit(tmp_path)
    try:
        ck.teleop.take("p1")
        yield ck
    finally:
        ck.close()


def out(ck):
    """Off the dock, and the place furthest from where it stands."""
    ck.teleop.depart("p1")
    assert until(lambda: not ck._on_dock(), 20)
    time.sleep(1.0)
    x, y, _ = ck.robot.get("pose")[1]
    return max((p for p in ck.places if p.kind != "dock"), key=lambda p: math.hypot(p.x - x, p.y - y)) if hasattr(ck.places[0], "kind") \
        else max(ck.places, key=lambda p: math.hypot(p.x - x, p.y - y))


def stands(ck, secs=2.0):
    time.sleep(0.8)  # braking, and a state read since
    a = ck.robot.get("pose")[1]
    time.sleep(secs)
    b = ck.robot.get("pose")[1]
    return ck.robot.goal is None and math.dist(a[:2], b[:2]) < 0.03


def drives(ck):
    a = ck.robot.get("pose")[1]
    return until(lambda: math.dist(a[:2], ck.robot.get("pose")[1][:2]) > 0.3, 20)


def set_off(ck, steps, *more):
    ck.assistant.models = Scripted([plan(steps), *more])
    ck.assistant.say("p1", "ann", "Go there", "en")
    assert until(lambda: ck.assistant.live.state == "proposed", 10)
    assert ck.handle("p1", P.AssistantStartMsg(t="assistant_start")).ok


def test_told_to_wait_on_the_way_it_stands_and_goes_on_when_told_to(ck):
    to = out(ck)
    set_off(ck, [{"do": "goto", "place": to.id}])
    assert drives(ck)
    ck.assistant.say("p1", "ann", "wait", "en")
    assert until(lambda: ck.assistant.live.phase == "held", 5) and stands(ck)
    ck.assistant.say("p1", "ann", "go on", "en")
    assert drives(ck)
    ck.assistant.stop("cancelled")


def test_told_to_wait_as_it_leaves_the_dock_it_does_not_set_off(ck):
    to = max(ck.places, key=lambda p: math.hypot(p.x, p.y))
    set_off(ck, [{"do": "goto", "place": to.id}])
    assert until(lambda: not ck._on_dock(), 20)
    ck.assistant.say("p1", "ann", "wait", "en")
    assert until(lambda: ck.assistant.live.phase == "held", 5) and stands(ck, 3.0)


def test_told_to_wait_on_the_robots_own_way_home_it_stands(ck, monkeypatch):
    to = out(ck)
    ck.robot.move_to_pose(to.x, to.y, 0.0)
    assert until(lambda: ck.robot.goal is None, 60)
    monkeypatch.setattr(ck, "plan", lambda *a, **k: None)  # no way home on the map: the robot goes by itself
    set_off(ck, [{"do": "home"}])
    assert drives(ck) and ck.route.progress is None
    ck.assistant.say("p1", "ann", "wait", "en")
    assert until(lambda: ck.assistant.live.phase == "held", 5) and stands(ck)


def test_stop_ends_a_capture_where_the_robot_is(ck):
    to = out(ck)
    ck.save_patrol_route(P.PatrolRoute(id="r", name="Round", map_id="mock-office", stops=[
        P.PatrolStop(id="a", name="Far", x=to.x, y=to.y, yaw=0.0, dwell=0.5)]))
    assert ck.start_capture(P.CaptureSettings(route="r", spin_every_m=10.0, spin_speed=0.8)).ok
    assert until(lambda: ck.robot.goal is not None, 40) and drives(ck)
    ck.handle("p1", P.CancelMsg(t="cancel"))
    assert stands(ck)


def test_a_typed_stop_ends_the_task_and_no_model_has_it_set_off_again(ck):
    to = out(ck)
    set_off(ck, [{"do": "goto", "place": to.id}], plan([{"do": "goto", "place": to.id}]))
    assert drives(ck)
    asked = len(ck.assistant.models.asked)
    assert ck.handle("p1", P.AssistantSayMsg(t="assistant_say", text="停", lang="zh-TW")).ok
    assert stands(ck, 4.0) and ck.assistant.live.state == "stopped" and len(ck.assistant.models.asked) == asked
    assert (ck.assistant.live.steps[0].status, ck.assistant.live.steps[0].reason) == ("stopped", "cancelled")  # not "new words came"


def test_with_nothing_to_stop_a_typed_stop_is_a_sentence(ck):
    ck.assistant.models = Scripted([plan([], "Nothing is running.")])
    ck.handle("p1", P.AssistantSayMsg(t="assistant_say", text="stop", lang="en"))
    assert until(lambda: ck.assistant.live is not None and ck.assistant.live.turns[-1].text == "Nothing is running.", 5)


def test_held_back_at_the_corner_of_a_zone_it_tries_once_more_from_there(ck, monkeypatch):
    monkeypatch.setattr("amr_cockpit.route_runner.LATE_CANCEL_S", 0.0)  # its own second try is for another case
    to, got = out(ck), []
    step = P.AssistantStep(do="goto", place=to.id, name=to.name)
    t = threading.Thread(target=lambda: got.append(ck.assistant.do("p1", step, lambda: False, "t")))
    t.start()
    assert drives(ck)
    with ck.teleop.lock:
        ck.teleop.zone_alert, ck.teleop.zone_alert_at = P.Note(code="nav_zone_stop"), time.time()
    ck.robot.cancel()
    time.sleep(1.0)
    with ck.teleop.lock:
        ck.teleop.zone_alert = None
    t.join(90)
    assert got and got[0].result == "ok" and math.dist(ck.robot.get("pose")[1][:2], (to.x, to.y)) < 0.5
