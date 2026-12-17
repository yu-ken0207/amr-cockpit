"""Commands in a sentence (assistant.py): what the model may plan, and how a plan runs."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import assistant as A
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app

PLACES = [("meeting", "Meeting room"), ("desk", "Desk area")]
ROUTES = [("night", "Night round")]


def test_only_steps_the_cockpit_can_do_with_places_it_has():
    plan = A.checked(json.dumps({"reply": "OK", "steps": [
        {"do": "goto", "place": "Meeting Room"}, {"do": "photo"}, {"do": "wait"}, {"do": "home", "extra": 1}]}),
        PLACES, ROUTES)
    assert plan.problem is None and [s.do for s in plan.steps] == ["goto", "photo", "wait", "home"]
    assert plan.steps[0].place == "meeting" and plan.steps[0].name == "Meeting room"  # the name, given for the id
    assert plan.steps[2].seconds == 5.0
    assert A.checked('{"reply": "Battery is 80%.", "steps": []}', PLACES, ROUTES) == P.AssistantPlan(
        reply="Battery is 80%.", steps=[])  # a question: an answer and nothing to run
    for unknown in ('{"reply": "Going to the kitchen.", "steps": [{"do": "goto", "place": "kitchen"}]}',
                    '{"reply": "x", "steps": [{"do": "patrol", "route": "meeting"}]}'):  # a place given as a route
        assert A.checked(unknown, PLACES, ROUTES) == P.AssistantPlan(
            reply="", steps=[], problem="unknown_place", detail=A.checked(unknown, PLACES, ROUTES).detail), unknown
    for wrong in ('{"reply": "x", "steps": [{"do": "fly"}]}', '{"reply": "x", "steps": [{"do": "speak"}]}',
                  '{"reply": "x", "steps": [{"do": "wait", "seconds": 9999}]}', "not json", '{"steps": 3}'):
        assert A.checked(wrong, PLACES, ROUTES).problem == "bad_answer" and not A.checked(wrong, PLACES, ROUTES).reply, wrong


class FakeModel(BaseHTTPRequestHandler):
    """An OpenAI-compatible model that answers with what the test set, and keeps what it was asked."""
    answer = ""
    asked: list = []

    def do_POST(self):
        FakeModel.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        body = json.dumps({"choices": [{"message": {"role": "assistant", "content": FakeModel.answer}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


@pytest.fixture
def model():
    server = HTTPServer(("127.0.0.1", 0), FakeModel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    FakeModel.asked = []
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


def test_the_model_is_told_the_places_routes_and_language(model):
    FakeModel.answer = '{"reply": "好的", "steps": [{"do": "goto", "place": "desk"}, {"do": "home"}]}'
    a = A.Assistant(A.Setup(model, "some-model", extra={"reasoning_effort": "none"}), lambda *_: "",
                    lambda: (PLACES, ROUTES, "battery 80%, on its dock, charging"))
    plan = a.plan("去辦公桌再回來", "zh-TW")
    assert plan.reply == "好的" and [s.do for s in plan.steps] == ["goto", "home"]
    asked = FakeModel.asked[0]
    assert asked["model"] == "some-model" and asked["reasoning_effort"] == "none"
    system = asked["messages"][0]["content"]
    assert "meeting: Meeting room" in system and "night: Night round" in system and "Traditional Chinese" in system
    assert asked["messages"][1]["content"] == "去辦公桌再回來"
    assert A.Assistant(None, lambda *_: "", lambda: ([], [], "")).plan("hi", "en").problem == "no_model"
    gone = A.Assistant(A.Setup("http://127.0.0.1:9/v1", "m"), lambda *_: "", lambda: ([], [], ""))
    assert gone.plan("hi", "en").problem == "model_failed"


def test_a_plan_runs_its_steps_in_order_and_stops_when_asked():
    done = []

    def step(page, s, stopped):
        done.append((page, s.do))
        if s.do == "wait":
            A.wait_while(lambda: True, stopped, s.seconds or 0)
        return "no_camera" if s.do == "photo" else ""
    ended = []
    a = A.Assistant(None, step, lambda: ([], [], ""), ended=ended.append)
    steps = [P.AssistantStep(do="speak", text="hi"), P.AssistantStep(do="home")]
    assert a.run("p1", steps, "ann")
    assert until(lambda: a.live.state == "done") and a.live.at == 2 and done == [("p1", "speak"), ("p1", "home")]
    assert ended == ["p1"]
    a.run("p1", [P.AssistantStep(do="photo"), P.AssistantStep(do="home")], "")
    assert until(lambda: a.live.state == "failed") and a.live.why == "no_camera" and a.live.at == 0
    a.run("p1", [P.AssistantStep(do="wait", seconds=30), P.AssistantStep(do="home")], "")
    assert not a.run("p2", steps, "")  # one at a time
    a.stop("taken_over")
    assert until(lambda: a.live.state == "stopped") and a.live.why == "taken_over" and done[-1] == ("p1", "wait")


def until(f, s=10.0):
    end = time.monotonic() + s
    while not f() and time.monotonic() < end:
        time.sleep(0.02)
    return f()


def receive(ws, pred):
    while True:
        m = json.loads(ws.receive_text())
        if pred(m):
            return m


def test_a_plan_needs_the_controls_and_anyones_stop_ends_it(tmp_path, model):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8"],
                 assistant_url=model, assistant_model="m", voice=False)
    ck = Cockpit(cfg, MockAdapter())
    app = create_app(ck)
    with TestClient(app, client=("127.0.0.1", 5000)).websocket_connect("/ws") as owner, \
            TestClient(app, client=("127.0.0.1", 5001)).websocket_connect("/ws") as other:
        hello = json.loads(owner.receive_text())
        assert hello["assistant"] and not hello["voice"]
        other.receive_text()
        wait = [{"do": "speak", "text": "hello"}, {"do": "wait", "seconds": 60}]
        other.send_text(json.dumps({"t": "take"}))
        assert until(lambda: ck.teleop.owner is not None)  # two pages: the server takes each one's messages in turn
        owner.send_text(json.dumps({"t": "assistant_run", "steps": wait}))
        res = receive(owner, lambda m: m["t"] == "result")
        assert not res["ok"] and res["error"]["note"]["code"] == "not_owner"
        other.send_text(json.dumps({"t": "drop"}))
        assert until(lambda: ck.teleop.owner is None)
        owner.send_text(json.dumps({"t": "take"}))
        owner.send_text(json.dumps({"t": "assistant_run", "steps": wait}))
        assert receive(owner, lambda m: m["t"] == "result")["ok"]
        live = receive(owner, lambda m: m["t"] == "state" and (m["assistant"] or {}).get("at") == 1)["assistant"]
        assert live["state"] == "running" and live["steps"][0]["text"] == "hello"
        other.send_text(json.dumps({"t": "assistant_stop"}))  # not the driver's, like the stop button
        live = receive(owner, lambda m: m["t"] == "state" and m["assistant"]["state"] != "running")["assistant"]
        assert live["state"] == "stopped" and live["why"] == "cancelled"
        owner.send_text(json.dumps({"t": "assistant_run", "steps": wait}))
        receive(owner, lambda m: m["t"] == "state" and m["assistant"]["state"] == "running")
        other.send_text(json.dumps({"t": "estop"}))
        live = receive(owner, lambda m: m["t"] == "state" and m["assistant"]["state"] != "running")["assistant"]
        assert live["why"] == "estop"
        other.send_text(json.dumps({"t": "estop_release"}))
        assert until(lambda: ck.teleop.estop is None)
        owner.send_text(json.dumps({"t": "assistant_run", "steps": wait}))
        receive(owner, lambda m: m["t"] == "state" and m["assistant"]["state"] == "running")
        ck._autohome_go()  # low battery: home, and the plan does not send it away again
        assert until(lambda: ck.assistant.live.state != "running", 5)  # (no page asked: nothing pushes the state)
        assert ck.assistant.live.why == "low_battery"
    ck.close()
