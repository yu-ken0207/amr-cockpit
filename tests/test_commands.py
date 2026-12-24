"""Slash commands in the assistant's drawer (commands.py): done as they say, without a model or Start."""
import json

import pytest

from amr_cockpit import commands
from amr_cockpit import models as M
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit
from test_assistant import Robot, Scripted, until


@pytest.fixture
def ck(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    ck.start()
    assert until(lambda: ck.map is not None and any(p.id == "printer" for p in ck.places) and ck.robot.get("status")[1] is not None)
    robot = Robot({"photo": P.StepReport(result="ok", photo="01.jpg")})
    robot.let_go, robot.robot_now = lambda *a: None, lambda: "on its dock"
    ck.assistant.do, ck.assistant.models = robot, Scripted()
    yield ck
    ck.close()


def send(ck, name, arg="", me="p1", lang="en"):
    return ck.handle(me, P.AssistantCommandMsg(t="assistant_command", name=name, arg=arg, lang=lang))


def last(ck):
    return ck.assistant.live.turns[-1].text


def test_the_list_is_what_this_robot_can_do(ck):
    got = {c.name: c for c in commands.listing(ck)}
    assert {"go", "home", "stop", "sentry", "photo", "say", "status", "clear", "model", "chime"} <= set(got)
    assert "look" not in got and "patrol" not in got  # no vision model, no route on this map
    assert ("printer", "Printer") in [(c.id, c.name) for c in got["go"].choices] and "home" not in [c.id for c in got["go"].choices]
    assert got["chime"].line and got["chime"].arg == "text" and got["chime"].optional  # the adapter's own, by itself
    ck.models.can_look = lambda: True
    ck.robot.features = frozenset(ck.robot.features - {"speech", "docking"})
    names = [c.name for c in commands.listing(ck)]
    assert "look" in names and "say" not in names and "home" not in names


def test_it_is_done_at_once_and_no_model_is_asked(ck):
    for name, arg, did, goal in (("go", "printer", "goto", "/go Printer"), ("GO", "printer", "goto", "/go Printer"),
                                 ("photo", "", "photo", "/photo"), ("say", "hello", "speak", "/say hello"), ("home", "", "home", "/home")):
        ck.assistant.do.done.clear()
        assert send(ck, name, arg).ok
        assert until(lambda: ck.assistant.live.state == "done") and ck.assistant.do.done == [did]
        assert ck.assistant.live.goal == goal
    assert ck.assistant.models.asked == []
    assert any(t.photo and t.text == "Photo taken." for t in ck.assistant.live.turns)


def test_what_does_not_fit_is_answered_and_nothing_moves(ck):
    for name, arg, says in (("fly", "", "no command /fly"), ("go", "Print", 'no "Print"'), ("go", "", "needs something"), ("say", "", "needs something")):
        assert send(ck, name, arg).ok and says in last(ck), name
    assert ck.assistant.do.done == [] and ck.teleop.owner is None
    ck.teleop.take("p2")
    assert send(ck, "go", "printer").error.note.code == "not_owner" and ck.assistant.do.done == []
    ck.teleop.drop("p2")
    ck.handle("p2", P.EStopMsg(t="estop"))
    res = send(ck, "go", "printer")
    assert res.what == "assistant_command" and res.error.note.code == "estop_active"
    assert ck.assistant.live.state == "idle" and ck.assistant.do.done == []
    assert send(ck, "status").ok and "Battery" in last(ck)  # nothing it needs the robot for


def test_a_running_task_goes_on_until_stop_and_hears_a_sentence(ck):
    ck.assistant.do.slow = {"goto"}
    send(ck, "go", "printer")
    assert until(lambda: ck.assistant.do.done == ["goto"])
    send(ck, "home")
    assert "/stop ends it first" in last(ck) and ck.assistant.live.state == "running"
    send(ck, "status", lang="zh-TW")
    assert "執行助理的任務中" in last(ck) and ck.assistant.live.state == "running"
    old, new = ck.assistant.live.chat, send(ck, "clear").chat  # another conversation; the task goes on in its own
    assert new != old and ck.assistant.live.chat == old and ck.assistant.live.state == "running"
    ck.teleop.drop("p1")
    assert ck.handle("p2", P.AssistantCommandMsg(t="assistant_command", name="stop", chat=new)).ok  # anyone's, from anywhere
    assert ck.assistant.chats.get(new).turns[-1].text == "Stopped."
    assert until(lambda: ck.assistant.live.state == "stopped")
    send(ck, "stop")
    assert last(ck) == "Nothing was running."
    send(ck, "clear")
    assert (ck.assistant.live.turns, ck.assistant.live.steps, ck.assistant.live.state) == ([], [], "idle")

    ck.assistant.do.done.clear()
    ck.assistant.models.script["decide"] = [json.dumps({"reply": "Going home.", "steps": [{"do": "home"}]})]
    send(ck, "go", "printer")
    assert until(lambda: ck.assistant.do.done == ["goto"])
    ck.assistant.say("p1", "ann", "no, go home", "en")  # as during any plan
    assert until(lambda: ck.assistant.live.state == "done") and ck.assistant.do.done == ["goto", "home"]
    ck.assistant.do.done.clear()
    ck.assistant.do.slow = set()
    ck.assistant.do.outcomes["goto"] = P.StepReport(result="failed", reason="blocked")
    send(ck, "go", "printer")
    assert until(lambda: ck.assistant.live.state == "failed") and ck.assistant.live.why == "blocked"
    assert [j for j, *_ in ck.assistant.models.asked] == ["decide"]  # only for what was said


def test_stop_ends_what_the_assistant_did_not_start(ck):
    ended = []
    ck.patrol.end = lambda: ended.append("patrol")
    type(ck.patrol).live, was = property(lambda self: object()), type(ck.patrol).__dict__.get("live")
    try:
        assert commands.stop(ck, "p2") and ended == ["patrol"]
    finally:
        if was is None:
            del type(ck.patrol).live
        else:
            type(ck.patrol).live = was


def test_models_are_named_and_an_own_action_gets_its_value(ck, monkeypatch):
    monkeypatch.setattr(ck.models, "job", lambda j: M.Model("u", f"m-{j}") if j != "look" else None)
    send(ck, "model")
    assert last(ck) == "Planning: m-plan\nDeciding: m-decide\nLooking: none" and ck.assistant.live.turns[-1].opens == "models"
    r = MockAdapter()
    assert commands.own_args(r, "chime", {"": "3"}) == {"n": 3} and commands.own_args(r, "chime", {"n": 2}) == {"n": 2}
    with pytest.raises(ValueError):
        commands.own_args(r, "chime", {"": "many"})


@pytest.mark.parametrize("lang, want", [("en", "Battery 81%, charging on its dock, doing nothing."), ("zh-TW", "電量 81%，在充電座上充電，沒有任務。")])
def test_the_status_in_words(ck, lang, want):
    assert until(lambda: ck._on_dock())
    got = commands.status(ck, lang)
    assert got.split("%")[1] == want.split("%")[1]
    assert set(commands.TEXT["en"]) == set(commands.TEXT["zh-TW"]) == set(commands.TEXT["ja"])
