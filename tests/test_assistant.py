"""The assistant (assistant.py, actions.py, models.py; docs/assistant.md): what a model may plan, how a plan runs,
when it asks a model again, and the models it asks."""
import io
import json
import os
import stat
import threading
import time
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image
from fastapi.testclient import TestClient

from amr_cockpit import actions
from amr_cockpit import assistant as A
from amr_cockpit import models as M
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.doable import Cannot
from amr_cockpit.server import Cockpit, create_app

CTX = {"places": [("meeting", "Meeting room", "door shut after hours"), ("desk", "Desk area", "")],
       "routes": [("night", "Night round")], "shelves": [("S1", "Snack shelf")],
       "dos": ["goto", "home", "wait", "turn", "status", "ask", "notify", "photo", "look", "speak", "patrol",
               "move_shelf", "robot", "records"], "robot_actions": ["chime"], "actions": [], "robot": "a test robot", "now": "on its dock"}


def plan(steps, reply="OK"):
    return json.dumps({"reply": reply, "steps": steps})


def test_only_actions_the_robot_has_with_places_it_has():
    got = A.checked(plan([{"do": "goto", "place": "Meeting Room"}, {"do": "look", "question": "Door shut?"},
                          {"do": "wait"}, {"do": "ask", "question": "Go on?", "options": ["yes", "no"]},
                          {"do": "robot", "action": "chime", "args": {"n": 2}}, {"do": "home", "extra": 1}]), CTX)
    assert got.problem is None and [s.do for s in got.steps] == ["goto", "look", "wait", "ask", "robot", "home"]
    assert got.steps[0].place == "meeting" and got.steps[0].name == "Meeting room"  # the name, given for the id
    assert got.steps[2].seconds == 5.0 and got.steps[3].default  # nobody answers: it says what it will do
    assert got.steps[4].args == {"n": 2} and got.steps[4].name == "chime"
    at = CTX | {"shelf_at": {"S1": "desk"}}
    assert A.checked(plan([{"do": "goto", "place": "snack shelf"}]), at).steps[0].name == "Desk area"  # where the shelf stands
    assert A.checked(plan([{"do": "move_shelf", "shelf": "S1", "place": "S1"}]), at).problem == "unknown_place"
    assert A.checked('{"reply": "Battery is 80%.", "steps": []}', CTX) == P.AssistantPlan(reply="Battery is 80%.", steps=[])
    assert A.checked(plan([{"do": "goto", "place": "kitchen"}], "Going to the kitchen."), CTX).problem == "unknown_place"
    assert A.checked(plan([{"do": "goto", "place": "kitchen"}], "Going to the kitchen."), CTX).reply == ""
    for wrong in ([{"do": "fly"}], [{"do": "speak"}], [{"do": "look"}], [{"do": "turn"}], [{"do": "wait", "seconds": 9999}],
                  [{"do": "robot", "action": "sit"}], [{"do": "lights", "light": "front", "on": True}],  # no lights here
                  [{"do": "point", "x": 1, "y": 2}]):
        assert A.checked(plan(wrong), CTX).problem == "bad_answer", wrong
    assert A.checked("not json", CTX).problem == "bad_answer" and A.checked('{"steps": 3}', CTX).problem == "bad_answer"


def test_the_actions_come_from_the_robots_features_and_its_own():
    r = MockAdapter()
    dos = [a.do for a in actions.catalog(r, can_look=False)]
    assert {"goto", "wait", "turn", "status", "ask", "notify", "photo", "home", "speak", "lights", "patrol", "robot"} <= set(dos)
    assert "look" not in dos and "look_around" not in dos  # no vision model
    assert {"look", "look_around"} <= {a.do for a in actions.catalog(r, can_look=True)}
    photo = {can: next(a.line for a in actions.catalog(r, can_look=can) if a.do == "photo") for can in (False, True)}
    assert "cannot see it yourself" in photo[False] and "cannot see" not in photo[True]  # it said "nobody there" from a photo nobody looked at
    assert "notify" in dos and "notify" not in {a.do for a in actions.catalog(r, False, can_notify=False)}  # no channel
    r.features = frozenset(r.features - {"speech", "docking", "lights_front", "lights_back"})
    dos = [a.do for a in actions.catalog(r, can_look=False)]
    assert "speak" not in dos and "home" not in dos and "lights" not in dos
    assert "chime" in next(a.line for a in actions.catalog(r, False) if a.do == "robot")
    said = actions.describe(r, "Bravo")
    assert said.startswith("Bravo (mock)") and "cm above the floor" in said and "no speaker" in said


def jpeg(level: float) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (int(level),) * 3).save(out, "JPEG")
    return out.getvalue()


class Scripted:
    """Models that answer from a script, by job, and keep what they were asked."""

    def __init__(self, plan_answers=(), decide_answers=(), look_answers=()):
        self.script = {"plan": list(plan_answers), "decide": list(decide_answers), "look": list(look_answers)}
        self.asked: list = []
        self.ready = True

    def job(self, name):
        return None

    def can_look(self):
        return True

    def ask(self, job, system, user, images=None):
        self.asked.append((job, system, user))
        if not self.script[job]:
            raise M.ModelFailed("nothing more")
        got = self.script[job].pop(0)
        return got() if callable(got) else got


class Robot:
    """Steps that go as the test says: ok unless told otherwise."""

    def __init__(self, outcomes=None, slow=()):
        self.outcomes, self.slow, self.done = outcomes or {}, set(slow), []

    def __call__(self, page, step, stopped, task):
        self.done.append(step.do)
        if step.do in self.slow:
            actions.wait_while(lambda: True, stopped, 30)
            if stopped():
                return P.StepReport(result="stopped", reason="interrupted")
        out = self.outcomes.get((step.do, self.done.count(step.do))) or self.outcomes.get(step.do)
        return out if out is not None else P.StepReport(result="ok", note=f"{step.do} done")


def make(models, robot, tmp_path, **limits):
    return A.Assistant(models, robot, lambda: CTX, tmp_path, A.Limits(**limits))


def until(f, s=10.0):
    end = time.monotonic() + s
    while not f() and time.monotonic() < end:
        time.sleep(0.02)
    return f()


def proposed(a, text="go and do it"):
    assert a.say("p1", "ann", text, "en") is None
    assert until(lambda: a.live.state in ("proposed", "idle", "failed")), a.live
    return a.live


def test_steps_that_go_well_run_on_without_asking_a_model(tmp_path):
    models = Scripted([plan([{"do": "speak", "text": "hi"}, {"do": "wait", "seconds": 1}, {"do": "photo"}])])
    robot = Robot()
    a = make(models, robot, tmp_path)
    live = proposed(a)
    assert live.state == "proposed" and [t.text for t in live.turns] == ["go and do it", "OK"] and robot.done == []
    assert a.start("p1", "ann") is None
    assert until(lambda: a.live.state == "done") and robot.done == ["speak", "wait", "photo"]
    assert [j for j, *_ in models.asked] == ["plan"]  # never asked again
    assert [s.status for s in a.live.steps] == ["ok", "ok", "ok"] and a.live.at == 3


def test_something_new_or_a_failure_goes_to_the_decision_model(tmp_path):
    jam = P.StepReport(result="ok", note="Paper is jammed", found="Is it jammed? Paper is jammed", new=True, photo="01.jpg")
    models = Scripted([plan([{"do": "goto", "place": "desk"}, {"do": "look", "question": "Is it jammed?"},
                             {"do": "home"}])],
                      [json.dumps({"reply": "Jammed: telling everyone.", "steps": [
                          {"do": "notify", "text": "Printer jammed"}, {"do": "home"}], "done": False}),
                       json.dumps({"reply": "Could not get home.", "steps": [], "done": True})])
    robot = Robot({"look": jam, "home": P.StepReport(result="failed", reason="blocked", note="blocked")})
    a = make(models, robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done")
    assert robot.done == ["goto", "look", "notify", "home"]
    assert [j for j, *_ in models.asked] == ["plan", "decide", "decide"]
    told = models.asked[1][2]
    assert "Is it jammed? Paper is jammed" in told and "[ok]" in told and "Is it jammed" in told
    assert "blocked" in models.asked[2][2] and "never try the same way again" in models.asked[1][1]
    texts = [t.text for t in a.live.turns]
    assert "Is it jammed? Paper is jammed" in texts and "Jammed: telling everyone." in texts and texts[-1] == "Could not get home."
    assert next(t for t in a.live.turns if t.photo).photo.endswith("/01.jpg")
    assert [s.status for s in a.live.steps] == ["ok", "ok", "ok", "failed"]


def test_finding_something_out_is_thought_over_after_every_step(tmp_path, monkeypatch):
    monkeypatch.setitem(CTX, "dos", [*CTX["dos"], "approach", "look_around"])
    ask = {"do": "look", "question": "What number is on the sign?"}

    def said(steps, **kw):
        return json.dumps({"reply": "", "known": "notes so far", "answered": False, "steps": steps, **kw})

    read = P.StepReport(result="ok", note="17", found="17", new=True)
    models = Scripted([json.dumps({"reply": "On my way.", "find_out": "What number is on the sign at the desk?",
                                   "steps": [{"do": "goto", "place": "desk"}, ask, {"do": "home"}]})],
                      [said([{"do": "home"}], done=True, reply="I saw no sign."),  # giving up with things left to try
                       said([{"do": "look_around", "question": "Where is the sign?"}, {"do": "home"}]),
                       said([ask, {"do": "home"}]),
                       said([{"do": "home"}], answered=True, small=True, reply="It says 17."),  # read from where it stood
                       said([{"do": "approach", "what": "sign"}, ask, {"do": "home"}]),
                       said([{"do": "home"}], answered=True, small=True, done=True, reply="It says 47.")])
    robot = Robot({("look", 1): P.StepReport(result="unsure", reason="not_in_view"), ("look", 2): read,
                   ("look", 3): P.StepReport(result="ok", note="47", found="47", new=True)})
    a = make(models, robot, tmp_path, rethink=True)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done"), a.live
    assert robot.done == ["goto", "look", "look_around", "look", "approach", "look", "home"]
    assert "It says 47." in [t.text for t in a.live.turns] and "It says 17." not in [t.text for t in a.live.turns]
    assert a.live.known == "notes so far" and not models.script["decide"]


def test_having_gone_up_to_it_it_looks_before_it_answers(tmp_path, monkeypatch):
    monkeypatch.setitem(CTX, "dos", [*CTX["dos"], "approach", "look_around"])
    ends = lambda text: json.dumps({"reply": text, "answered": True, "small": True, "steps": [{"do": "home"}]})  # noqa: E731
    models = Scripted([json.dumps({"reply": "OK", "find_out": "What number is on the sign?", "steps": [
        {"do": "goto", "place": "desk"}, {"do": "look", "question": "Number?"}, {"do": "approach", "what": "sign"}, {"do": "home"}]})],
        [json.dumps({"reply": "", "answered": False, "steps": [{"do": "approach", "what": "sign"}, {"do": "home"}]}),
         ends("It says 10."), ends("It says 47."), ends("It says 47.")])
    robot = Robot({("look", 1): P.StepReport(result="ok", note="10", found="10", new=True),
                   ("look", 2): P.StepReport(result="ok", note="47", found="47", new=True)})
    a = make(models, robot, tmp_path, rethink=True)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done"), a.live
    assert robot.done == ["goto", "look", "approach", "look", "home"], a.live
    texts = [t.text for t in a.live.turns]
    assert "It says 47." in texts and "It says 10." not in texts


def test_a_model_that_gives_up_too_soon_is_carried_on_by_rule(tmp_path, monkeypatch):
    monkeypatch.setitem(CTX, "dos", [*CTX["dos"], "move", "look_around"])
    monkeypatch.setattr(A, "WAY_TRIES", 2)
    quits = json.dumps({"reply": "I could not get there.", "answered": False, "steps": [{"do": "home"}]})
    models = Scripted([json.dumps({"reply": "OK", "find_out": "What number is on the sign?", "steps": [
        {"do": "goto", "place": "desk"}, {"do": "look", "question": "Number?"}, {"do": "home"}]})], [quits] * 30)
    robot = Robot({("goto", 1): P.StepReport(result="failed", reason="unreachable"), "look_around": P.StepReport(result="unsure", reason="not_in_view"),
                   ("home", 1): P.StepReport(result="ok")})
    a = make(models, robot, tmp_path, rethink=True)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done"), a.live
    assert robot.done == ["goto", "wait", "goto", "look_around", "wait", "move", "look_around", "home"]
    assert [t.text for t in a.live.turns].count("I could not get there.") == 1


def test_finding_something_out_ends_in_the_end(tmp_path):
    more = [json.dumps({"reply": "", "answered": False, "steps": [{"do": "turn", "degrees": 10 + i},
                                                                  {"do": "look", "question": "Sign?"}, {"do": "home"}]}) for i in range(40)]
    models = Scripted([json.dumps({"reply": "OK", "find_out": "Is there a sign?", "steps": [{"do": "look", "question": "Sign?"}]})], more)
    robot = Robot({"look": P.StepReport(result="unsure", reason="not_in_view")})
    a = make(models, robot, tmp_path, rethink=True)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done"), a.live
    assert robot.done[-1] == "home" and len(models.asked) <= A.FIND_ASKS + 3


def test_a_decision_that_cannot_be_used_is_asked_for_once_more(tmp_path):
    def down():
        raise M.ModelFailed("busy")

    models = Scripted([plan([{"do": "photo"}, {"do": "home"}])],
                      [down, json.dumps({"reply": "", "steps": [{"do": "goto", "place": "kitchen"}]}),
                       json.dumps({"reply": "To the desk.", "steps": [{"do": "wait", "seconds": 1}, {"do": "home"}]})])
    robot = Robot({"photo": P.StepReport(result="ok", found="a box", new=True)})
    a = make(models, robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done") and robot.done == ["photo", "wait", "home"]
    assert "could not be used: no place 'kitchen'" in models.asked[-1][2]


def test_a_person_taking_over_ends_it_at_once(tmp_path):
    models = Scripted([plan([{"do": "goto", "place": "desk"}, {"do": "home"}])])
    a = make(models, Robot({"goto": P.StepReport(result="stopped", reason="taken_over")}), tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "stopped") and a.live.why == "taken_over"
    assert [j for j, *_ in models.asked] == ["plan"] and [s.status for s in a.live.steps] == ["stopped", "skipped"]


def test_a_big_change_waits_for_start_and_a_small_one_does_not(tmp_path):
    models = Scripted([plan([{"do": "goto", "place": "desk"}, {"do": "photo"}])],
                      [json.dumps({"reply": "Blocked: waiting, then again.", "steps": [
                          {"do": "wait", "seconds": 1}, {"do": "goto", "place": "desk"}, {"do": "photo"}]}),
                       json.dumps({"reply": "Also the meeting room.", "steps": [
                          {"do": "goto", "place": "meeting"}, {"do": "photo"}]})])
    robot = Robot({("goto", 1): P.StepReport(result="failed", reason="blocked"),
                   ("photo", 1): P.StepReport(result="ok", found="a box", new=True)})
    a = make(models, robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.phase == "waiting_start")  # the meeting room was not in the plan
    assert robot.done == ["goto", "wait", "goto", "photo"] and a.live.change == "Also the meeting room."
    time.sleep(0.3)
    assert robot.done == ["goto", "wait", "goto", "photo"]  # it stands until Start
    assert a.start("p1", "ann") is None
    assert until(lambda: a.live.state == "done") and robot.done[-2:] == ["goto", "photo"]


def test_saying_something_stops_it_where_it_is_then_the_model_hears_it(tmp_path):
    models = Scripted([plan([{"do": "goto", "place": "meeting"}, {"do": "photo"}, {"do": "home"}])],
                      [json.dumps({"go_on": False}), json.dumps({"reply": "Not going there: going home.", "steps": [{"do": "home"}]})])
    robot = Robot(slow={"goto"})
    a = make(models, robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: robot.done == ["goto"])
    assert a.say("p2", "bob", "Don't go to the meeting room after all", "en") is None
    assert until(lambda: a.live.state == "done")
    assert robot.done == ["goto", "home"] and "bob said: Don't go to the meeting room" in models.asked[2][2]
    assert [s.status for s in a.live.steps] == ["stopped", "ok"]


def test_asking_a_person_waits_for_the_answer_or_does_what_it_said(tmp_path):
    ask = {"do": "ask", "question": "Too dark: is the door shut?", "options": ["shut", "open"], "default": "report it as unknown"}
    models = Scripted([plan([ask]), plan([ask])],
                      [json.dumps({"reply": "Shut, then.", "steps": [], "done": True}),
                       json.dumps({"reply": "Reported as unknown.", "steps": [], "done": True})])
    def asking(page, step, stopped, task):  # what the ask action does, without a robot
        choice, by, timed_out = a.ask_person(step, stopped)
        return P.StepReport(result="ok", found="Nobody answered" if timed_out else f"The person answered: {choice}",
                            new=True)
    a = A.Assistant(models, asking, lambda: CTX, tmp_path, A.Limits(answer_s=30))
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.phase == "asking")
    q = a.live.question
    assert q.options == ["shut", "open"] and q.default == "report it as unknown" and q.until > time.time() + 20
    assert a.answer("nope", "shut", "bob") == "unknown_plan"
    assert a.answer(q.id, "shut", "bob") is None
    assert until(lambda: a.live.state == "done") and "The person answered: shut" in models.asked[1][2]
    a.limits.answer_s = 0.3
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done") and "Nobody answered" in models.asked[3][2]


def test_the_limits_and_a_failing_model_end_it(tmp_path):
    loop = json.dumps({"reply": "again", "steps": [{"do": "photo"}]})
    news = P.StepReport(result="ok", found="x", new=True)
    a = make(Scripted([plan([{"do": "photo"}])], [loop] * 10), Robot({"photo": news}), tmp_path, max_asks=3)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "failed") and a.live.why == "max_asks"
    more = json.dumps({"reply": "more", "steps": [{"do": "photo"}] * 3})
    a = make(Scripted([plan([{"do": "photo"}])], [more]), Robot({("photo", 1): news}), tmp_path, max_steps=3)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "failed") and a.live.why == "max_steps"
    a = make(Scripted([plan([{"do": "photo"}])]), Robot({"photo": news}), tmp_path)  # no decision answer
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "failed") and a.live.why == "model_failed"
    a = make(Scripted([]), Robot(), tmp_path)
    assert proposed(a).state == "failed" and a.live.why == "model_failed"


def test_the_same_failure_again_ends_it_whatever_was_tried_in_between(tmp_path):
    again = json.dumps({"reply": "I leave the dock first", "steps": [{"do": "home"}, {"do": "turn", "degrees": 90}]})
    robot = Robot({"turn": P.StepReport(result="failed", reason="on_dock")})
    a = make(Scripted([plan([{"do": "turn", "degrees": 90}])], [again] * 10), robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "failed") and a.live.why == "on_dock" and robot.done == ["turn", "home", "turn"]


def test_a_failed_shelf_move_is_tried_once_more_then_told(tmp_path, monkeypatch):
    # 2026-12-23: tried five times, and each time the shelf was pushed further off
    monkeypatch.setitem(CTX, "dos", [*CTX["dos"], "return_shelf"])
    move = {"do": "move_shelf", "shelf": "S1", "place": "desk"}
    again = json.dumps({"reply": "once more", "steps": [move]})
    back = json.dumps({"reply": "take it home then", "steps": [{"do": "return_shelf", "shelf": "S1"}]})
    for reason, answers, done in (("shelf_not_docked", [again], ["move_shelf"] * 2), ("stuck", [back], ["move_shelf", "return_shelf"]),
                                  ("shelf_under", [], ["move_shelf"])):
        failed = P.StepReport(result="failed", reason=reason)
        robot, told = Robot({"move_shelf": failed, "return_shelf": failed}), []
        a = make(Scripted([plan([move])], answers + [again] * 5), robot, tmp_path)
        a.shelf_left = lambda shelf, why, task: told.append((shelf, why)) or ("The shelf needs a hand", None)
        proposed(a)
        a.start("p1", "ann")
        if reason == "stuck":  # another way with the shelf waits for Start, and counts as the second try
            assert until(lambda: a.live.phase == "changed" or a.live.change), a.live
            a.start("p1", "ann")
        assert until(lambda: a.live.state == "failed" and told), (reason, a.live, robot.done, told)
        assert robot.done == done and told == [("S1", reason)]
        assert until(lambda: a.live.turns[-1].text == "The shelf needs a hand")


def test_what_cannot_be_done_is_said_before_it_is_promised(tmp_path):
    def cannot(steps):
        bad = next((s for s in steps if s.do == "goto" and s.place == "desk"), None)
        return Cannot(bad, "shelf_place", "Desk area", ["Meeting room"]) if bad else None
    desk, meeting = (plan([{"do": "goto", "place": p}], f"I go to {p}.") for p in ("desk", "meeting"))
    models = Scripted([desk, meeting, desk, desk, desk])
    a = make(models, Robot(), tmp_path)
    a.cannot = cannot
    assert a.plan("go to the nearest place", "en").steps[0].place == "meeting"  # it chose the place: it chooses again, told why
    assert "cannot be set down at Desk area" in models.asked[1][2]
    got = a.plan("go to the desk area", "en")  # they named it: never another in its place
    assert got.steps == [] and got.reply == "A shelf cannot be set down at Desk area. It can go to: Meeting room. Which one?"
    assert len(models.asked) == 3
    assert a.plan("the nearest", "zh-TW").reply.startswith("「Desk area」不能放架子") and len(models.asked) == 5  # no better the second time


def test_a_short_answer_is_heard_with_what_was_said_before(tmp_path):
    models = Scripted([plan([], "Which one?"), plan([], "OK")])
    a = make(models, Robot(), tmp_path)
    proposed(a, "bring the shelf")
    assert models.asked[0][2] == "bring the shelf"
    proposed(a, "the meeting room")
    said = models.asked[1][2]
    assert "they: bring the shelf\nyou: Which one?" in said and said.endswith("They say now: the meeting room")


def test_an_agents_plan_runs_as_given_and_a_failure_ends_it(tmp_path):
    robot = Robot({"photo": P.StepReport(result="failed", reason="no_camera")})
    ended = []
    a = A.Assistant(Scripted(), robot, lambda: CTX, tmp_path, ended=ended.append)
    assert a.run("agent:x", [P.AssistantStep(do="speak", text="hi"), P.AssistantStep(do="home")], "x")
    assert until(lambda: a.live.state == "done") and robot.done == ["speak", "home"] and ended == ["agent:x"]
    a.run("agent:x", [P.AssistantStep(do="photo"), P.AssistantStep(do="home")], "x")
    assert until(lambda: a.live.state == "failed") and a.live.why == "no_camera"


class FakeModel(BaseHTTPRequestHandler):
    """An OpenAI-compatible server: models named "broken" fail; the rest answer with `answer`."""
    answer = '{"reply": "hi", "steps": []}'
    asked: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeModel.asked.append(body)
        if body["model"] == "broken":
            self.send_response(500)
            self.end_headers()
            return
        out = json.dumps({"choices": [{"message": {"role": "assistant", "content": FakeModel.answer}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *_):
        pass


@pytest.fixture
def model():
    server = HTTPServer(("127.0.0.1", 0), FakeModel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    FakeModel.asked = []
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


def test_three_jobs_with_fallbacks_and_keys_never_sent_back(tmp_path, model):
    ms = M.Models(tmp_path, M.Model(model, "broken", api_key="k1", extra={"reasoning_effort": "none"}, fallback="small"),
                  decide={"model": "quick"})
    assert ms.ready and not ms.can_look() and ms.job("look") is None
    assert ms.ask("plan", "sys", "hello") == FakeModel.answer
    assert [b["model"] for b in FakeModel.asked] == ["broken", "small"]  # the fallback, when the first fails
    assert FakeModel.asked[1]["reasoning_effort"] == "none" and FakeModel.asked[1]["messages"][1]["content"] == "hello"
    d = ms.job("decide")
    assert (d.url, d.model, d.api_key, d.fallback) == (model, "quick", "k1", "")  # planning's server and key
    shown = ms.settings()
    assert shown.plan.api_key == "" and shown.plan.key_set and shown.decide.model == "quick"
    shown.look = P.AssistantModel(model="eyes")
    ms.save(shown)
    again = M.Models(tmp_path, M.Model(model, "broken", api_key="k1", fallback="small"))
    assert again.job("plan").api_key == "k1" and again.can_look() and again.job("look").model == "eyes"
    FakeModel.asked = []
    again.ask("look", "sys", "what?", [b"\xff\xd8jpg"])
    content = FakeModel.asked[0]["messages"][1]["content"]
    assert content[0]["text"] == "what?" and content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    with pytest.raises(M.ModelFailed):
        M.chat(M.Model(model, "broken"), "s", "u")


def test_a_question_for_the_records_needs_no_start_but_anything_more_does(tmp_path):
    got = P.StepReport(result="ok", note="read the records", found="Stops not reached: door 3", new=True)
    ask = plan([{"do": "records", "about": "patrols", "span": "this_week"}], "Looking it up.")
    models = Scripted([ask, ask], [json.dumps({"reply": "The door, 3 times.", "steps": [], "done": True}),
                                   json.dumps({"reply": "The door; going to see.", "steps": [{"do": "turn", "degrees": 90}]})])
    robot = Robot({"records": got})
    a = make(models, robot, tmp_path)
    a.say("p1", "ann", "which stop is missed most?", "en")
    assert until(lambda: a.live.state == "done"), a.live
    assert a.live.turns[-1].text == "The door, 3 times." and robot.done == ["records"] and a.live.asks == 2
    a.say("p1", "ann", "which stop is missed most?", "en")
    assert until(lambda: a.live.phase == "waiting_start")  # a small turn too: nobody has pressed Start yet
    assert robot.done == ["records", "records"] and a._page == "p1"
    a.start("p2", "bob")
    assert until(lambda: a.live.state == "done") and robot.done[-1] == "turn" and a._page == "p2"
    assert A.checked(plan([{"do": "records"}]), CTX).problem == "bad_answer"


def test_a_whole_job_done_is_not_done_again_without_start(tmp_path):
    went = P.StepReport(result="ok", note="ran it", found="one stop missed", new=True)
    patrol = {"do": "patrol", "route": "night"}
    models = Scripted([plan([patrol])], [json.dumps({"reply": "Once more.", "steps": [patrol]})])
    robot = Robot({"patrol": went})
    a = make(models, robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.phase == "waiting_start") and robot.done == ["patrol"]
    a.stop()


def test_claude_can_plan(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text('#!/bin/sh\ncat > /dev/null\necho "$@" > "$(dirname "$0")/args"\n'
                   "echo 'Here it is:'\necho '{\"reply\": \"ok\", \"steps\": []}'\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    ms = M.Models(tmp_path, None, planner="claude")
    assert ms.ready and ms.settings().claude_here
    assert json.loads(ms.ask("plan", "sys", "hi")) == {"reply": "ok", "steps": []}
    args = (bin_dir / "args").read_text()
    assert "-p" in args and "--tools" in args and "--no-session-persistence" in args
    with pytest.raises(M.ModelFailed):
        ms.ask("decide", "sys", "hi")  # decisions are never the CLI's


def receive(ws, pred):
    while True:
        m = json.loads(ws.receive_text())
        if pred(m):
            return m


def test_on_the_cockpit_a_sentence_becomes_a_plan_that_runs_and_anyone_stops(tmp_path, model):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8"],
                 assistant_url=model, assistant_model="m", voice=False)
    ck = Cockpit(cfg, MockAdapter())
    app = create_app(ck)
    FakeModel.answer = plan([{"do": "speak", "text": "hello"}, {"do": "wait", "seconds": 60}], "Saying hello, then waiting.")
    with TestClient(app, client=("127.0.0.1", 5000)).websocket_connect("/ws") as owner, \
            TestClient(app, client=("127.0.0.1", 5001)).websocket_connect("/ws") as other:
        hello = json.loads(owner.receive_text())
        assert hello["assistant"] and not hello["voice"]
        other.receive_text()
        owner.send_text(json.dumps({"t": "assistant_say", "text": "say hello and wait", "lang": "en"}))
        assert receive(owner, lambda m: m["t"] == "result")["ok"]
        live = receive(owner, lambda m: m["t"] == "state" and (m["assistant"] or {}).get("state") == "proposed")["assistant"]
        assert [s["do"] for s in live["steps"]] == ["speak", "wait"] and live["turns"][-1]["text"] == "Saying hello, then waiting."
        system = FakeModel.asked[-1]["messages"][0]["content"]
        assert '"do": "speak"' in system and '"do": "robot", "action": "chime"' in system and "cm above the floor" in system
        other.send_text(json.dumps({"t": "take"}))
        assert until(lambda: ck.teleop.owner is not None)
        owner.send_text(json.dumps({"t": "assistant_start"}))
        res = receive(owner, lambda m: m["t"] == "result" and m["what"] == "assistant_start")
        assert not res["ok"] and res["error"]["note"]["code"] == "not_owner"
        other.send_text(json.dumps({"t": "drop"}))
        assert until(lambda: ck.teleop.owner is None)
        owner.send_text(json.dumps({"t": "take"}))
        owner.send_text(json.dumps({"t": "assistant_start"}))
        live = receive(owner, lambda m: m["t"] == "state" and (m["assistant"] or {}).get("at") == 1)["assistant"]
        assert live["state"] == "running" and live["steps"][0]["status"] == "ok"
        other.send_text(json.dumps({"t": "assistant_stop"}))  # not the driver's, like the stop button
        live = receive(owner, lambda m: m["t"] == "state" and m["assistant"]["state"] != "running")["assistant"]
        assert live["state"] == "stopped" and live["why"] == "cancelled"
        owner.send_text(json.dumps({"t": "assistant_say", "text": "again", "lang": "en"}))
        receive(owner, lambda m: m["t"] == "state" and m["assistant"]["state"] == "proposed")
        owner.send_text(json.dumps({"t": "assistant_start"}))
        receive(owner, lambda m: m["t"] == "state" and m["assistant"]["state"] == "running")
        other.send_text(json.dumps({"t": "estop"}))
        live = receive(owner, lambda m: m["t"] == "state" and m["assistant"]["state"] != "running")["assistant"]
        assert live["why"] == "estop"
        other.send_text(json.dumps({"t": "estop_release"}))
        assert until(lambda: ck.teleop.estop is None)
        owner.send_text(json.dumps({"t": "assistant_say", "text": "again", "lang": "en"}))
        receive(owner, lambda m: m["t"] == "state" and m["assistant"]["state"] == "proposed")
        owner.send_text(json.dumps({"t": "assistant_start"}))
        receive(owner, lambda m: m["t"] == "state" and m["assistant"]["state"] == "running")
        ck._autohome_go()  # low battery: home, and the plan does not send it away again
        assert until(lambda: ck.assistant.live.state != "running", 5)
        assert ck.assistant.live.why == "low_battery"
    ck.close()


def test_models_and_place_notes_are_for_admins_and_photos_are_served(tmp_path, model):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", assistant_url=model, assistant_model="m", voice=False)
    ck = Cockpit(cfg, MockAdapter())
    ck.refresh_map()
    ck.accounts.add("op", "operator", "pw-for-tests-1")
    ck.accounts.add("ad", "admin", "pw-for-tests-2")
    app = create_app(ck)
    op, ad = TestClient(app), TestClient(app)
    op.post("/api/login", json={"name": "op", "password": "pw-for-tests-1"})
    ad.post("/api/login", json={"name": "ad", "password": "pw-for-tests-2"})
    assert op.get("/api/assistant/models").status_code == 403
    assert op.put("/api/places/notes", json={"places": []}).status_code == 403
    got = ad.get("/api/assistant/models").json()
    assert got["plan"]["model"] == "m" and got["plan"]["api_key"] == ""
    assert got["limits"]["max_steps"] == 30
    got["decide"]["model"] = "quick"
    got["limits"]["answer_s"] = 60
    back = ad.put("/api/assistant/models", json=got).json()
    assert back["decide"]["model"] == "quick" and back["limits"]["answer_s"] == 60
    assert ck.assistant.limits.answer_s == 60  # from the next task on
    got["limits"]["max_steps"] = 0
    assert ad.put("/api/assistant/models", json=got).status_code == 422
    notes = ad.get("/api/places/notes").json()["places"]
    first = notes[0]["id"]
    saved = ad.put("/api/places/notes", json={"places": [{"id": first, "name": "x", "note": "the printer jams"},
                                                         {"id": "nowhere", "name": "y", "note": "z"}]}).json()["places"]
    assert next(n for n in saved if n["id"] == first)["note"] == "the printer jams"
    assert "the printer jams" in str(ck._assistant_context()["places"])
    d = ck.assistant.photos / "20261222-101010"
    d.mkdir(parents=True)
    (d / "01.jpg").write_bytes(b"\xff\xd8jpg")
    assert op.get("/api/assistant/photos/20261222-101010/01.jpg").content == b"\xff\xd8jpg"
    assert op.get("/api/assistant/photos/..%2Fx/01.jpg").status_code in (400, 404)
    ck.close()


def test_looking_around_is_sure_when_one_look_is_and_says_why_in_words(monkeypatch):
    d = actions.Doer.__new__(actions.Doer)
    d.lang = lambda: "zh-TW"
    looks = iter([("unsure", "看不到門", "01.jpg"), ("ok", "門開著", "02.jpg"), ("unsure", "牆", "03.jpg"), ("unsure", "牆", "04.jpg")])
    monkeypatch.setattr(actions, "SETTLE_S", 0)
    robot = SimpleNamespace(get=lambda key: (0.0, (0.0, 0.0, 0.0)))
    d.ck = SimpleNamespace(_on_dock=lambda: False, robot=robot)
    monkeypatch.setattr(d, "_spin", lambda angle, stopped: None, raising=False)
    monkeypatch.setattr(d, "_lit", lambda step, stopped: nullcontext(False), raising=False)
    monkeypatch.setattr(d, "_look_at", lambda task, q, lit=False: (lambda r: actions.report(r[0], note=r[1], photo=r[2]))(next(looks)),
                        raising=False)
    rep = d._look_around(None, P.AssistantStep(do="look_around", question="門有沒有關？"), lambda: False, "t")
    assert rep.result == "ok" and rep.photo == "02.jpg"  # the photo that answered it
    assert rep.found.split("\n")[1] == "左轉 90°：門開著"
    assert rep.note.split("\n") == ["前方：看不到門", "左邊：門開著", "後方：牆", "右邊：牆"]  # what people read
    assert rep.photos == ["01.jpg", "02.jpg", "03.jpg", "04.jpg"]
    looks = iter([("ok", "no printer", "01.jpg")] * 4)  # half of what was asked about: the photo without a printer had the bin
    look_at = d._look_at
    monkeypatch.setattr(d, "_look_at", lambda *a: look_at(*a).model_copy(update={"found": "no printer\nWhat was asked about is not in this photo. It shows: a blue bin\n"}))
    assert "左轉 90°：no printer (a blue bin)" in d._look_around(None, P.AssistantStep(do="look_around", question="A bin by the printer?"), lambda: False, "t").found
    monkeypatch.setattr(d, "_look_at", look_at)
    d.ck = SimpleNamespace(_on_dock=lambda: True, robot=robot)  # it cannot turn there: what is ahead, and no failure
    looks = iter([("ok", "一條走道", "05.jpg")])
    rep = d._look_around(None, P.AssistantStep(do="look_around"), lambda: False, "t")
    assert (rep.result, rep.found, rep.photo) == ("ok", "在充電座上只能看前方：一條走道", "05.jpg")
    assert actions.reason_of("route_failed") == "unreachable" and actions.REASONS["no_channel"] == "cannot"


def test_photos_mask_the_people_the_robot_saw_and_those_the_cockpit_finds_in_tiles(tmp_path):
    asked = []

    def detector(jpg, tiles=False):
        asked.append(tiles)
        return [(900, 290, 25, 30)]  # seated, further off: the robot did not see them

    robot = SimpleNamespace(get=lambda key: (0.0, [{"label": "person", "camera": "front", "x": 150, "y": 140, "w": 160, "h": 280}]))
    d = actions.Doer(SimpleNamespace(robot=robot, people=detector), tmp_path, lambda: "en")
    assert d._people(b"jpg") == [(150, 140, 160, 280), (900, 290, 25, 30)] and asked == [True]


def test_the_vision_model_is_told_where_it_is_and_not_to_guess_the_place(tmp_path, monkeypatch):
    printer = SimpleNamespace(id="L03", name="Printer", x=2.0, y=1.0)
    told = {}
    models = SimpleNamespace(ask=lambda job, system, q, images: told.update(system=system) or '{"answer": "a person", "sure": true}')
    ck = SimpleNamespace(robot=SimpleNamespace(get=lambda key: (0.0, (2.3, 1.1, 0.0)) if key == "pose" else (0.0, None),
                                               cameras=[SimpleNamespace(role="front", x=0.1, y=0.0, z=0.07, yaw=0.0)]),
                         places=[printer], place_notes=SimpleNamespace(all=lambda: {"L03": "beside the desks"}),
                         assistant=SimpleNamespace(models=models), people=None, map_id=None, cfg=SimpleNamespace(assistant_dark=40.0))
    d = actions.Doer(ck, tmp_path, lambda: "en")
    monkeypatch.setattr(d, "_frame", lambda camera="front": (jpeg(120), 0.0), raising=False)
    assert d._look_at("t", "Anyone there?").note == "a person"
    assert "near the place called Printer (beside the desks)" in told["system"] and "7 cm" in told["system"]
    assert "do not guess what kind of place it is" in told["system"]


class DarkRoom:
    """A camera in the dark whose light is seen `late` s after it goes on, far too bright until the camera has settled."""

    def __init__(self, tmp_path, answer, late=0.6, settle=1.5, lights=True, reach=80.0, day=15.0):
        self.late, self.settle, self.reach, self.day, self.level, self.at = late, settle, reach, day, 0, 0.0
        self.set, self.asked, self.yaw = [], [], 0.0
        models = SimpleNamespace(ask=lambda job, system, q, images: self.asked.append(actions.brightness(images[0])) or answer)
        robot = SimpleNamespace(get=self.get, fresh=lambda cam, age: self.get(cam), features={"lights_front"} if lights else set(), cameras=[SimpleNamespace(role="front", x=0.1, y=0.0, z=0.3, yaw=0.0)])
        self.ck = SimpleNamespace(robot=robot, places=[], place_notes=SimpleNamespace(all=dict), assistant=SimpleNamespace(models=models),
                                  people=None, map_id=None, cfg=SimpleNamespace(assistant_dark=40.0), _light=self.light)
        self.d = actions.Doer(self.ck, tmp_path, lambda: "en")

    def light(self, which, level):
        before, self.level, self.at = self.level, level, time.monotonic()
        self.set.append(level)
        return before

    def get(self, name):
        on = time.monotonic() - self.at if self.level else -1
        level = self.day if on < self.late else self.reach + (100 * (1 - (on - self.late) / self.settle) if on < self.late + self.settle else 0)
        return time.time(), jpeg(min(level, 255)) if name == "front" else (0.0, 0.0, self.yaw) if name == "pose" else None

    def look(self, **kw):
        return self.d._look(None, P.AssistantStep(do="look", question="Is the door shut?", **kw), lambda: False, "t")


SHUT = '{"seen": true, "answer": "It is shut", "sure": true}'


@pytest.mark.parametrize(("late", "settle"), [(0.0, 0.0), (0.6, 1.5), (1.8, 2.5)])
def test_in_the_dark_the_light_goes_on_and_the_photo_waits_for_the_camera(tmp_path, late, settle):
    room = DarkRoom(tmp_path, SHUT, late, settle)
    rep = room.look()
    assert rep.result == "ok" and room.set == [255, 0]  # and off again
    assert 75 < room.asked[0] < 90, room.asked  # neither the dark picture nor the glaring one


@pytest.mark.parametrize(("question", "answer", "near", "sure"), [
    ("會議室的門是開的還是關的？", "門是開的", 0.4, False), ("會議室的門是開的還是關的？", "門是開的", 4.0, True),
    ("會議室的門是開的還是關的？", "門是關著的", 0.4, True), ("會議室的門是開的還是關的？", "門沒有開", 0.4, True), ("冰箱門有沒有關好？", "冰箱門是開的", 0.4, True),
    ("Is the door closed?", "It is open", 0.4, False), ("門口有沒有紙箱？", "沒有", 0.4, True), ("門是開的嗎？", "是開著的", None, True)])
def test_a_door_said_to_be_open_right_behind_something_may_be_of_glass(tmp_path, monkeypatch, question, answer, near, sure):
    room = DarkRoom(tmp_path, json.dumps({"seen": True, "answer": answer, "sure": True}), day=150.0)
    monkeypatch.setattr(room.d, "_gaps", lambda: {"ahead": near} if near else None)
    rep = room.d._look(None, P.AssistantStep(do="look", question=question), lambda: False, "t")
    assert (rep.result, "glass" in rep.note) == (("ok", False) if sure else ("unsure", True)), rep


def test_the_photo_of_a_way_that_is_shut_has_the_light_too(tmp_path, monkeypatch):
    room = DarkRoom(tmp_path, SHUT)
    room.ck.robot.cameras[0].id = "front"
    monkeypatch.setattr(room.d, "_wait_route", lambda stopped, note: actions.report("failed", "stuck"))
    room.ck.route, turned = SimpleNamespace(planned=[(0.0, 0.0), (0.0, 3.0)]), []  # shut on its left
    monkeypatch.setattr(room.d, "_spin", lambda by, stopped: turned.append((round(by, 2), list(room.set))))
    rep = room.d._way("t", lambda: False, "went")
    assert turned == [(1.57, [])]  # to it first, and the light after: turning puts it out
    assert room.set == [255, 0] and actions.brightness((room.d.photos / "t" / rep.photo).read_bytes()) > 60


def test_too_dark_is_never_an_answer_and_no_light_is_no_failure(tmp_path):
    for room in (DarkRoom(tmp_path, SHUT, lights=False), DarkRoom(tmp_path, SHUT, reach=16.0)):  # none; one that does not reach
        rep = room.look()
        assert (rep.result, rep.reason, rep.note) == ("unsure", "too_dark", "Too dark to tell.") and room.asked == []
    room = DarkRoom(tmp_path, SHUT)
    assert room.look(lamp=False).reason == "too_dark" and room.set == []  # told not to
    room = DarkRoom(tmp_path, SHUT, day=120.0)
    assert room.look().result == "ok" and room.set == []  # bright enough


def test_whether_the_lights_are_on_is_seen_without_the_robots_own(tmp_path):
    asks = P.AssistantStep(do="look", question="有沒有人忘了關燈？")
    room = DarkRoom(tmp_path, SHUT)
    rep = room.d._look(None, asks, lambda: False, "t")
    assert (rep.result, rep.note) == ("ok", "It is dark here: the lights are off.") and room.set == [] and room.asked == []
    room, told = DarkRoom(tmp_path, SHUT, day=120.0), []
    room.ck.assistant.models.ask = lambda job, system, q, images: told.append(q) or '{"seen": true, "answer": "They are on", "sure": true}'
    assert room.d._look(None, asks, lambda: False, "t").note == "They are on"
    assert "without the robot's own light, and the picture is light" in told[0] and room.set == []
    for q in ("Did somebody leave the lights on?", "燈還亮著嗎", "會議室的燈有沒有關", "電気は消えていますか"):
        assert actions.room_lights(q), q
    for q in ("門有沒有關", "Is the door on the right shut?", "印表機旁邊有沒有東西"):
        assert not actions.room_lights(q), q


def test_what_is_not_in_the_photo_is_no_answer_and_the_model_hears_that_it_turned(tmp_path):
    room = DarkRoom(tmp_path, '{"seen": false, "answer": "It is shut", "sure": true}', day=120.0)
    room.d.stood, room.yaw = (0.0, 0.0, 0.0), 1.57
    rep = room.look()
    assert (rep.result, rep.reason) == ("unsure", "not_in_view") and rep.found.startswith("Is the door shut? It is shut\n")
    assert "not in this photo" in rep.found and "90 degrees to the left of how it stood when it arrived" in rep.found
    assert "turn back" in actions.ADVICE[actions.REASONS[rep.reason]]


def test_the_lamp_on_a_machine_is_no_question_about_the_room():
    for q in ("印表機的燈有沒有亮？", "機器上的指示燈是亮的嗎", "電源燈有沒有亮", "Is the light on the printer on?", "Is the power light on?", "プリンターのランプはついていますか", "表示灯はついていますか"):
        assert not actions.room_lights(q), q
    for q in ("大會議室後門的燈有沒有開？", "印表機那邊的燈有沒有關", "印表機旁邊的燈還亮著嗎", "Are the lights on near the printer?", "Did somebody leave the lights on?", "会議室の電気はついていますか"):
        assert actions.room_lights(q), q


def test_glare_on_the_floor_does_not_make_a_dark_picture_bright():
    a = np.full((48, 64, 3), 12, np.uint8)
    a[40:] = 255
    out = io.BytesIO()
    Image.fromarray(a).save(out, "JPEG")
    assert actions.brightness(out.getvalue()) > 45 and actions.is_dark(out.getvalue(), 40.0)
    assert actions.too_dark(jpeg(14), 40.0) and not actions.too_dark(jpeg(35), 40.0)


def test_a_question_does_not_wait_for_start_but_what_follows_it_does(tmp_path):
    ask = {"do": "ask", "question": "Too dark here: look in the meeting room?", "options": ["yes", "no"], "default": "stop here"}
    models = Scripted([plan([{"do": "goto", "place": "desk"}, {"do": "photo"}])],
                      [json.dumps({"reply": "I cannot see it.", "steps": [ask, {"do": "goto", "place": "meeting"}]}),
                       json.dumps({"reply": "To the meeting room.", "steps": [{"do": "goto", "place": "meeting"}]})])
    robot = Robot({"photo": P.StepReport(result="unsure", found="too dark", new=True),
                   "ask": P.StepReport(result="ok", found="The person answered: yes", new=True)})
    a = make(models, robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.phase == "waiting_start")
    assert robot.done == ["goto", "photo", "ask"]  # asked at once; the meeting room only with Start
    a.stop()


def test_a_change_nobody_starts_ends_the_plan(tmp_path):
    models = Scripted([plan([{"do": "photo"}])], [json.dumps({"reply": "Further on.", "steps": [{"do": "goto", "place": "meeting"}]})])
    ended = []
    a = A.Assistant(models, Robot({"photo": P.StepReport(result="ok", found="x", new=True)}), lambda: CTX, tmp_path,
                    A.Limits(answer_s=10), ended=lambda page: ended.append((page, a.left_waiting)))
    a.limits.answer_s = 0.5
    proposed(a)
    time.sleep(0.8)
    assert a.live.state == "proposed"  # a new plan waits as long as it takes
    a.start("p1", "ann")
    assert until(lambda: a.live.phase == "waiting_start") and a.live.until
    assert until(lambda: ended) and (a.live.state, a.live.why, a.live.until) == ("stopped", "no_start", None)
    assert ended == [("p1", True)]


def test_left_waiting_on_the_way_it_goes_home_unless_asked_to_stay(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    sent = []
    ck.handle = lambda page, msg: sent.append((page, msg.t))
    ck._on_dock = lambda: False
    ck.assistant._unstarted = False
    ck.assistant.live = P.AssistantLive(steps=[], at=0, state="stopped", why="no_start")
    ck._assistant_ended("p1")
    assert sent == [("p1", "home")]
    ck.autohome.stay_until = time.time() + 60
    ck._assistant_ended("p1")
    ck.autohome.stay_until = None
    ck.teleop.take("p2")
    ck._assistant_ended("p1")  # somebody else drives
    ck.teleop.drop("p2")
    ck.assistant.live = ck.assistant.live.model_copy(update={"why": "cancelled"})
    ck._assistant_ended("p1")
    assert len(sent) == 1


def test_a_plan_that_moves_nothing_starts_without_the_controls_and_the_sentry_goes_on(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    paused, page = [], "p1"
    ck.sentry.pause = lambda why, **kw: paused.append(why)
    models = Scripted([plan([{"do": "notify", "text": "hello"}]), plan([{"do": "goto", "place": "desk"}])],
                      [json.dumps({"reply": "Going there.", "steps": [{"do": "notify", "text": "again"}, {"do": "turn", "degrees": 90}]})])
    robot = Robot({"notify": P.StepReport(result="failed", reason="no_channel")})
    ck.assistant = make(models, robot, tmp_path)
    ck.teleop.take("p2")  # somebody else drives
    proposed(ck.assistant)
    assert ck.assistant.live.hands_off
    assert ck.handle(page, P.AssistantStartMsg(t="assistant_start")).ok and paused == [] and ck.teleop.owner == "p2"
    assert until(lambda: ck.assistant.live.phase == "waiting_start") and not ck.assistant.live.hands_off  # the turn waits
    assert ck.handle(page, P.AssistantStartMsg(t="assistant_start")).error.note.code == "not_owner"
    ck.assistant.stop()
    assert until(lambda: ck.assistant.live.state == "stopped") and robot.done == ["notify"]
    proposed(ck.assistant)
    assert not ck.assistant.live.hands_off and not ck.handle(page, P.AssistantStartMsg(t="assistant_start")).ok


def test_the_dock_is_named_as_the_page_does_whatever_the_robot_calls_it(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    ck.places = [SimpleNamespace(id="home", name="Ladestation", x=0.0, y=0.0), SimpleNamespace(id="a", name="Ladestation 2", x=9.0, y=0.0)]
    ck.report_lang = lambda: "zh-TW"
    ck.assistant.lang = "zh-TW"
    assert ck._place_near(0.5, 0.0) == ck.assistant.do.nearest(0.5, 0.0) == "充電座"
    assert ck._place_near(9.0, 0.5) == "Ladestation 2"
    assert [n for n, _, _ in ck.report_where(None).landmarks] == ["充電座", "Ladestation 2"]
    models = Scripted([plan([{"do": "photo"}])])
    a = make(models, Robot(), tmp_path)
    a.plan("take a photo", "zh-TW")
    assert "長期指令" in models.asked[0][1] and "never their id" in models.asked[0][1]


def test_too_many_choices_do_not_make_an_answer_useless():
    many = [str(n) for n in range(10)]
    plan = A.checked(json.dumps({"reply": "", "steps": [{"do": "look", "question": "Which number?", "options": many},
                                                        {"do": "ask", "question": "Which one?", "options": many}]}),
                     {**CTX, "dos": [*CTX["dos"], "look", "ask"]})
    assert not plan.problem and [s.options for s in plan.steps] == [[], many[:4]], plan


LOOK = {"do": "look", "question": "What do you see?"}
SEEN = P.StepReport(result="ok", note="A desk", found="What do you see? A desk", photo="01.jpg", new=True)


def in_place(models, robot, tmp_path, light=True):
    return A.Assistant(models, robot, lambda: CTX, tmp_path, A.Limits(), still=lambda s: light)


def test_a_look_from_where_it_stands_needs_no_start_and_is_told_once(tmp_path):
    one = json.dumps({"reply": "I will look.", "steps": [LOOK], "find_out": "What is there?"})
    models, robot = Scripted([one], [json.dumps({"reply": "There is a desk.", "steps": [{"do": "home"}], "done": False, "answered": True})]), Robot({"look": SEEN})
    a = in_place(models, robot, tmp_path)
    a.say("p1", "ann", "what do you see?", "en")
    assert until(lambda: a.live.state == "done"), a.live
    assert robot.done == ["look"] and a.live.asks == 2
    assert [t.text for t in a.live.turns if t.who == "assistant"] == ["I will look.", "A desk"]


def test_in_the_dark_a_look_waits_for_start(tmp_path):
    robot = Robot({"look": SEEN})
    a = in_place(Scripted([plan([LOOK])]), robot, tmp_path, light=False)
    assert proposed(a, "what do you see?").state == "proposed" and robot.done == []


def test_what_hangs_on_a_look_is_still_thought_over_and_moving_waits_for_start(tmp_path):
    models = Scripted([plan([LOOK])], [json.dumps({"reply": "Somebody: going nearer.", "steps": [{"do": "turn", "degrees": 90}]})])
    robot = Robot({"look": SEEN})
    a = in_place(models, robot, tmp_path)
    a.say("p1", "ann", "if there is somebody, turn left", "en")
    assert until(lambda: a.live.phase == "waiting_start"), a.live
    assert robot.done == ["look"]
    a.stop()


def test_a_place_nobody_named_is_asked_about_not_gone_to(tmp_path):
    trip = plan([{"do": "goto", "place": "desk"}, LOOK, {"do": "home"}], "I will go to the desk area.")
    a = in_place(Scripted([trip, plan([], "The guard is on.")]), Robot(), tmp_path)
    assert a.plan("I turned it on, check it for me", "en").reply == "The guard is on."  # asked again
    assert "Nobody named Desk area" in a.models.asked[1][2]
    a = in_place(Scripted([trip, trip]), Robot(), tmp_path)
    got = a.plan("check it for me", "en")
    assert got.steps == [] and got.reply == "Shall I go to Desk area, or do you mean something else?"
    for said in ("is anybody at the desk?", "go to the nearest place"):
        a = in_place(Scripted([trip]), Robot(), tmp_path)
        assert [s.do for s in a.plan(said, "en").steps] == ["goto", "look", "home"]
    a = in_place(Scripted([trip]), Robot(), tmp_path)
    a.live = P.AssistantLive(steps=[], at=0, state="planning", turns=[P.AssistantTurn(at=time.time() - 20, who="assistant", text="Nobody at the desk area.")])
    assert a.plan("check it again", "en").steps  # named a moment ago


def test_it_is_told_what_a_guard_is_doing(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    assert "guard" not in ck.assistant.do.robot_now()
    at = time.mktime((2026, 1, 5, 19, 39, 0, 0, 0, -1))
    ck.guard.session = P.GuardSession(id="x", started=at, until=at + 3600, where="dock")
    ck.guard.live = P.GuardLive(session="x", where="dock", phase="watching", until=at + 3600)
    assert "standing guard on its dock since 19:39, until 20:39, nobody seen so far" in ck.assistant.do.robot_now()
    ck.guard.session.sightings = [P.GuardSighting(id="1", at=at + 60, x=0, y=0, verdict="person", by="agent")]
    ck.guard.live = ck.guard.live.model_copy(update={"until": None})
    assert "until somebody stops it, somebody seen 1 times so far, last at 19:40" in ck.assistant.do.robot_now()
    ck.guard.live = None


def test_on_its_dock_a_look_does_not_end_with_going_back_to_it(tmp_path):
    robot = Robot()
    a = A.Assistant(Scripted([plan([{"do": "look", "question": "What is there?"}, {"do": "home"}]),
                              plan([{"do": "goto", "place": "Meeting Room"}, {"do": "look", "question": "What is there?"}, {"do": "home"}])]),
                    robot, lambda: CTX, tmp_path, A.Limits(), docked=lambda: True)
    a.say("p1", "ann", "Show me what you see", "en")
    assert until(lambda: a.live.state == "proposed") and [s.do for s in a.live.steps] == ["look"]
    a.say("p1", "ann", "Go to the meeting room and look", "en")
    assert until(lambda: a.live.state == "proposed" and len(a.live.steps) == 3)


def test_after_four_photos_that_do_not_tell_it_is_told_to_look_no_more(tmp_path):
    look = {"do": "look", "question": "Is its lamp on?"}
    again = json.dumps({"reply": "Once more.", "steps": [{"do": "turn", "degrees": 20}, look]})
    models = Scripted([plan([look])], [again] * 3 + [json.dumps({"reply": "Not to be seen.", "steps": [], "done": True})] * 3)
    robot = Robot({"look": P.StepReport(result="unsure", found="cannot tell", new=True)})
    a = make(models, robot, tmp_path)
    proposed(a)
    assert a.start("p1", "ann") is None and until(lambda: a.live.state != "running", 20)
    told = [("photos that did not answer this" in user) for job, _, user in models.asked if job == "decide"]
    assert robot.done.count("look") == 4 and told[:4] == [False, False, False, True]


def test_an_answer_that_promises_to_go_has_a_step_for_it_or_is_not_given(tmp_path):
    for promise in ("我會前往二樓確認是否有人在那裡。", "I will go to the second floor and check."):
        a = make(Scripted([plan([], promise), plan([], "The second floor is not saved."), plan([], promise), plan([], promise)]), Robot(), tmp_path)
        assert a.plan("Is anybody on the second floor?", "en").reply == "The second floor is not saved."
        assert a.plan("Is anybody on the second floor?", "en").reply == A.CHAT_SAID["en"]["only_asked"]
    for fine in ("我不知道二樓在哪裡。", "是要我去印表機嗎？", "我會記住這件事。", "The robot is on its dock."):
        assert not A.PROMISES.search(fine), fine


def test_it_does_not_say_that_nothing_is_on_while_a_mode_is(tmp_path):
    none = "目前沒有任何警戒、哨兵或巡檢模式在運行。"
    now = ["near the desk, off its dock, the sentry (a mode) is on, until 12-29 06:00"]
    a = A.Assistant(Scripted([plan([], none), plan([], "哨兵開著，到 06:00。"), plan([], none)]), Robot(),
                    lambda: CTX | {"now": now[0]}, tmp_path, A.Limits())
    assert a.plan("我開好了 幫我確認", "zh-TW").reply == "哨兵開著，到 06:00。"
    now[0] = "on its dock, charging"
    assert a.plan("我開好了 幫我確認", "zh-TW").reply == none and len(a.models.asked) == 3


def test_told_to_go_home_on_its_dock_it_says_it_is_there(tmp_path):
    robot = Robot()
    a = A.Assistant(Scripted([plan([{"do": "home"}], "I will go back to the dock.")]), robot, lambda: CTX, tmp_path, A.Limits(), docked=lambda: True)
    a.say("p1", "ann", "back to the dock", "en")
    assert until(lambda: a.live.turns and a.live.turns[-1].text == "It is on its dock already.")
    assert a.live.state == "idle" and a.live.steps == [] and robot.done == []


def test_every_direction_gets_the_light_and_the_same_spot_is_not_looked_round_twice(tmp_path, monkeypatch):
    pose, light, on = [0.0, 0.0, 0.0], [0], []  # this robot puts its light out while it turns

    def set_light(which, level):
        was, light[0] = light[0], level
        return was

    ck = SimpleNamespace(_on_dock=lambda: False, _light=set_light, cfg=SimpleNamespace(assistant_dark=40.0),
                         robot=SimpleNamespace(features={"lights_front"}, get=lambda key: (0.0, tuple(pose))))
    d = actions.Doer(ck, tmp_path, lambda: "en")
    monkeypatch.setattr(actions, "SETTLE_S", 0)
    monkeypatch.setattr(d, "_steady", lambda *a: None)
    monkeypatch.setattr(d, "_frame", lambda camera="front": (jpeg(120 if light[0] else 5), ()))
    monkeypatch.setattr(d, "_spin", lambda angle, stopped: light.__setitem__(0, 0))
    monkeypatch.setattr(d, "_look_at", lambda task, q, lit=False: on.append((light[0], lit)) or actions.report("unsure", note="no printer", photo="1.jpg"))
    step = P.AssistantStep(do="look_around", question="Where is the printer?")
    assert d._look_around(None, step, lambda: False, "t").result == "unsure"
    assert on == [(255, True)] * 4 and light[0] == 0
    again = d._look_around(None, step, lambda: False, "t")
    assert again.result == "failed" and "already" in again.found and len(on) == 4
    pose[0] = 1.0  # from somewhere else, or in another task, it may show more
    assert d._look_around(None, step, lambda: False, "t").result == "unsure"
    assert d._look_around(None, step, lambda: False, "t2").result == "unsure" and len(on) == 12


def test_a_light_that_went_out_while_turning_is_put_on_again(tmp_path, monkeypatch):
    lit = []
    ck = SimpleNamespace(lights=SimpleNamespace(front=255), _light=lambda which, level: lit.append((which, level)), cfg=SimpleNamespace(assistant_dark=40.0))
    d = actions.Doer(ck, tmp_path, lambda: "en")
    monkeypatch.setattr(actions, "SETTLE_S", 0)
    monkeypatch.setattr(d, "_steady", lambda *a: None)
    monkeypatch.setattr(d, "_frame", lambda camera="front": (jpeg(5), ()))
    d._relight(lambda: False)
    ck.lights.front = 0
    d._relight(lambda: False)
    assert lit == [("front", 255)]


def test_stopped_while_planning_the_answer_still_to_come_is_dropped(tmp_path):
    go_on = threading.Event()

    def slow():
        go_on.wait(10)
        return plan([{"do": "goto", "place": "desk"}])
    a = make(Scripted([slow, plan([], "Hello")]), Robot(), tmp_path)
    a.say("p1", "ann", "go to the desk", "en")
    assert until(lambda: a.live is not None and a.live.state == "planning")
    a.stop("taken_over")  # taking the controls is no reason to drop it
    assert a.live.state == "planning"
    a.stop()
    assert a.live.state == "failed" and a.live.why == "cancelled"
    go_on.set()
    time.sleep(0.3)
    assert a.live.state == "failed" and a.live.steps == []
    assert a.say("p1", "ann", "hello", "en") is None and until(lambda: a.live.state == "idle")


def test_a_bug_while_planning_does_not_leave_it_planning(tmp_path):
    a = make(Scripted([]), Robot(), tmp_path)
    a.context = lambda: 1 / 0
    a.say("p1", "ann", "go to the desk", "en")
    assert until(lambda: a.live is not None and a.live.state == "failed") and a.live.why == "bad_answer"
