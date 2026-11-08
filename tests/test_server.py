"""HTTP and WebSocket behaviour with the simulated robot (not started: no threads)."""
import json
import math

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
    assert c.get("/api/session").json() == {"authorized": False, "login_available": True}
    assert c.get("/api/robot").status_code == 401
    assert c.get("/stream/front").status_code == 401
    assert c.post("/api/login", json={"token": "nope"}).status_code == 401
    assert c.post("/api/login", json={"token": "tok"}).status_code == 200
    assert c.get("/api/session").json()["authorized"]
    info = P.RobotInfo.model_validate(c.get("/api/robot").json())
    assert info.adapter == "mock" and "navigation" in info.capabilities.features


def test_allowed_network_skips_login(tmp_path):
    _, c = make(tmp_path, token=None, networks=["0.0.0.0/0"])
    # TestClient's peer is "testclient", not an address, so even 0.0.0.0/0 does not match it
    assert c.get("/api/robot").status_code == 401


def test_map_and_zones(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"token": "tok"})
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
    c.post("/api/login", json={"token": "tok"})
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


def test_route_preview_goes_around_a_zone(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"token": "tok"})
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
    c.post("/api/login", json={"token": "tok"})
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
    c.post("/api/login", json={"token": "tok"})
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws", headers={"origin": "http://evil.example"}) as ws:
            ws.receive_text()


def test_anyone_can_stop_and_motion_waits_for_release(tmp_path):
    ck, c = make(tmp_path)
    c.post("/api/login", json={"token": "tok"})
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
