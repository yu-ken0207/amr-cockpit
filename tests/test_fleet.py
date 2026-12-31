"""Several robots in one cockpit (fleet.py): tasks to the nearest idle one, the queue, maps set onto one, and the
warning when two stand stuck together."""
import json
import math
import re
import threading
import time

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import access, fleet
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config, RobotEntry, load
from amr_cockpit.server import Cockpit, Shared

DESK = P.FleetGoal(x=3.3, y=5.6, name="Desk area")


@pytest.fixture
def two(tmp_path):
    """Robot a on the usual dock, b on one beside the desks."""
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8"],
                 robots=[RobotEntry("a", "Alpha"), RobotEntry("b", "Bravo", options={"dock": [3.3, 4.6, 1.5708]})])
    shared = Shared(cfg)
    cks = {r.id: Cockpit(c, MockAdapter(**c.adapter_options), shared) for r in cfg.robots
           for c in [fleet.robot_config(cfg, r)]}
    f = fleet.Fleet(cfg, cks, shared)
    f.start()
    until(lambda: all(r.state == "idle" for r in f.state().robots) and all(ck.places for ck in cks.values()), 10)
    yield f
    f.close()


def until(ok, seconds: float):
    end = time.time() + seconds
    while not ok():
        assert time.time() < end, "timed out"
        time.sleep(0.1)


def test_poses_go_between_a_robots_map_and_the_reference_one():
    a = P.FleetAlign(x=10.0, y=-2.0, theta=math.pi / 2)
    assert fleet.to_ref(a, 1.0, 0.0, 0.0) == pytest.approx((10.0, -1.0, math.pi / 2))
    assert fleet.from_ref(a, *fleet.to_ref(a, 3.0, 4.0, 0.5)) == pytest.approx((3.0, 4.0, 0.5))


def test_the_nearest_idle_robot_takes_a_task_and_the_rest_wait(two):
    f = two
    assert [r.data_dir.name for r in (f.cockpits["a"].cfg, f.cockpits["b"].cfg)] == ["a", "b"]  # each its own folder
    first = f.add(P.FleetTaskNew(goal=DESK, then="photo"), "kai")
    assert first.state == "running" and first.robot == "b"  # 1 m away, a is 4
    live = f.cockpits["b"].assistant.live
    assert live.by == "kai" and [s.do for s in live.steps] == ["point", "photo"]  # its own page shows the plan
    assert f.robot("b").state == "task" and f.robot("b").task == first.id
    waits = f.add(P.FleetTaskNew(goal=DESK, robot="b"), "kai")
    assert waits.state == "queued"  # b is busy: it waits for b
    other = f.add(P.FleetTaskNew(goal=P.FleetGoal(x=12.0, y=9.4)), "kai")
    assert other.robot == "a"  # anyone: a is the one left
    assert f.cancel(waits.id) and f.find(waits.id).state == "cancelled"
    assert f.cancel(other.id)
    until(lambda: f.find(other.id).state == "cancelled", 10)  # stopped where it was
    until(lambda: f.find(first.id).state == "done", 40)
    assert f.robot("b").state == "idle"


def test_a_task_with_nobody_idle_waits_and_starts_once_somebody_is(two):
    f = two
    for ck in f.cockpits.values():
        ck.teleop.take("someone")  # somebody drives each
    assert f.robot("a").state == "driven"
    task = f.add(P.FleetTaskNew(goal=DESK), "")
    assert task.state == "queued"
    f.cockpits["a"].teleop.drop("someone")
    f._dispatch()
    assert f.find(task.id).robot == "a"
    f.cancel(task.id)


def test_a_task_taken_off_the_queue_while_its_way_is_planned_does_not_set_off(two):
    f = two
    ck = f.cockpits["b"]
    plan, planning, go_on = ck.plan, threading.Event(), threading.Event()

    def slow(*a, **k):
        planning.set()
        go_on.wait(5)
        return plan(*a, **k)
    ck.plan = slow
    adding = threading.Thread(target=f.add, args=(P.FleetTaskNew(goal=DESK, robot="b"), "kai"))
    adding.start()
    assert planning.wait(10)
    task = f.tasks[-1]
    assert f.cancel(task.id)
    go_on.set()
    adding.join(10)
    time.sleep(1.0)
    assert f.find(task.id).state == "cancelled" and ck.teleop.owner is None
    assert ck.assistant.live is None or ck.assistant.live.state != "running"


def test_two_robots_stuck_together_are_told_once_until_they_part(two, monkeypatch):
    f = two
    told = []
    monkeypatch.setattr(f.cockpits["a"].alerts, "stuck_together", lambda *a: told.append(a))
    where = {"a": (5.0, 5.0, 0.0), "b": (5.8, 5.0, 3.1)}
    monkeypatch.setattr(f, "pose", lambda rid: where[rid])
    monkeypatch.setattr(f, "_going", lambda rid: True)
    f._watch(1000.0)
    f._watch(1000.0 + fleet.STUCK_S - 1)
    assert not f.state().warnings  # not long enough yet
    f._watch(1000.0 + fleet.STUCK_S + 1)
    f._watch(1000.0 + fleet.STUCK_S + 5)
    (w,) = f.state().warnings
    assert w.robots == ("a", "b") and w.distance == 0.8
    assert told == [("Alpha", "Bravo", 0.8, int(fleet.STUCK_S + 1))]  # once
    where["b"] = (8.0, 5.0, 3.1)
    f._watch(1000.0 + fleet.STUCK_S + 6)
    assert not f.state().warnings


def test_the_fleet_page_and_each_robots_own_under_r(two, tmp_path):
    app = fleet.create_fleet_app(two)
    for route in app.routes:  # every request of the fleet's own that changes something has a role
        path = re.sub(r"\{[^}]+\}", "x", getattr(route, "path", ""))
        for method in (getattr(route, "methods", None) or set()) - {"GET", "HEAD", "OPTIONS"}:
            if path not in access.PUBLIC:
                assert access.needed(method, path) != "admin" or path.startswith("/api/fleet/align"), path
    here = TestClient(app, client=("127.0.0.1", 5000))
    state = here.get("/api/fleet").json()
    assert state["reference"] == "a" and [r["name"] for r in state["robots"]] == ["Alpha", "Bravo"]
    assert "Meeting room" in [p["name"] for p in state["places"]]
    r = here.get("/r/b", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/r/b/"
    assert here.get("/r/b/api/robot").json()["name"] == "Bravo"
    with here.websocket_connect("/r/b/ws") as ws:
        hello = json.loads(ws.receive_text())
        assert hello["fleet"] and hello["robot"]["name"] == "Bravo"
    away = TestClient(app, client=("192.0.2.9", 5000))
    assert away.get("/api/fleet").status_code == 401
    assert away.get("/r/b/api/robot").status_code == 401  # each robot's app asks the same sign-in
    assert away.post("/api/login", json={"name": "", "password": "x"}).status_code == 401
    assert here.put("/api/fleet/align/a", json={"x": 1}).status_code == 404  # the reference stays where it is
    assert here.put("/api/fleet/align/b", json={"x": 1, "y": 2, "theta": 0.1}).status_code == 200
    assert fleet.AlignStore(tmp_path).get("b") == P.FleetAlign(x=1, y=2, theta=0.1)
    assert here.post("/api/fleet/tasks", json={"goal": {"x": 1, "y": 1}, "robot": "zz"}).status_code == 404
    assert here.get("/r/b/api/setup").json()["fleet"]
    saving = here.post("/r/b/api/setup/save", json={"adapter": "mock", "name": None, "kachaka_host": None, "ros2": None})
    assert saving.status_code == 409  # a [robot] beside [[robots]] would not start again


def test_robots_in_the_config_file(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text('[[robots]]\nid = "a"\nname = "Alpha"\n\n[[robots]]\nid = "b"\nadapter = "kachaka"\n'
                 'kachaka = { host = "10.0.0.5" }\nrestarts = ["03:00", "03:10"]\n')
    cfg = load(f)
    assert [(r.id, r.name, r.adapter, r.options, r.restarts) for r in cfg.robots] == [
        ("a", "Alpha", "mock", {}, None), ("b", "b", "kachaka", {"host": "10.0.0.5"}, ("03:00", "03:10"))]
    for wrong in ('[robot]\nadapter = "mock"\n[[robots]]\nid = "a"\n', '[[robots]]\nid = "A b"\n',
                  '[[robots]]\nid = "a"\n[[robots]]\nid = "a"\n'):
        f.write_text(wrong)
        with pytest.raises(ValueError):
            load(f)


def test_the_emergency_stop_of_all_stops_each_even_when_one_fails(two, capsys):
    f = two
    task = f.add(P.FleetTaskNew(goal=DESK), "kai")
    web = TestClient(fleet.create_fleet_app(f), client=("127.0.0.1", 5000))
    assert web.post("/api/fleet/estop").json() == {"failed": []}
    assert [r.state for r in f.state().robots] == ["estop", "estop"]
    until(lambda: f.find(task.id).state == "failed", 5)
    f.cockpits["a"].teleop.release_estop()
    f.cockpits["b"].teleop.release_estop()

    def broken(*_):
        raise RuntimeError("no answer")
    f.cockpits["a"].handle = broken
    assert web.post("/api/fleet/estop").json() == {"failed": ["Alpha"]} and f.robot("b").state == "estop"
    assert access.needed("POST", "/api/fleet/estop") == "viewer"
    assert f.robot("a").camera == "front"


def test_who_comes_to_the_fleet_page_by_a_proxy_here_is_not_this_machine(two):
    app = fleet.create_fleet_app(two)
    for path in ("/api/fleet", "/r/a/api/robot"):
        assert TestClient(app, client=("127.0.0.1", 5000)).get(path).status_code == 200
        assert TestClient(app, client=("127.0.0.1", 5000), headers={"x-forwarded-for": "192.0.2.9"}).get(path).status_code == 401
        assert TestClient(app, client=("192.0.2.9", 5000), headers={"cf-ray": "x", "cf-connecting-ip": "127.0.0.1"}).get(path).status_code == 401
