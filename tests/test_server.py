"""HTTP and WebSocket behaviour with the simulated robot (not started: no threads)."""
import json
import math
import re
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from amr_cockpit import protocol as P
from amr_cockpit import route_runner
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app


def make(tmp_path, token="tok", networks=()):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token=token, allow_networks=list(networks))
    ck = Cockpit(cfg, MockAdapter())
    ck.refresh_map()
    return ck, TestClient(create_app(ck))


def test_login_required_and_works(tmp_path):
    _, c = make(tmp_path)
    assert c.get("/api/session").json() == {"user": None, "accounts": False, "token": True, "fleet_page": False, "name": None}
    assert c.get("/api/robot").status_code == 401
    assert c.get("/stream/front").status_code == 401
    assert c.post("/api/login", json={"password": "nope"}).status_code == 401
    assert c.post("/api/login", json={"password": "tok"}).status_code == 200
    assert c.get("/api/session").json()["user"]["role"] == "admin"
    info = P.RobotInfo.model_validate(c.get("/api/robot").json())
    assert info.adapter == "mock" and "navigation" in info.capabilities.features


def test_allowed_network_skips_login(tmp_path):
    _, c = make(tmp_path, token=None, networks=["0.0.0.0/0"])
    # TestClient's peer is "testclient", not an address, so even 0.0.0.0/0 does not match it
    assert c.get("/api/robot").status_code == 401


def test_a_page_counts_as_watching_the_robot_and_an_events_listener_does_not(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})

    def pages_after_a_moment():
        deadline = time.time() + 2
        while ck.robot.store.viewers["tab"] and time.time() < deadline:
            time.sleep(0.05)
        return ck.robot.store.viewers["tab"]

    with c.websocket_connect("/ws") as ws:
        ws.receive_text()
        assert ck.robot.store.viewers["tab"] == 1 and not ck.robot.store.watched()  # and wakes nothing by itself
    assert pages_after_a_moment() == 0
    with c.websocket_connect("/ws?listen=events") as ws:
        assert json.loads(ws.receive_text())["t"] == "hello"
        assert ck.robot.store.viewers["tab"] == 0
        ws.send_text(json.dumps({"t": "ping", "ts": 1.0}))
        assert json.loads(ws.receive_text())["t"] == "pong"  # and no state messages in between
    assert pages_after_a_moment() == 0


def test_map_and_zones(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    m = P.MapInfo.model_validate(c.get("/api/map").json())
    assert m.map_id == "mock-office" and m.width * m.height > 0
    doc = c.put("/api/zones", json={"zones": [{"id": "z", "x1": 3, "y1": 3, "x2": 2, "y2": 2}]}).json()
    assert doc["rev"] == 1 and doc["zones"][0]["x1"] == 2
    assert ck.current_zones()[0].id == "z"
    assert c.put("/api/zones", json={"zones": [{"id": "", "x1": 0, "y1": 0, "x2": 1, "y2": 1}]}).status_code == 422


def test_websocket_hello_state_and_goal_in_zone(tmp_path):
    ck, c = make(tmp_path)
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws") as ws:
            ws.receive_text()
    c.post("/api/login", json={"password": "tok"})
    ck.zone_store.save("mock-office", [P.Zone(id="z", x1=11, y1=1, x2=14, y2=3)])
    with c.websocket_connect("/ws") as ws:
        hello = P.HelloMsg.model_validate_json(ws.receive_text())
        assert hello.protocol == P.PROTOCOL_VERSION
        P.StateMsg.model_validate_json(ws.receive_text())
        ws.send_text(json.dumps({"t": "take"}))
        ws.send_text(json.dumps({"t": "goto", "id": "printer"}))  # the printer is inside the zone
        while True:
            msg = json.loads(ws.receive_text())
            if msg["t"] == "result":
                break
        assert msg["what"] == "goto" and not msg["ok"] and msg["error"]["note"]["code"] == "goal_in_zone"


def test_the_page_gets_the_robots_remaining_way_and_its_states_go_on_after_one_does_not_fit(tmp_path, capsys):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    status = {"battery": 80, "power": "discharging", "command": "navigate", "manual": False, "shelf": None,
              "errors": [], "remaining": 2.5}  # a ROS 2 robot while Nav2 drives (it sent the page nothing at all)
    ck.robot.store.put("status", status)
    with c.websocket_connect("/ws") as ws:
        ws.receive_text()  # hello
        assert P.StateMsg.model_validate_json(ws.receive_text()).status.remaining == 2.5
        ck.robot.store.put("status", {**status, "power": "flying"})  # a reading the page's model cannot take
        time.sleep(0.35)
        ck.robot.store.put("status", {**status, "battery": 42})
        for _ in range(30):
            msg = json.loads(ws.receive_text())
            if msg["t"] == "state" and (msg["status"] or {}).get("battery") == 42:
                break
        else:
            pytest.fail("no state after the bad reading")
    assert capsys.readouterr().out.count("state for the page failed") == 1  # once, not ten times a second


def test_route_preview_goes_around_a_zone(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    ck.robot.store.put("pose", (1.0, 1.2, 0.0))
    straight = P.RoutePlan.model_validate(c.post("/api/route", json={"x": 3.3, "y": 5.6, "reach": True}).json())
    assert len(straight.points) == 2
    ck.zone_store.save("mock-office", [P.Zone(id="z", x1=1.6, y1=2.6, x2=3.6, y2=3.2)])
    around = P.RoutePlan.model_validate(c.post("/api/route", json={"x": 3.3, "y": 5.6, "reach": True}).json())
    assert len(around.points) > 2 and around.length > straight.length
    assert c.post("/api/route", json={"x": 2.0, "y": 2.9}).status_code == 404  # inside the zone


def test_going_home_follows_a_route_around_zones(tmp_path):
    # 2026-11-08: the robot's own "return home" drove straight into a zone drawn in the cockpit.
    ck, _ = make(tmp_path)
    ck.robot.store.put("pose", (3.0, 2.0, math.pi))
    ck.zone_store.save("mock-office", [P.Zone(id="z", x1=1.7, y1=0.9, x2=2.3, y2=2.4)])
    try:
        assert ck.go_home().ok
        progress = ck.route.progress
        assert progress.kind == "home" and progress.legs >= 2
        legs = [(3.0, 2.0), *progress.corners]
        assert not any(route_runner._hits(a, b, ck.current_zones(), 0.12) for a, b in zip(legs, legs[1:]))
    finally:
        ck.route.cancel()


def test_a_point_the_robot_cannot_reach_is_explained(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    ck.robot.store.put("pose", (1.0, 1.2, 0.0))
    with c.websocket_connect("/ws") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "take"}))
        ws.send_text(json.dumps({"t": "goto_pose", "x": 100.0, "y": 100.0}))
        while True:
            msg = json.loads(ws.receive_text())
            if msg["t"] == "result":
                break
        assert msg["what"] == "goto_pose" and msg["error"]["note"]["code"] == "no_route"
    assert ck.route.progress is None


def test_cross_site_websocket_is_refused(tmp_path):
    _, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws", headers={"origin": "http://evil.example"}) as ws:
            ws.receive_text()


def test_anyone_can_stop_and_motion_waits_for_release(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    with c.websocket_connect("/ws") as owner, c.websocket_connect("/ws") as viewer:
        owner.receive_text()
        viewer.receive_text()
        owner.send_text(json.dumps({"t": "take"}))
        viewer.send_text(json.dumps({"t": "estop"}))  # no control needed

        def until(ws, pred):
            while True:
                m = json.loads(ws.receive_text())
                if pred(m):
                    return m

        state = until(owner, lambda m: m["t"] == "state" and m["estop"] is not None)
        assert state["estop"]["by"] != state["teleop"]["owner"]
        owner.send_text(json.dumps({"t": "goto", "id": "desk"}))
        res = until(owner, lambda m: m["t"] == "result")
        assert not res["ok"] and res["error"]["note"]["code"] == "estop_active"
        viewer.send_text(json.dumps({"t": "estop_release"}))
        until(owner, lambda m: m["t"] == "state" and m["estop"] is None)


def test_patrol_routes_are_stored_and_a_run_needs_control(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    route = {"id": "night", "name": "Night round", "map_id": "mock-office",
             "stops": [{"id": "a", "name": "Desk", "place": "desk", "x": 3.3, "y": 5.6, "yaw": None,
                        "cameras": ["front"], "dwell": 2, "note": "Is the window shut?"}],
             "options": {"trail": True, "people": True, "obstacles": True, "light": True},
             "schedule": {"enabled": True, "times": ["22:00"], "days": [0, 1, 2, 3, 4], "skip": []},
             "trial": {"run": "forged", "at": 0, "geometry": "x"}, "validated": True}
    saved = P.PatrolRoute.model_validate(c.put("/api/patrol/routes/night", json=route).json())
    # the page cannot claim a trial run, and without one the schedule stays off
    assert saved.trial is None and not saved.validated and not saved.schedule.enabled
    assert [r.id for r in map(P.PatrolRoute.model_validate, c.get("/api/patrol/routes").json())] == ["night"]
    assert c.put("/api/patrol/routes/other", json=route).status_code == 422
    with c.websocket_connect("/ws") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "patrol_start", "route": "night"}))  # watching only: refused
        while True:
            msg = json.loads(ws.receive_text())
            if msg["t"] == "result":
                break
        assert msg["what"] == "patrol_start" and msg["error"]["note"]["code"] == "not_owner"
    assert c.delete("/api/patrol/routes/night").json() == {"ok": True}
    assert c.get("/api/patrol/routes").json() == []


@pytest.mark.slow
def test_a_patrol_with_the_simulated_robot(tmp_path):
    """End to end: two saved places, photos at each, back on the dock."""
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok")
    robot = MockAdapter()
    ck = Cockpit(cfg, robot)
    ck.start()
    try:
        deadline = time.time() + 5
        while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
            time.sleep(0.1)
        stops = [P.PatrolStop(id="a", name="Desk", place="desk", x=3.3, y=5.6, dwell=0.5),
                 P.PatrolStop(id="b", name="Middle", x=3.0, y=2.5, yaw=0.0, dwell=0.5)]
        ck.save_patrol_route(P.PatrolRoute(id="r", name="Round", map_id="mock-office", stops=stops))
        app = create_app(ck)
        c = TestClient(app)  # a page, signed in from elsewhere
        c.post("/api/login", json={"password": "tok"})
        agent = TestClient(app, client=("127.0.0.1", 50000))  # on an agent host
        with agent.websocket_connect("/ws?listen=events") as ws:  # events only: not a page watching the robot
            assert json.loads(ws.receive_text())["t"] == "hello"
            assert robot.store.viewers["tab"] == 0
            assert ck.start_patrol("r").ok
            events, raw, deadline = [], None, time.time() + 120
            while time.time() < deadline:
                msg = json.loads(ws.receive_text())
                assert msg["t"] == "patrol_event", msg["t"]
                e = P.PatrolEventMsg.model_validate(msg)
                events.append(e.event)
                if e.event == "photo" and raw is None:
                    raw = agent.get(f"/api/patrol/runs/{e.run}/photos/{e.photo}?raw=1")
                    assert c.get(f"/api/patrol/runs/{e.run}/photos/{e.photo}?raw=1").status_code == 403
                    assert c.get(f"/api/patrol/runs/{e.run}/photos/{e.photo}").status_code == 200  # masked
                if e.event == "ended":
                    break
            assert events[0] == "started" and events[-1] == "ended" and events.count("photo") == 2
            assert raw.status_code == 200 and raw.headers["content-type"] == "image/jpeg"
            run = ck.patrol_store.runs()[0]
            assert run.outcome == "completed", run
            assert all(s.photos for s in run.stops) and run.docked and run.distance > 3
            assert ck.route_view(ck.patrol_store.route("r")).validated  # the full run was the trial

            rev = ck.records_rev
            verdict = {"target": "a", "verdict": "abnormal", "severity": "high", "note": "a box on the desk", "by": "vlm"}
            assert c.post(f"/api/patrol/runs/{run.id}/annotations", json=verdict).status_code == 403
            post = lambda body: agent.post(f"/api/patrol/runs/{run.id}/annotations", json=body).status_code  # noqa: E731
            assert post(verdict) == 200
            assert post(verdict | {"target": "zz"}) == 404 and post(verdict | {"verdict": "maybe"}) == 422
            msg = json.loads(ws.receive_text())
            assert msg["event"] == "annotated" and msg["annotation"]["kind"] == "stop"
        got = c.get(f"/api/patrol/runs/{run.id}").json()["annotations"]
        assert [(a["target"], a["verdict"], a["severity"]) for a in got] == [("a", "abnormal", "high")]
        assert ck.records_rev == rev + 1
        unclear = {"target": "b", "verdict": "unclear", "severity": "low", "note": "too dark", "by": "vlm"}
        assert agent.post(f"/api/patrol/runs/{run.id}/annotations", json=unclear).status_code == 200
        assert ck._latest_verdicts(run.id) == {"a": "abnormal", "b": "unclear"}
        assert [a.severity for a in ck.patrol_store.annotations(run.id) if a.target == "b"] == [None]
        assert agent.get(f"/api/patrol/runs/{run.id}/photos/nothing.jpg?raw=1").status_code == 404
    finally:
        ck.patrol.abort("estop_active")
        robot.cancel()


def test_what_keeps_a_scheduled_patrol_waiting(tmp_path):
    ck, _ = make(tmp_path)
    status = {"battery": 80, "power": "charging", "command": None, "manual": False, "shelf": None, "errors": []}
    ck.robot.store.put("status", status)
    ck.teleop.drove_at = time.time() - 120
    assert ck.departure_blocker() is None
    ck.teleop.drove_at = time.time() - 10
    assert ck.departure_blocker() == ("someone_driving", False)
    ck.teleop.drove_at = time.time() - 120
    ck.robot.store.put("status", {**status, "battery": 25})
    assert ck.departure_blocker() == ("battery_low", True)  # waits for charging
    ck.robot.store.put("status", {**status, "shelf": "S01"})
    assert ck.departure_blocker() == ("carrying_shelf", False)


def test_look_points_show_while_they_fit_the_route_and_the_page_cannot_overwrite_them(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    stop = P.PatrolStop(id="s1", name="Desk", x=3.3, y=5.6)
    route = P.PatrolRoute(id="r1", name="R", map_id=ck.map_id, stops=[stop])
    plan = P.PatrolLookPlan(points=[P.PatrolLookPoint(x=2, y=3, yaws=[0.0], leg=0, gain=12)], run="x",
                            geometry=ck.fingerprint(route), at=1, before=0.7, expected=0.9)
    ck.patrol_store.save_route(route.model_copy(update={"look": plan}))
    got = c.get("/api/patrol/routes").json()[0]
    assert got["look"]["points"][0]["gain"] == 12
    edited = {**got, "name": "Renamed", "look": None}  # the page sends what it has; look points are the server's
    assert c.put("/api/patrol/routes/r1", json=edited).json()["look"]["expected"] == 0.9
    moved = {**edited, "stops": [{**got["stops"][0], "x": 4.0}]}  # a stop moved: the look points no longer fit
    assert c.put("/api/patrol/routes/r1", json=moved).json()["look"] is None
    assert c.post("/api/patrol/routes/r1/look").status_code == 409  # no completed run with coverage to work from
    assert c.get("/api/patrol/runs/nope/coverage").status_code == 404


def test_a_change_in_the_way_that_alerted_at_once_still_gets_its_closer_look(tmp_path, monkeypatch):
    """In the simulator (2026-11-09) a pallet in the way went out while driving and alerted at once, before any
    verdict; the agent's verdict then counted as the same alert again, so the robot never stopped for it."""
    ck, _ = make(tmp_path)
    events = [e.model_copy(update={"live": True, "reaction": "look_closer"}) if e.id == "new_object" else e
              for e in ck.patrol_settings.events()]
    ck.patrol_settings.update(P.PatrolSettingsUpdate(events=events))
    change = P.PatrolChange(id="l1", kind="new", x=1.0, y=2.0, size=1.0, in_way=True, judged=True, live=True)
    run = P.PatrolRun(id="20261109-231805", route="r1", name="R", trial=False, trigger="manual", started=1,
                      outcome="running")
    ck.patrol.run, ck.patrol.live_changes = run, [change]
    ck.patrol.live = P.PatrolLive(run=run.id, route="r1", name="R", trial=False, trigger="manual", started=1,
                                  phase="driving", index=0, stops=[])
    looks = []
    monkeypatch.setattr(ck.patrol, "look", lambda event, target, x, y: looks.append((event, target, x, y)) or True)
    ck.alerts.change(run, change, True)  # what the fast layer does with a change in the way
    verdict = P.PatrolAnnotation(target="l1", verdict="abnormal", severity="high", event="new_object", kind="change",
                                 at=2)
    ck._react(run, verdict)
    assert looks == [("new_object", "l1", 1.0, 2.0)]
    ck._react(run, verdict)  # the same verdict again: the run itself takes a look once per event and spot
    assert len(looks) == 2


def test_a_stop_that_was_not_reached_is_never_all_well(tmp_path):
    ck, _ = make(tmp_path, networks=["127.0.0.0/8"])
    stop = {"x": 1.0, "y": 2.0, "note": "anybody there?", "photos": ["01-ahead-front.jpg"]}
    run = P.PatrolRun.model_validate({"id": "20261109-220000", "route": "r1", "name": "R", "trial": False, "trigger": "schedule", "started": 1,
                                      "ended": 2, "outcome": "incomplete", "stops": [
                                          stop | {"id": "a", "name": "A", "state": "skipped"}, stop | {"id": "b", "name": "B", "state": "reached"}]})
    ck.patrol_store.save_run(run)
    agent = TestClient(create_app(ck), client=("127.0.0.1", 50000))
    post = lambda t, v: agent.post(f"/api/patrol/runs/{run.id}/annotations", json={"target": t, "verdict": v, "note": "nobody there"}).json()  # noqa: E731
    assert (post("a", "normal")["verdict"], post("a", "normal")["note"]) == ("unclear", "")
    assert post("b", "normal")["verdict"] == "normal"
    assert post("a", "abnormal")["note"] == "nobody there"  # what shut the way may be news


def test_a_change_can_be_judged_by_an_agent_and_marked_normal(tmp_path):
    ck, c = make(tmp_path, networks=["127.0.0.0/8"])  # like a real setup: the agent runs on this machine
    c.post("/api/login", json={"password": "tok"})
    change = P.PatrolChange(id="c1", kind="new", x=1.0, y=2.0, size=0.3, in_way=True, judged=True)
    run = P.PatrolRun(id="20261109-220000", route="r1", name="R", trial=False, trigger="schedule", started=1,
                      ended=2, outcome="completed", compared=2, changes=[change])
    ck.patrol_store.save_run(run)
    ck.patrol_store.save_change_cells(run.id, {"c1": [[20, 40], [21, 40]]})
    agent = TestClient(create_app(ck), client=("127.0.0.1", 50000))
    got = agent.post(f"/api/patrol/runs/{run.id}/annotations", json={"target": "c1", "verdict": "abnormal",
                                                                     "severity": "medium", "event": "new_object"})
    assert got.status_code == 200 and got.json()["kind"] == "change"
    assert ck._verdicts_in(run.id)  # the stops took no photos and the one change handed out has its verdict
    marked = c.post(f"/api/patrol/runs/{run.id}/changes/c1/normal").json()
    assert marked["changes"][0]["normal"]
    assert ck.patrol_store.accepted("r1")["new"] == {(20, 40), (21, 40)}
    assert c.post(f"/api/patrol/runs/{run.id}/changes/nope/normal").status_code == 404


def test_comparison_settings_are_kept_when_a_page_sends_none(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    s = c.get("/api/patrol/settings").json()
    # comparing looks starts on trial, comparing while driving off, and a change is told when seen twice
    assert s["compare"] == {"min_size": 0.15, "judged": 10, "looks": False, "live": False, "persist": True}
    body = {"events": s["events"], "compare": {"min_size": 0.3, "judged": 4, "looks": True, "live": True, "persist": False}}
    assert c.put("/api/patrol/settings", json=body).json()["compare"] == body["compare"]
    assert c.put("/api/patrol/settings", json={"events": s["events"]}).json()["compare"]["judged"] == 4
    assert c.put("/api/patrol/settings", json={**body, "compare": {"min_size": 9, "judged": 4}}).status_code == 422


def test_a_camera_stream_sends_each_frame_the_moment_it_arrives_with_its_length_and_when_it_was_taken(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    first = b"\xff\xd8one\r\n\r\nstill the same image\xff\xd9"
    put_at = time.time()
    ck.robot.store.put("front", first, taken=put_at - 0.2)
    with c.stream("GET", "/stream/front") as r:
        chunks, buf = r.iter_bytes(), b""
        while first not in buf:
            buf += next(chunks)
        head = buf[:buf.index(first)].decode()
        assert f"Content-Length: {len(first)}\r\n" in head
        taken = float(re.search(r"X-Taken: ([\d.]+)", head).group(1))
        # the state messages' clock, less how old the frame was when it was stored (not how long the stream took)
        assert abs(taken - (put_at - 0.2)) < 0.05
        second = b"\xff\xd8two\xff\xd9"
        threading.Timer(0.05, ck.robot.store.put, ("front", second)).start()
        t0 = time.time()
        while second not in buf:
            buf += next(chunks)
        assert time.time() - t0 < 0.5  # sent when it came, not at the next check a second later
    assert ck.robot.store.viewers["front"] == 0


def test_the_page_reads_frames_as_plain_bytes_which_every_browser_streams(tmp_path):
    # WebKit (every browser on an iPhone) cancels a multipart/x-mixed-replace fetch: the page gets the same parts
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    jpg = b"\xff\xd8frame\xff\xd9"
    ck.robot.store.put("front", jpg, taken=time.time())
    with c.stream("GET", "/stream/front/frames") as r:
        assert r.headers["content-type"] == "application/octet-stream"
        chunks, buf = r.iter_bytes(), b""
        while jpg not in buf:
            buf += next(chunks)
        assert f"Content-Length: {len(jpg)}\r\n".encode() in buf and b"X-Taken: " in buf
    with c.stream("GET", "/stream/front") as r:
        assert r.headers["content-type"].startswith("multipart/x-mixed-replace")  # for an <img> or a player
    assert c.get("/stream/nothing/frames").status_code == 404
    c.cookies.clear()
    assert c.get("/stream/front/frames").status_code == 401


def test_a_paced_stream_sends_no_more_than_got_through_and_the_page_says_which(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    stop = threading.Event()

    def camera():
        k = 0
        while not stop.is_set():
            k += 1
            ck.robot.store.put("front", b"\xff\xd8" + f"frame {k}".encode() + b"\xff\xd9", taken=time.time())
            time.sleep(0.02)
    threading.Thread(target=camera, daemon=True).start()
    try:
        with c.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws, \
                c.stream("GET", "/stream/front/frames?pace=s1") as r:
            ws.receive_json()  # hello
            chunks, buf = r.iter_bytes(), b""
            while buf.count(b"X-Frame: ") < 2:
                buf += next(chunks)
            time.sleep(0.4)  # fifty frames came meanwhile: none of them sent
            assert ck.paces._by_id["s1"].sent == 2 and re.findall(rb"X-Frame: (\d+)", buf) == [b"1", b"2"]
            ws.send_json({"t": "frames_seen", "stream": "s1", "n": 2})
            while buf.count(b"X-Frame: ") < 4:
                buf += next(chunks)
            assert re.findall(rb"X-Frame: (\d+)", buf)[2:4] == [b"3", b"4"]
            last = re.findall(rb"frame (\d+)", buf)
            assert int(last[2]) > int(last[1]) + 10  # the newest went, not the ones that waited
    finally:
        stop.set()
    assert "s1" not in ck.paces._by_id


def test_a_patrol_that_finds_the_back_light_on_for_reversing_puts_it_back_off_at_the_end(tmp_path):
    ck, c = make(tmp_path)
    ck.reversing_light.tick(True, 100.0)
    assert ck.lights.back == 255 and ck.robot.light["back"] == 255
    assert ck._light("back", 200) == 0  # what the patrol goes back to
    ck.reversing_light.tick(False, 200.0)
    assert ck.lights.back == 200  # the patrol's light now: not turned off under it
    c.post("/api/login", json={"password": "tok"})
    with c.websocket_connect("/ws") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "take"}))
        ws.send_text(json.dumps({"t": "lights", "which": "back", "intensity": 0}))
        deadline = time.time() + 2
        while ck.lights.back != 0 and time.time() < deadline:
            time.sleep(0.02)
    assert ck.lights.back == 0


def test_behind_a_proxy_on_this_machine_the_address_it_forwards_for_counts(tmp_path):
    ck, _ = make(tmp_path, networks=["127.0.0.0/8"])
    app = create_app(ck)
    local = TestClient(app, client=("127.0.0.1", 50000))  # tailscale serve passes requests on from here
    assert local.get("/api/robot").status_code == 200
    tailnet = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"}
    assert local.get("/api/robot", headers=tailnet).status_code == 401  # judged as that address: not trusted here
    far = TestClient(app, client=("203.0.113.7", 50000))
    assert far.get("/api/robot", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 401  # nobody else can
    login = local.post("/api/login", json={"password": "tok"}, headers=tailnet)
    assert login.status_code == 200 and "secure" in login.headers["set-cookie"].lower()  # the page was on https
    signed_in = {**tailnet, "Cookie": login.headers["set-cookie"].split(";")[0]}  # as the browser sends it on https
    assert local.get("/api/patrol/settings", headers=signed_in).status_code == 200
    raw = local.get("/api/patrol/runs/r/photos/p.jpg?raw=1", headers=signed_in)
    assert raw.status_code == 403  # unmasked frames stay with agents on this machine
    page = {**signed_in, "Origin": "https://cockpit.example.ts.net", "X-Forwarded-Host": "cockpit.example.ts.net"}
    with local.websocket_connect("/ws", headers=page) as ws:
        assert json.loads(ws.receive_text())["t"] == "hello"


def test_a_stream_whose_loop_closed_does_not_stop_the_camera(tmp_path):
    import asyncio
    from amr_cockpit.adapters.base import StreamStore
    store = StreamStore()
    loop = asyncio.new_event_loop()
    store.waiter("front", loop, asyncio.Event())
    loop.close()
    store.put("front", b"jpg")  # the camera thread goes on
    store.put("front", b"jpg2")
    assert store.get("front")[1] == b"jpg2" and store._waiting["front"] == []


@pytest.mark.slow
def test_a_patrol_that_loses_the_robot_mid_way_ends_and_the_robot_left_standing_is_sent_home(tmp_path, monkeypatch):
    """2026-11-25 22:02, end to end with the simulated robot: after the first stop the robot stops answering
    commands. The patrol ends by itself (it had stayed "running" all night); the robot stands off its dock with
    nothing driving it; once it answers again the watch sends it home, and says so."""
    from amr_cockpit import route_runner
    monkeypatch.setattr(route_runner, "ASK_WAIT_S", 0.05)
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok")
    robot = MockAdapter()
    ck = Cockpit(cfg, robot)
    told = []
    ck.autohome.tell = lambda kind, **what: told.append((kind, what.get("why")))
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    stops = [P.PatrolStop(id="a", name="Desk", place="desk", x=3.3, y=5.6, dwell=4.0),  # the link goes as it stands here
             P.PatrolStop(id="b", name="Middle", x=3.0, y=2.5, yaw=0.0, dwell=0.2)]
    ck.save_patrol_route(P.PatrolRoute(id="r", name="Round", map_id="mock-office", stops=stops))
    assert ck.start_patrol("r").ok
    deadline = time.time() + 90
    while time.time() < deadline and not (ck.patrol.live is not None and ck.patrol.live.phase == "at_stop"):
        time.sleep(0.05)
    answers = {name: getattr(robot, name) for name in ("move_to_pose", "move_to_location", "return_home")}

    def no_answer(*a, **k):
        raise TimeoutError("Deadline Exceeded")
    for name in answers:
        setattr(robot, name, no_answer)
    deadline = time.time() + 60
    while time.time() < deadline and ck.patrol.live is not None:
        time.sleep(0.1)
    run = ck.patrol_store.runs()[0]
    assert ck.patrol.live is None and run.outcome == "incomplete" and not run.docked, run
    assert run.stops[1].reason.code == "robot_unreachable"
    for name, answer in answers.items():  # the link is back; nothing has the robot, and it stands where it was
        setattr(robot, name, answer)
    ck.autohome.away_sec = 2.0  # ten minutes, in the cockpit as it runs
    deadline = time.time() + 120
    while time.time() < deadline and robot.get("status")[1]["power"] not in ("charging", "full"):
        ck.autohome.check()
        time.sleep(0.5)
    assert robot.get("status")[1]["power"] in ("charging", "full")
    assert told == [("going_home", "idle")]


def test_with_no_way_home_on_the_map_the_robot_s_own_return_home_takes_it(tmp_path, monkeypatch):
    # 2026-12-02: the robot said it stood where no route home was found, and for three hours nothing was asked of it
    from amr_cockpit import server as server_mod
    monkeypatch.setattr(server_mod, "OWN_HOME_SHOWS_S", 0.0)
    ck, _ = make(tmp_path)
    ck.robot.store.put("pose", (3.0, 2.0, math.pi))
    ck.plan = lambda *a, **k: None
    asked = []
    ck.robot.return_home = lambda: asked.append("home") or server_mod.CommandResult(ok=True)
    assert ck.go_home().ok and asked == ["home"] and ck.route.progress is None
    ck.robot.store.put("status", {"battery": 80, "power": "charging", "command": None, "errors": []})
    assert ck._route_done(5.0) == "arrived"
    assert ck.go_home().ok
    ck.robot.store.put("status", {"battery": 80, "power": "discharging", "command": None, "errors": []})
    assert ck._route_done(5.0) == "failed"  # its command over and not on the dock


def test_a_zone_kept_out_of_after_hours_holds_only_then_and_leaves_the_trial_alone(tmp_path, monkeypatch):
    # 2026-12-02: the 22:00 patrol kept giving the small meeting room up at its glass door, half shut at night
    from amr_cockpit import server as server_mod
    ck, c = make(tmp_path)
    night = [False]
    monkeypatch.setattr(server_mod, "in_hours", lambda *a: night[0])
    route = P.PatrolRoute(id="r", name="r", map_id="mock-office", stops=[P.PatrolStop(id="s", name="s", x=3.3, y=5.6)])
    before = ck.fingerprint(route)
    ck.zone_store.save("mock-office", [P.KeepOut(id="room", x1=3.0, y1=5.0, x2=4.0, y2=6.0, after_hours=True)])
    assert ck.fingerprint(route) == before  # the daytime trial still holds
    assert ck.current_zones() == []
    assert ck.go(3.3, 5.6, route_runner.Finish(kind="point"), "").detail != "goal_after_hours"
    ck.route.cancel()
    night[0] = True
    assert [z.id for z in ck.current_zones()] == ["room"]
    assert ck.go(3.3, 5.6, route_runner.Finish(kind="point"), "").detail == "goal_after_hours"
    c.post("/api/login", json={"password": "tok"})
    night[0] = False
    assert [z["id"] for z in c.get("/api/zones").json()["zones"]] == ["room"]  # the page edits it in the day too


def test_sentry_points_keep_from_the_walls_as_far_as_its_settings_say(tmp_path):
    # 2026-12-02: a point 0.35 m from a desk was given up on 72 times, the robot saying the road was too narrow
    ck, _ = make(tmp_path)
    near = ck._sentry_points(1.5, 0.2)
    far = ck._sentry_points(1.5, 0.6)
    assert not isinstance(near, str) and not isinstance(far, str)
    assert 0 < len(far[1]) < len(near[1])
    assert all(float(np.hypot(ck.walls[:, 0] - x, ck.walls[:, 1] - y).min()) >= 0.6 for x, y in far[1])


def test_evidence_photos_are_listed_newest_first_and_only_their_pictures_are_served(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"password": "tok"})
    old, new = tmp_path / "photos" / "20261110-163859", tmp_path / "photos" / "20261202-160358"
    for folder in (old, new):
        folder.mkdir(parents=True)
        (folder / "back.jpg").write_bytes(b"back")
        (folder / "front.jpg").write_bytes(b"front")
    (old / "info.json").write_text(json.dumps({"time": "2026-11-10 16:38:59", "map_pose": [0.4, 0.3, 0.0],
                                               "status": {"battery": 94}}))  # before photos said their map
    (new / "info.json").write_text(json.dumps({"time": "2026-12-02 16:03:58", "map_id": "mock-office",
                                               "map_pose": [2.0, 1.5, 1.0], "status": {"battery": 81}}))
    (tmp_path / "photos" / "notes").mkdir()  # not a photo
    got = P.EvidencePhotos.model_validate(c.get("/api/photos").json()).photos
    assert [p.id for p in got] == [new.name, old.name]
    assert got[0].cameras == ["front", "back"] and (got[0].x, got[0].y, got[0].battery) == (2.0, 1.5, 81)
    assert got[0].map_id == "mock-office" and got[1].map_id is None
    assert c.get(f"/api/photos/{new.name}/front.jpg").content == b"front"
    for wrong in (f"/api/photos/{new.name}/info.json", f"/api/photos/{new.name}/side.jpg", "/api/photos/notes/front.jpg",
                  f"/api/photos/{new.name}/..%2Finfo.jpg"):
        assert c.get(wrong).status_code == 404, wrong


def test_a_photo_says_which_map_its_place_is_on(tmp_path):
    class Robot:
        name = "R"
        cameras = [type("Cam", (), {"id": "front"})()]

        def get(self, what):
            return 0.0, {"front": b"jpg", "pose": [1.0, 2.0, 0.0], "status": {"battery": 50}, "detection": []}[what]

        def fresh(self, camera):
            return self.get(camera)

    from amr_cockpit import photos
    path, saved = photos.take(Robot(), tmp_path, "map-1")
    assert saved == ["front"]
    got = photos.listing(tmp_path)[0]
    assert f"photos/{got.id}" == path and (got.map_id, got.x, got.y, got.battery) == ("map-1", 1.0, 2.0, 50)


def test_the_last_picture_of_a_resting_camera_is_there_with_its_time_and_wakes_nothing(tmp_path):
    ck, c = make(tmp_path)
    assert c.get("/stream/front/still").status_code == 401
    c.post("/api/login", json={"password": "tok"})
    ck.robot.store.drop("front")
    ck.robot.store._kept.clear()
    assert c.get("/stream/front/still").status_code == 404 and c.get("/stream/nose/still").status_code == 404
    ck.robot.store.put("front", b"\xff\xd8last")
    ck.robot.store.drop("front")
    got = c.get("/stream/front/still")
    assert got.content == b"\xff\xd8last" and abs(float(got.headers["x-taken"]) - time.time()) < 5
    assert not ck.robot.store.watched()


def test_a_robot_left_standing_may_rest_its_sensors_until_somebody_uses_it(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    now = time.time()

    def stands(s=61):
        ck._used_at = ck.teleop.drove_at = now - s
    ck.robot.store.put("status", {"battery": 80, "power": "discharging", "command": None, "errors": []})
    assert ck.robot.left_alone == ck._idle and not ck._idle()  # just started
    stands()
    assert ck._idle()
    ck.teleop.take("page")
    assert not ck._idle()  # somebody is about to drive
    stands()
    assert ck._idle()  # a page left open with the controls
    ck.teleop.set_keys("page", {"up": True})
    assert not ck._idle()
    stands()
    ck.teleop.steering = {"fn": None}
    assert not ck._idle()
    ck.teleop.steering = None
    assert not ck._idle()  # nor right after it
    stands()
    ck.cute.settings = ck.cute.settings.model_copy(update={"enabled": True})  # it looks out for somebody calling
    assert not ck._idle()


def test_the_emergency_stop_does_not_wait_behind_a_slow_command(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8"]), MockAdapter())
    slow, done, handle = threading.Event(), [], ck.handle

    def handled(me, msg):
        if msg.t == "lights":
            slow.wait(10)  # the robot does not answer
        if msg.t == "photo":
            time.sleep(1.0)  # the camera gives no picture
        res = handle(me, msg) if msg.t in ("estop", "estop_release") else None
        done.append(msg.t)
        return res

    ck.handle = handled
    with TestClient(create_app(ck), client=("127.0.0.1", 5000)).websocket_connect("/ws") as ws:
        for m in ({"t": "lights", "which": "front", "intensity": 0}, {"t": "take"}, {"t": "estop"}, {"t": "estop_release"}):
            ws.send_text(json.dumps(m))
        end = time.time() + 3
        while "estop" not in done and time.time() < end:
            time.sleep(0.01)
        assert done == ["estop"] and ck.teleop.estop is not None
        slow.set()
        while len(done) < 4 and time.time() < end + 3:
            time.sleep(0.01)
        assert done == ["estop", "lights", "take", "estop_release"]
        ws.send_text(json.dumps({"t": "photo"}))
        ws.send_text(json.dumps({"t": "take"}))
        while len(done) < 6 and time.time() < end + 8:
            time.sleep(0.01)
        assert done[4:] == ["take", "photo"]


def test_the_emergency_stop_latches_first_and_stops_the_rest_whatever_fails(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    stopped = []

    def fails(*a, **k):
        assert ck.teleop.estop is not None  # latched before anything that can fail or wait
        raise RuntimeError("no answer")
    ck.robot.cancel = ck.assistant.stop = ck.follow.stop = fails
    ck.guide.stop = lambda why: stopped.append(why)
    ck.emergency_stop("me")
    assert ck.teleop.estop is not None and stopped == ["estop"]
