"""Agents that do more than review (docs/patrol.md, Agent API): a closer look asked for while a run drives (stage
B), and steps of their own run through the cockpit (stage C), a person always first."""
import json
import time

import pytest

from fastapi.testclient import TestClient

from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app

WAIT = [{"do": "speak", "text": "hello"}, {"do": "wait", "seconds": 60}]


def until(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def setup(tmp_path, start=False):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8", "192.0.2.0/24"])
    ck = Cockpit(cfg, MockAdapter())
    if start:
        ck.start()
        assert until(lambda: ck.map is not None, 5)
    else:
        ck.refresh_map()
    app = create_app(ck)
    return ck, app, TestClient(app, client=("127.0.0.1", 50000))


def state(ck):
    live = ck.assistant.live
    return (live.state, live.why) if live else None


def test_an_agent_runs_steps_only_while_nobody_else_has_the_robot_and_a_person_takes_over(tmp_path):
    ck, app, agent = setup(tmp_path)
    office = TestClient(app, client=("192.0.2.5", 1))  # may open the page, is not an agent host
    try:
        assert office.post("/api/agent/plan", json={"steps": WAIT}).status_code == 403
        assert agent.post("/api/agent/plan", json={"steps": [{"do": "goto", "place": "kitchen"}]}).json() == {
            "detail": "no place 'kitchen'"}
        assert agent.post("/api/agent/plan", json={"steps": [{"do": "point", "x": 1.0}]}).status_code == 422
        r = agent.post("/api/agent/plan", json={"steps": WAIT, "by": "vlm"})
        assert r.status_code == 200 and r.json()["state"] == "running" and r.json()["by"] == "vlm"
        assert ck.teleop.owner == "agent:vlm"
        assert agent.post("/api/agent/plan", json={"steps": WAIT}).json() == {"detail": "someone has the controls"}
        with TestClient(app, client=("127.0.0.1", 5000)).websocket_connect("/ws") as page:
            page.receive_text()
            page.send_text(json.dumps({"t": "take"}))  # a person comes first
            assert until(lambda: state(ck) == ("stopped", "taken_over"))
            assert ck.teleop.owner not in (None, "agent:vlm")
            assert agent.post("/api/agent/plan", json={"steps": WAIT}).json() == {"detail": "someone has the controls"}
            page.send_text(json.dumps({"t": "drop"}))
            assert until(lambda: ck.teleop.owner is None)
        assert agent.post("/api/agent/plan", json={"steps": WAIT, "by": "vlm"}).status_code == 200
        assert agent.get("/api/agent/plan").json()["state"] == "running"
        agent.delete("/api/agent/plan")
        assert until(lambda: state(ck) == ("stopped", "cancelled"))
        assert until(lambda: ck.teleop.owner is None)  # the plan let the controls go
        ck.emergency_stop("someone")
        assert agent.post("/api/agent/plan", json={"steps": WAIT}).json() == {"detail": "emergency stop"}
    finally:
        ck.close()


def test_an_agent_sends_the_robot_to_a_point_and_back_home(tmp_path):
    ck, _, agent = setup(tmp_path, start=True)
    try:
        steps = [{"do": "point", "x": 3.0, "y": 2.5, "yaw": 0.0}, {"do": "photo"}, {"do": "home"}]
        assert agent.post("/api/agent/plan", json={"steps": steps, "by": "brain"}).status_code == 200
        assert until(lambda: state(ck) is not None and state(ck)[0] != "running", 180), state(ck)
        assert state(ck) == ("done", "")
        assert ck._on_dock()
    finally:
        ck.close()


@pytest.mark.slow
def test_an_agent_asks_a_driving_run_for_a_closer_look(tmp_path):
    ck, _, agent = setup(tmp_path, start=True)
    try:
        stops = [P.PatrolStop(id="a", name="Desk", place="desk", x=3.3, y=5.6, dwell=0.5),
                 P.PatrolStop(id="b", name="Middle", x=3.0, y=2.5, yaw=0.0, dwell=0.5)]
        ck.save_patrol_route(P.PatrolRoute(id="r", name="Round", map_id="mock-office", stops=stops))
        ask = {"target": "a", "yaw": 1.57, "wait_s": 1, "note": "is the door open?", "by": "vlm"}
        assert agent.post("/api/patrol/runs/nothing/looks", json=ask).status_code == 409  # nothing drives
        with agent.websocket_connect("/ws?listen=events") as ws:
            assert json.loads(ws.receive_text())["t"] == "hello"
            assert ck.start_patrol("r").ok
            looked, asked, arrivals, deadline = None, False, [], time.time() + 180
            while time.time() < deadline:
                e = P.PatrolEventMsg.model_validate(json.loads(ws.receive_text()))
                if e.event == "arrived":
                    arrivals.append(e.stop.id)
                if e.event == "arrived" and e.stop.id == "a" and not asked:
                    asked = True
                    post = lambda body: agent.post(f"/api/patrol/runs/{e.run}/looks", json=body)  # noqa: E731
                    assert post(ask).json() == {"ok": True}
                    assert post(ask).status_code == 409  # once a target
                    assert post(ask | {"target": "zz"}).status_code == 404
                if e.event == "looked":
                    looked = e.look
                if e.event == "ended":
                    break
        assert looked is not None and looked.event == "agent:vlm" and looked.target == "a"
        assert looked.yaw == 1.57 and looked.wait_s == 1 and looked.note == "is the door open?"
        assert looked.outcome in ("approached", "turned") and looked.photos
        run = ck.patrol_store.runs()[0]
        assert [lk.event for lk in run.looks] == ["agent:vlm"] and run.outcome == "completed", run
        assert arrivals == ["a", "a", "b"]  # after the look, on to the same stop again
    finally:
        ck.close()
