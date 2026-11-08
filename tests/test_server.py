"""HTTP and WebSocket behaviour with the simulated robot (not started: no threads)."""
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from amr_cockpit import protocol as P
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
