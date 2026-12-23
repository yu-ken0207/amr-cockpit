"""The example agents in examples/: the patrol reviewer against the simulated robot, with a judge that answers as told,
and the command-line steps of agent_plan.py."""
import importlib.util
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_agent_plan_reads_steps_from_the_command_line():
    step = load("agent_plan").step
    assert step("goto:printer") == {"do": "goto", "place": "printer"}
    assert step("point:3,2.5") == {"do": "point", "x": 3.0, "y": 2.5}
    assert step("point:3,2.5,1.57") == {"do": "point", "x": 3.0, "y": 2.5, "yaw": 1.57}
    assert step("speak:Back soon") == {"do": "speak", "text": "Back soon"}
    assert [step(s) for s in ("home", "photo", "wait:10", "patrol:night")] == [
        {"do": "home"}, {"do": "photo"}, {"do": "wait", "seconds": 10.0}, {"do": "patrol", "route": "night"}]
    for bad in ("goto", "point:3", "fly:here", "wait:"):
        with pytest.raises(ValueError):
            step(bad)


def test_a_reply_becomes_a_verdict_the_cockpit_takes():
    r = load("patrol_reviewer")
    events = [{"id": "door_open", "look_for": "a door left open"}]
    assert r.verdict_of({"verdict": "abnormal", "event": "door_open", "severity": "high", "note": "open"}, events, "a",
                        "m") == {"target": "a", "verdict": "abnormal", "severity": "high", "event": "door_open",
                                 "note": "open", "by": "m"}
    assert r.verdict_of({"verdict": "abnormal", "event": "made_up"}, events, "a", "m")["severity"] == "medium"
    assert "event" not in r.verdict_of({"verdict": "abnormal", "event": "made_up"}, events, "a", "m")
    assert r.verdict_of({"verdict": "maybe"}, events, "a", "m")["verdict"] == "unclear"
    assert sorted(r.last_shots(["look-1-front-1.jpg", "look-1-back-1.jpg", "look-1-front-2.jpg", "look-1-back-2.jpg"])) \
        == ["look-1-back-2.jpg", "look-1-front-2.jpg"]


@pytest.mark.slow
def test_the_reviewer_asks_for_a_closer_look_when_it_cannot_tell(tmp_path):
    r = load("patrol_reviewer")
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8"])
    ck = Cockpit(cfg, MockAdapter())
    ck.start()
    try:
        deadline = time.time() + 5
        while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
            time.sleep(0.1)
        stops = [P.PatrolStop(id="a", name="Desk", place="desk", x=3.3, y=5.6, dwell=0.5, note="is the drawer shut?"),
                 P.PatrolStop(id="b", name="Middle", x=3.0, y=2.5, yaw=0.0, dwell=0.5)]
        ck.save_patrol_route(P.PatrolRoute(id="r", name="Round", map_id="mock-office", stops=stops))
        agent = TestClient(create_app(ck), client=("127.0.0.1", 50000))
        judged = []

        def judge(stop, check, events, photos):
            judged.append((stop, check, len(photos)))
            first_look_at_desk = stop == "Desk" and len([j for j in judged if j[0] == "Desk"]) == 1
            return {"verdict": "unclear" if first_look_at_desk else "normal", "note": "too dark" if first_look_at_desk else "shut"}

        reviewer = r.Reviewer(lambda path: agent.get(path).content,
                              lambda path, body: agent.post(path, json=body).status_code, judge, "test")
        lines = []
        with agent.websocket_connect("/ws?listen=events") as ws:
            assert json.loads(ws.receive_text())["t"] == "hello"
            assert ck.start_patrol("r").ok
            while time.time() < deadline + 180:
                msg = json.loads(ws.receive_text())
                lines += reviewer.on_event(msg)
                if msg["event"] == "ended":
                    break
        run = ck.patrol_store.runs()[0]
        assert run.outcome == "completed", (run, lines)
        assert [j[0] for j in judged] == ["Desk", "Desk", "Middle"], lines
        assert judged[0][1] == "is the drawer shut?" and judged[0][2] == 1  # one photo a camera: front only by default
        assert [(lk.event, lk.target, lk.note) for lk in run.looks] == [("agent:test", "a", "too dark")]
        got = {a.target: a.verdict for a in ck.patrol_store.annotations(run.id)}
        assert got == {"a": "normal", "b": "normal"}  # the closer look's verdict replaced "unclear"
    finally:
        ck.close()


def test_idle_check_says_what_keeps_the_robot_busy():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("idle_check", Path(__file__).parents[1] / "tools" / "idle_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.why_busy({"status": {"power": "charging", "command": None}}) == []
    assert mod.why_busy({"status": {"power": "discharging"}, "sentry": {"phase": "walking"},
                         "assistant": {"state": "running"}}) == ["off its dock (discharging)", "sentry", "assistant"]
    resting = {"at": 1000.0, "status": {"power": "charging"}, "sentry": {"phase": "resting", "next_walk": 1400.0}}
    assert mod.why_busy(resting) == ["sentry"]
    assert mod.why_busy(resting, sentry_rest=300) == []
    assert mod.why_busy(resting, sentry_rest=600) == ["sentry"]
    assert mod.why_busy({**resting, "sentry": {"phase": "walking", "next_walk": 9e9}}, sentry_rest=300) == ["sentry"]


def test_send_builds_the_message_and_tells_a_charging_robot():
    import importlib.util
    from pathlib import Path
    import pytest
    spec = importlib.util.spec_from_file_location("send", Path(__file__).parents[1] / "tools" / "send.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.message("goto_pose", ["x=1.5", "yaw=null", "name=Kitchen", "via=[]"]) == \
        {"t": "goto_pose", "x": 1.5, "yaw": None, "name": "Kitchen", "via": []}
    with pytest.raises(ValueError):
        mod.message("home", ["bad"])
    assert mod.charging({"status": {"power": "full"}}) and not mod.charging({"status": {"power": "discharging"}})
