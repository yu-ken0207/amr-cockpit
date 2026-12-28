"""The list of a task with two or more things, and a sentence said while a step runs (docs/assistant.md, The list)."""
import json
import threading

import pytest
from test_assistant import CTX, Robot, Scripted, make, proposed, until

from amr_cockpit import assistant as A
from amr_cockpit import protocol as P
from amr_cockpit import todo

TWO = ["Read the sign in the meeting room", "Read the sign at the desks"]


def listed(steps, items=TWO, reply="OK"):
    return json.dumps({"reply": reply, "items": items, "steps": steps})


def visit(place, n):
    return [{"do": "goto", "place": place, "item": n}, {"do": "look", "question": "What number?", "item": n}]


def seen(what, photo="a.jpg", result="ok", reason=""):
    return P.StepReport(result=result, reason=reason, note=what, found=what, photo=photo, new=True)


SAME = json.dumps({"reply": "", "same": True})
OVER = json.dumps({"reply": "Meeting room 38, desks 15.", "done": True, "steps": []})
ROUND = [*visit("meeting", 1), *visit("desk", 2), {"do": "home"}]


def test_each_thing_gets_its_result_and_the_end_tells_them_all(tmp_path):
    models = Scripted([listed(ROUND)], [SAME, SAME, OVER])
    robot = Robot({("look", 1): seen("38", "a.jpg"), ("look", 2): seen("15", "b.jpg")})
    a = make(models, robot, tmp_path)
    assert [i.what for i in proposed(a).items] == TWO
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done")
    assert robot.done == ["goto", "look", "goto", "look", "home"]  # "same": the rest went on as planned
    assert [(i.state, i.result, i.photo) for i in a.live.items] == [("ok", "38", "a.jpg"), ("ok", "15", "b.jpg")]
    assert all(i.at for i in a.live.items) and a.live.turns[-1].text == "Meeting room 38, desks 15."
    assert "1. [ok] Read the sign in the meeting room: 38" in models.asked[-1][1] and "Every step of the plan has been done" in models.asked[-1][2]
    assert [i.state for i in next(t.plan for t in a.chats.get(a.live.chat).turns if t.plan).items] == ["ok", "ok"]  # kept with the conversation


def test_it_may_not_end_while_a_thing_has_no_result(tmp_path):
    early = json.dumps({"reply": "All done.", "done": True, "steps": []})
    models = Scripted([listed(ROUND)], [early, early, SAME, OVER])
    robot = Robot({"look": seen("38")})
    a = make(models, robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done")
    assert "These have no result" in models.asked[2][2] and "2. Read the sign at the desks" in models.asked[2][2]
    assert robot.done == ["goto", "look", "goto", "look", "home"]  # told twice, it still would have ended: the plan went on
    assert "All done." not in [t.text for t in a.live.turns]


def test_a_blocked_way_is_tried_once_more_then_the_next_thing(tmp_path):
    again = json.dumps({"reply": "Once more.", "steps": [{"do": "wait", "seconds": 1}, *ROUND]})
    models = Scripted([listed(ROUND)], [again, SAME, OVER])
    robot = Robot({("goto", 1): seen("", None, "failed", "blocked"), ("goto", 2): seen("", None, "failed", "blocked"), "look": seen("15")})
    a = make(models, robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state in ("done", "failed"))
    assert a.live.state == "done" and robot.done == ["goto", "wait", "goto", "goto", "look", "home"]
    assert [(i.state, i.reason) for i in a.live.items] == [("failed", "blocked"), ("ok", "")]


def test_what_the_task_did_not_get_to_is_marked_so(tmp_path):
    a = make(Scripted([listed(ROUND)], [SAME]), Robot({("look", 1): seen("38")}, slow={"home"}), tmp_path)
    a.do.outcomes[("goto", 2)] = P.StepReport(result="stopped", reason="taken_over")
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "stopped")
    assert [i.state for i in a.live.items] == ["ok", "undone"]


def test_a_model_marks_nothing_done_that_no_step_showed():
    items = [P.AssistantItem(what=w) for w in TWO]
    went = [(P.AssistantStep(do="look", question="?", item=1), seen("38"))]
    says = json.dumps({"items": [{"item": 1, "state": "ok", "result": "number 38"}, {"item": 2, "state": "ok", "result": "15"}, {"item": 9, "state": "ok"},
                                 {"item": 2, "state": "failed"}, {"add": "Say hello"}, {"add": "Say hello"}, "nonsense"]})
    got = todo.changed(items, says, went, "goal")
    assert [(i.what, i.state, i.result) for i in got] == [(TWO[0], "ok", "number 38"), (TWO[1], "todo", ""), ("Say hello", "todo", "")]
    assert todo.changed(items, "no json", went, "goal") == items
    assert todo.named({"items": ["only one"]}) == [] and todo.named({"items": "x"}) == []


def test_done_with_the_way_home_still_to_go_goes_home_first(tmp_path):
    models = Scripted([listed(ROUND)], [SAME, json.dumps({"reply": "Going home.", "done": True, "steps": [{"do": "home"}]}), OVER])
    robot = Robot({"look": seen("38")})
    a = make(models, robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done")
    assert robot.done == ["goto", "look", "goto", "look", "home"] and a.live.turns[-1].text == "Meeting room 38, desks 15."


class Held(Robot):
    """A robot whose first drive goes on until the test lets it end, or the plan stops it."""

    def __init__(self, outcomes=None):
        super().__init__(outcomes)
        self.arrive = threading.Event()

    def __call__(self, page, step, stopped, task):
        if step.do == "goto" and "goto" not in self.done:
            self.done.append("goto")
            while not self.arrive.wait(0.02):
                if stopped():
                    return P.StepReport(result="stopped", reason="interrupted")
            return P.StepReport(result="ok")
        return super().__call__(page, step, stopped, task)


def on_the_way(tmp_path, plan, decided, auto=False):
    models, robot = Scripted([plan], decided), Held({"look": seen("38")})
    a = make(models, robot, tmp_path)
    a.go = lambda page: a.start(page, "") is None
    live = proposed(a)
    if auto:
        a.auto("p1", live.chat, True)
    a.start("p1", "ann")
    assert until(lambda: robot.done == ["goto"])
    return a, models, robot


def test_a_thing_struck_on_the_way_does_not_stop_the_robot(tmp_path):
    a, models, robot = on_the_way(tmp_path, listed(ROUND), [
        json.dumps({"go_on": True, "reply": "Leaving the desks out.", "steps": [ROUND[1], {"do": "home"}], "items": [{"item": 2, "state": "dropped", "result": "not wanted"}]}),
        SAME, OVER])
    a.say("p1", "ann", "Leave the desks out", "en")
    assert until(lambda: a.live.items[1].state == "dropped")
    assert robot.done == ["goto"] and a.live.steps[0].status == "running" and "[The robot has not stopped: step 1" in models.asked[1][2]
    robot.arrive.set()
    assert until(lambda: a.live.state == "done") and robot.done == ["goto", "look", "home"]
    assert [i.state for i in a.live.items] == ["ok", "dropped"] and not a.live.asides


@pytest.mark.parametrize("auto", [True, False])
def test_a_thing_added_on_the_way_makes_a_list_and_waits_for_start_unless_automatic(tmp_path, auto):
    one = json.dumps({"reply": "OK", "steps": [{"do": "goto", "place": "meeting"}, {"do": "look", "question": "?"}, {"do": "home"}]})
    more = json.dumps({"go_on": True, "reply": "The desks too.", "items": [{"add": TWO[1]}], "steps": [{**ROUND[1]}, *visit("desk", 2), {"do": "home"}]})
    a, models, robot = on_the_way(tmp_path, one, [more, SAME, SAME, OVER], auto)
    a.say("p1", "ann", "The desks too", "en")
    assert until(lambda: len(a.live.items) == 2)
    assert a.live.items[0].what == "go and do it" and a.live.steps[0].item == 1 and robot.done == ["goto"]
    assert a.live.change == ("" if auto else "The desks too.")
    if not auto:  # pressed while it still drives: it goes on without a stop
        assert a.start("p1", "ann") is None and a.live.change == ""
    robot.arrive.set()
    assert until(lambda: a.live.state == "done") and robot.done == ["goto", "look", "goto", "look", "home"]


def test_nobody_presses_start_for_what_was_added(tmp_path):
    a, _, robot = on_the_way(tmp_path, listed(ROUND[:2] + [{"do": "home"}]), [
        json.dumps({"go_on": True, "reply": "The desks too.", "steps": [ROUND[1], *visit("desk", 2), {"do": "home"}]})])
    a.say("p1", "ann", "The desks too", "en")
    assert until(lambda: a.live.change == "The desks too.")
    robot.arrive.set()
    assert until(lambda: a.live.phase == "waiting_start") and robot.done == ["goto"]
    a.stop()
    assert until(lambda: a.live.state == "stopped") and a.live.change == ""


@pytest.mark.parametrize(("text", "at_once"), [("等一下", True), ("機器人停下來", True), ("wait, not there", True), ("會議室不用去了", False), ("順便看一下", False)])
def test_wait_stops_it_before_anything_is_thought_over(text, at_once):
    assert bool(A.HOLD.match(text)) is at_once


def test_the_answer_does_not_fit_the_step_so_it_stops_and_goes_on_from_there(tmp_path):
    a, models, robot = on_the_way(tmp_path, listed(ROUND), ["nonsense", SAME, SAME, SAME, OVER])
    a.say("p1", "ann", "How far is it?", "en")
    assert until(lambda: a.live.state == "done")
    assert robot.done == ["goto", "goto", "look", "goto", "look", "home"]  # the drive it broke off is made again


def test_a_long_list_has_room_for_its_steps():
    items = [f"Thing {i}" for i in range(20)]
    steps = [s for i in range(20) for s in visit("desk", i + 1)]
    got = A.checked(listed([*steps, {"do": "home", "item": 0}], items), CTX, 30)
    assert len(got.steps) == 41 and got.steps[-1].item is None and got.steps[39].item == 20 and len(got.items) == 20


def test_a_step_numbered_past_the_list_belongs_to_the_last_thing(tmp_path):
    """A model that adds one thing and counts on with each of its steps: the thing still gets its result."""
    more = json.dumps({"go_on": True, "reply": "The desks too.", "items": [{"add": TWO[1]}],
                       "steps": [ROUND[1], {"do": "goto", "place": "desk", "item": 3}, {"do": "look", "question": "?", "item": 4}, {"do": "home", "item": 5}]})
    a, models, robot = on_the_way(tmp_path, listed(visit("meeting", 1) + [{"do": "home"}], items=[]), [more, SAME, OVER], auto=True)
    a.say("p1", "ann", "The desks too", "en")
    assert until(lambda: len(a.live.items) == 2)
    robot.arrive.set()
    assert until(lambda: a.live.state == "done")
    assert [i.state for i in a.live.items] == ["ok", "ok"]


def test_an_answer_that_stops_the_step_is_used_and_not_asked_for_again(tmp_path):
    a, models, robot = on_the_way(tmp_path, listed(ROUND), [json.dumps({"go_on": False, "reply": "Going home.", "done": True, "steps": [{"do": "home"}],
        "items": [{"item": n, "state": "dropped", "result": "not wanted"} for n in (1, 2)]}), OVER], auto=True)
    a.say("p1", "ann", "Leave both, come back", "en")
    assert until(lambda: a.live.state == "done")
    assert robot.done == ["goto", "home"] and len(models.asked) == 2  # the plan and the change


@pytest.mark.parametrize("text,holds", [("先結束任務", True), ("結束", True), ("算了", True), ("cancel the task", True), ("結束後回充電座", False), ("順便看測試點", False)])
def test_ending_a_task_stops_at_once(text, holds):
    from amr_cockpit.assistant import HOLD
    assert bool(HOLD.match(text)) is holds


def test_a_task_that_was_ended_does_not_begin_again_at_its_end(tmp_path):
    drop = json.dumps({"go_on": False, "reply": "Going home.", "steps": [{"do": "home"}], "items": [{"item": n, "state": "dropped", "result": "ended"} for n in (1, 2)]})
    a, models, robot = on_the_way(tmp_path, listed(ROUND), [drop, listed(ROUND)], auto=True)
    a.say("p1", "ann", "Come back", "en")
    assert until(lambda: a.live.state == "done")
    assert robot.done == ["goto", "home"] and len(models.asked) == 2  # nothing is left to tell: not asked again


def test_a_list_with_nothing_open_gets_no_new_steps_at_its_end(tmp_path):
    robot = Robot({("look", 1): seen("38"), ("look", 2): seen("15")})
    models = Scripted([listed(ROUND)], [SAME, SAME, listed(ROUND), listed(ROUND)])  # told twice, it would still do it all again
    a = make(models, robot, tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done")
    assert robot.done == ["goto", "look", "goto", "look", "home"] and "Nothing on the list is open" in models.asked[-1][2]
    assert a.live.turns[-1].text == f"{TWO[0]}: 38\n{TWO[1]}: 15"


def test_photos_of_the_conversation_are_all_looked_at_before_it_answers(tmp_path, monkeypatch):
    monkeypatch.setitem(CTX, "dos", [*CTX["dos"], "see_photo"])
    monkeypatch.setattr(A, "checked", lambda answer, ctx, most, real=A.checked: real(answer, ctx | {"photos": ["t/1.jpg", "t/2.jpg", "t/3.jpg"]}, most))
    looks = [{"do": "see_photo", "photo": n, "question": "How many bins?"} for n in (1, 2, 3)]
    models = Scripted([listed(looks, items=[])], [json.dumps({"reply": "Four bins.", "done": True, "steps": []})])
    robot = Robot({("see_photo", 1): seen("3 bins"), ("see_photo", 2): seen("1 bin"), ("see_photo", 3): seen("none", result="unsure", reason="not_in_view")})
    a = make(models, robot, tmp_path)
    a.say("p1", "ann", "How many bins did you see?", "en")
    assert until(lambda: a.live.state == "done")
    assert robot.done == ["see_photo"] * 3 and len(models.asked) == 2  # the plan, then one answer for all
    assert all(x in models.asked[1][2] for x in ("3 bins", "1 bin", "Drive nowhere"))


def held(tmp_path, decided=(SAME, SAME, OVER), first="Wait"):
    a, models, robot = on_the_way(tmp_path, listed(ROUND), list(decided), auto=True)
    a.say("p1", "ann", first, "en")
    assert until(lambda: a.live.phase == "held") and a.live.state == "running"
    robot.arrive.set()  # the next drive arrives
    return a, models, robot


def test_told_to_wait_it_stands_until_told_to_go_on(tmp_path):
    a, models, robot = held(tmp_path)
    a.say("p1", "ann", "wait", "en")
    assert not until(lambda: a.live.phase != "held", 1.5) and len(models.asked) == 1 and robot.done == ["goto"]
    a.say("p1", "ann", "Go on", "en")
    assert until(lambda: a.live.state == "done")
    assert robot.done == ["goto", "goto", "look", "goto", "look", "home"]  # the step it was at, once more, then the rest
    assert [i.state for i in a.live.items] == ["ok", "ok"] and "Going on." in [t.text for t in a.live.turns]


def test_a_question_while_it_waits_is_answered_and_it_stands_on(tmp_path):
    a, models, robot = held(tmp_path, [json.dumps({"reply": "On the way to the meeting room.", "same": True}), SAME, SAME, OVER])
    a.say("p1", "ann", "Where are you?", "en")
    assert until(lambda: len(models.asked) == 2 and a.live.phase == "held") and "because they told it to wait" in models.asked[1][2]
    assert robot.done == ["goto"] and a.live.turns[-1].text == "On the way to the meeting room."
    a.say("p1", "ann", "continue", "en")
    assert until(lambda: a.live.state == "done") and robot.done[-1] == "home"


def test_something_else_said_while_it_waits_is_done(tmp_path):
    a, models, robot = held(tmp_path, [json.dumps({"reply": "Going home.", "steps": [{"do": "home"}],
                                                   "items": [{"item": n, "state": "dropped", "result": "not wanted"} for n in (1, 2)]})])
    a.say("p1", "ann", "Leave it, go home", "en")
    assert until(lambda: a.live.state == "done") and robot.done == ["goto", "home"]


def test_a_stop_while_it_waits_ends_the_task(tmp_path):
    a, models, robot = held(tmp_path)
    a.stop()
    assert until(lambda: a.live.state == "stopped") and robot.done == ["goto"]


@pytest.mark.parametrize("text,on", [("繼續", True), ("繼續吧", True), ("好，繼續", True), ("可以繼續了", True), ("你可以繼續了", True), ("好了", True), ("機器人，繼續", True), ("go on", True), ("You can continue now", True),
                                     ("好", False), ("繼續等", False), ("不要繼續", False), ("繼續往會議室", False), ("ok", False)])
def test_what_counts_as_going_on(text, on):
    from amr_cockpit import holding
    assert holding.is_go_on(text) is on


def test_a_way_that_is_shut_is_shown_and_a_photo_taken_too(tmp_path):
    shut = seen("", "ahead.jpg", "failed", "blocked")
    models = Scripted([listed([{"do": "goto", "place": "meeting"}, {"do": "photo"}, {"do": "home"}], items=[])],
                      [json.dumps({"reply": "Not that way.", "steps": [{"do": "photo"}, {"do": "home"}]})])
    a = make(models, Robot({"goto": shut, "photo": P.StepReport(result="ok", note="took a photo", photo="b.jpg")}), tmp_path)
    proposed(a)
    a.start("p1", "ann")
    assert until(lambda: a.live.state == "done")
    shown = [(t.text, t.photo.split("/")[-1]) for t in a.live.turns if t.photo]
    assert shown[0][0].startswith("No way to") and [p for _, p in shown] == ["ahead.jpg", "b.jpg"]


def test_a_question_the_photos_answer_does_not_stop_the_robot(tmp_path, monkeypatch):
    monkeypatch.setitem(CTX, "dos", [*CTX["dos"], "see_photo"])
    monkeypatch.setattr(A, "checked", lambda answer, ctx, most, real=A.checked: real(answer, ctx | {"photos": ["t/1.jpg"]}, most))
    monkeypatch.setattr(A.Assistant, "_told", lambda self, chat, upto=0, real=A.Assistant._told: real(self, chat, upto) | {"photos": ["s/1.jpg", "t/1.jpg"]})
    a, models, robot = on_the_way(tmp_path, listed(ROUND), [json.dumps({"reply": "Three bins."}), SAME, SAME, OVER], auto=True)
    robot.outcomes["see_photo"] = seen("3")
    a.say("p1", "ann", "How many bins did you see?", "en")
    assert until(lambda: a.live.turns[-1].text == "Three bins.")
    assert a.live.steps[0].status == "running" and "photo 2: 3" in models.asked[1][2] and "photo 1:" not in models.asked[1][2] and not a.live.asides
    robot.arrive.set()
    assert until(lambda: a.live.state == "done") and [i.state for i in a.live.items] == ["ok", "ok"]


def test_an_answer_that_cannot_be_used_is_asked_for_once_more(tmp_path):
    models = Scripted(["no json", json.dumps({"reply": "Here I am.", "steps": []})])
    a = make(models, Robot(), tmp_path)
    a.say("p1", "ann", "Where are you?", "en")
    assert until(lambda: a.live.turns[-1].text == "Here I am.") and "could not be used" in models.asked[1][2]


def test_a_place_heard_wrong_is_asked_back_by_its_sound(tmp_path):
    none = json.dumps({"reply": "“Meatinc rum” is not saved.", "not_saved": True, "steps": []})
    for place, says in (("Meeting room", "Do you mean “Meeting room”?"), ("", "“Meatinc rum” is not saved."), ("The moon", "“Meatinc rum” is not saved.")):
        models = Scripted([none])
        models.script["listen"] = [json.dumps({"place": place})]
        a = make(models, Robot(), tmp_path / (place or "none"))
        a.say("p1", "ann", "Go to the meatinc rum", "en")
        assert until(lambda: a.live.state == "idle" and a.live.turns[-1].who == "assistant") and a.live.turns[-1].text == says
        assert not a.live.steps and "Meeting room" in models.asked[-1][1]


@pytest.mark.parametrize("text,seen_it", [("你剛剛看到幾個垃圾桶", True), ("你看到幾個垃圾桶", True), ("有看到人嗎", True), ("How many bins did you see?", True), ("去看有沒有人", False),
                                          ("去會議室看到幾個人回來跟我說", False), ("繼續", False), ("印表機還有多遠", False)])
def test_what_asks_about_things_seen(text, seen_it):
    assert bool(A.SEEN.search(text) and not A.SEEN_NOT.search(text)) is seen_it
