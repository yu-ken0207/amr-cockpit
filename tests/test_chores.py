"""What the assistant does where the robot stands (chores.py), on the mock robot."""
import math
import threading
import time

import numpy as np

from amr_cockpit import chores, doable
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock_world import Person
from tests.test_fine import ck, do, pose, stand, until  # noqa: F401  the fixture


def test_what_moved_is_told_by_its_direction_and_noise_is_not():
    a = np.linspace(-np.pi, np.pi, 720, endpoint=False)
    walls = np.column_stack((3 * np.cos(a), 3 * np.sin(a)))
    base = chores.spread([chores.by_direction(walls)])
    rng = np.random.default_rng(1)
    assert all(chores.moved(base, chores.by_direction(walls * (1 + rng.normal(0, 0.01, (720, 1))))) is None for _ in range(50))
    there = walls.copy()
    there[(a > 0.5) & (a < 0.7)] *= 0.5  # somebody in front of the wall, to the left
    bearing, dist = chores.moved(base, chores.by_direction(there))
    assert 0.45 < bearing < 0.75 and 1.4 < dist < 1.6
    edge = walls.copy()
    edge[(a > 1.0) & (a < 1.1)] *= 0.4  # read now and then, as an edge or a pane of glass is
    flickers = chores.spread([chores.by_direction(walls), chores.by_direction(edge)])
    assert chores.moved(base, chores.by_direction(edge)) and not chores.moved(flickers, chores.by_direction(edge))
    assert not chores.moved(flickers, chores.by_direction(walls)) and chores.moved(flickers, chores.by_direction(there))


def test_it_sees_somebody_come_by_and_says_when_nothing_moves(ck):
    stand(ck, 3.0, 2.2, 0.0)
    r = do(ck, do="watch", seconds=3)
    assert r.result == "ok" and "nothing moved" in r.note, r
    threading.Timer(2.0, lambda: ck.robot.people.append(Person(4.6, 2.6))).start()
    t0 = time.monotonic()
    r = do(ck, do="watch", seconds=20)
    assert "moved" in r.note and r.photo and time.monotonic() - t0 < 10, r


def test_the_spot_is_kept_as_a_place_once(ck):
    stand(ck, 3.0, 2.2, 0.0)
    assert do(ck, do="save_place", text="Tea room").reason == "not_allowed"  # places are an admin's, however they are saved
    ck.admins.add("p1")
    assert do(ck, do="save_place", text="Tea room").result == "ok"
    p = next(p for p in ck.places if p.name == "Tea room")
    assert abs(p.x - 3.0) < 0.1
    assert do(ck, do="save_place", text="tea room").reason == "name_taken"


def test_an_incident_written_down_has_its_photo(ck):
    assert until(lambda: ck.robot.get("front")[1])
    r = do(ck, do="incident", text="Water on the floor")
    assert r.result == "ok"
    inc = ck.incidents.store.all()[0]
    assert (inc.kind, inc.source, inc.title) == ("reported", "assistant", "Water on the floor") and ck._incident_photo(inc)


def test_it_checks_itself(ck):
    r = do(ck, do="check_self")
    assert r.result == "ok" and "battery" in r.note and "notification" in r.note and "lidar" not in r.note, r


def test_a_shelf_it_carries_is_set_down_where_it_stands(ck):
    assert do(ck, do="put_down").reason == "not_supported"
    stand(ck, 4.0, 2.4, 0.0)
    ck.shelves = {s.id: s for s in ck.robot.shelves()}
    ck.robot.aboard = next(iter(ck.shelves))
    assert until(lambda: ck.robot.get("status")[1].get("shelf"))
    r = do(ck, do="put_down")
    assert r.result == "ok" and ck.robot.aboard is None and pose(ck)[0] > 4.3, r


def test_the_way_passes_the_places_asked_for(ck):
    seen = []
    go = ck.go
    ck.go = lambda *a, **kw: seen.append(kw.get("via")) or go(*a, **kw)
    ck.places  # noqa: B018
    stop = lambda: bool(seen)  # noqa: E731
    r = ck.doer("p1", P.AssistantStep(do="goto", place="printer", via=["desk"]), stop, "t")
    desk = next(p for p in ck.places if p.id == "desk")
    assert seen == [[(desk.x, desk.y)]] and r.result == "stopped"


def test_volume(ck):
    assert do(ck, do="volume", level=6).result == "ok" and ck.robot.volume() == 6


def test_sent_to_a_place_with_a_shelf_on_it_it_goes_up_to_the_shelf(ck, monkeypatch):
    stand(ck, 3.0, 2.2, 0.0)
    ck.shelves = {s.id: s for s in ck.robot.shelves()}
    home = next(p for p in ck.robot_places if p.id == next(iter(ck.shelves.values())).home)
    plan = ck.plan
    monkeypatch.setattr(ck, "plan", lambda x, y, **kw: None if math.dist((x, y), (home.x, home.y)) < 0.5 else plan(x, y, **kw))
    assert doable.cannot(ck, [P.AssistantStep(do="goto", place=home.id)]) is None
    r = do(ck, do="goto", place=home.id)
    x, y, yaw = pose(ck)
    assert r.result == "ok" and "shelf" in r.note and 0.7 < math.dist((x, y), (home.x, home.y)) < 1.4, r
    assert abs(math.remainder(math.atan2(home.y - y, home.x - x) - yaw, 2 * math.pi)) < 0.2
    ck.shelves = {}
    assert doable.cannot(ck, [P.AssistantStep(do="goto", place=home.id)]).why == "unreachable"
