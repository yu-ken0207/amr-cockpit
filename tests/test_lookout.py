"""The lookout (lookout.py): what is noticed beside the assistant's task, how the task waits, and how it goes on."""
import json
import math
import sys
import time

import pytest

from amr_cockpit import lookout as lo
from amr_cockpit import models as M
from amr_cockpit import protocol as P
from amr_cockpit import sentry as sn
from amr_cockpit.adapters import mock
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit

GO = [{"do": "goto", "place": "printer"}]
ROUND = [*GO, {"do": "home"}]


class Eyes:
    """Models that plan GO, and see what the test says: `sees(kind, whole)` -> yes, no, unsure, for smoke or somebody down."""

    def __init__(self, ck, sees, steps=GO, items=()):
        self.ck, self.sees, self.steps, self.items = ck, sees, steps, list(items)
        self.asked: list[tuple[str, bool, bool]] = []  # smoke or down, of the whole picture, while the robot moved
        self.size = None

    def __call__(self, job, system, user, images=None):
        if job in ("plan", "decide"):
            return json.dumps({"reply": "OK", "items": self.items, "steps": self.steps} if job == "plan" else {"reply": "OK", "steps": [], "done": True})
        if "box_2d" in system:
            return json.dumps({"found": True, "box_2d": [450, 400, 600, 600]})
        if job != M.WATCH:
            return json.dumps({"answer": "72", "sure": True, "seen": True})
        kind = "smoke" if user in sn.SMOKE_Q.values() else "down"
        whole = images[0] == self.ck.robot.get("front")[1] or sn.Image.open(sn.io.BytesIO(images[0])).size == self.size
        self.asked.append((kind, whole, self.ck.route.progress is not None))
        return json.dumps({"answer": self.sees(kind, whole), "note": "there"})


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(lo, "PAUSE_S", 0.2)
    monkeypatch.setattr(lo, "SETTLE_S", 0.3)
    monkeypatch.setattr(mock, "PLACES", [("printer", "Printer", 4.5, 1.2, 0.0), ("meeting", "Meeting room", 4.5, 2.0, 0.0)])  # short ways


@pytest.fixture
def cockpit(tmp_path, quick):
    made = []

    def make(sees, steps=GO, items=()):
        robot = MockAdapter()
        ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", assistant_url="http://192.0.2.1/v1", assistant_model="m",
                            assistant_look={"model": "m"}), robot)
        made.append(ck)
        ck.sent = []
        ck.alerts.channels.post = lambda mention, message, image=None: ck.sent.append((mention, message, image))
        ck.alerts.channels.ready = lambda: True
        ck.start()
        until(lambda: ck.map is not None and robot.get("pose")[1] is not None and robot.get("front")[1] is not None, 15)
        ck.eyes = ck.models.ask = Eyes(ck, sees, steps, items)
        ck.eyes.size = sn.Image.open(sn.io.BytesIO(robot.get("front")[1])).size
        assert ck.teleop.take("p1")
        return ck
    yield make
    for ck in made:
        ck.close()


def until(f, s=60.0):
    end = time.monotonic() + s
    while not f() and time.monotonic() < end:
        time.sleep(0.05)
    return f()


def go(ck, text="go and look", chat=True):
    """The task said and started."""
    ck.assistant.view("p1", ck.assistant.chats.new() if chat else "")
    assert ck.assistant.say("p1", "ann", text, "en") is None
    assert until(lambda: ck.assistant.live.state == "proposed", 10), ck.assistant.live
    assert ck.assistant.start("p1", "ann") is None


def ended(ck, s=120):
    assert until(lambda: ck.assistant.live.state not in ("running", "planning"), s), ck.assistant.live
    return ck.assistant.live


def said(ck):
    return "\n".join(t.text for t in ck.assistant.live.turns if t.who == "assistant")


def tell(ck, then):
    return ck.handle("p1", P.AssistantHoldMsg(t="assistant_hold", then=then))


def moving(ck):
    return ck.route.progress is not None


def test_nothing_seen_changes_nothing_and_it_watches_only_off_the_dock(cockpit):
    ck = cockpit(lambda kind, whole: "no", ROUND)
    before = ck.robot.store.viewers["page"]
    time.sleep(1.0)
    assert ck.eyes.asked == []  # no task
    go(ck)
    docked = []
    while ck.assistant.live.state == "running":
        if ck._on_dock():
            docked.append(ck.robot.store.viewers["page"])
        time.sleep(0.02)
    live = ended(ck)
    assert live.state == "done" and [s.status for s in live.steps] == ["ok", "ok"] and ck.sent == []
    assert {k for k, *_ in ck.eyes.asked} == {"smoke", "down"} and len(ck.eyes.asked) >= 6
    assert docked.count(before) >= len(docked) - 30  # let go within a moment of being on the dock
    assert until(lambda: ck.robot.store.viewers["page"] == before, 2)
    n = len(ck.eyes.asked)
    time.sleep(1.0)
    assert len(ck.eyes.asked) == n


def test_smoke_is_told_at_once_and_the_task_goes_on_when_told_to(cockpit):
    ck = cockpit(lambda kind, whole: "yes" if kind == "smoke" else "no", ROUND)
    go(ck)
    assert until(lambda: ck.assistant.live.hold is not None), said(ck)
    at, hold = ck._pose(), ck.assistant.live.hold
    assert hold.kind == "smoke" and hold.where and hold.until - hold.since == lo.GUARD_S and ck.assistant.live.state == "running"
    mention, message, image = ck.sent[0]
    assert mention and "smoke" in message["title"] and image and hold.where in message["data"].values() and hold.where in message["title"].lower()
    assert until(lambda: "on hold" in said(ck), 5) and "notification has been sent" in said(ck)
    inc = ck.incidents.store.all()[0]
    assert (inc.kind, inc.source, inc.ref, inc.state) == ("smoke_fire", "assistant", ck.assistant.live.task, "open")
    assert ck._incident_photo(inc)
    time.sleep(1.5)
    assert ck._pose() == pytest.approx(at, abs=0.05) and not moving(ck)  # it stays, and drives no nearer
    assert [c.tag for c in ck.assistant.chats.listing(live=ck.assistant.live)] == ["waiting"]
    assert tell(ck, "continue") is None
    live = ended(ck)
    assert live.state == "done" and [s.status for s in live.steps] == ["ok", "ok"] and live.hold is None
    assert [m for m, *_ in ck.sent].count(True) == 1  # not again for the same smoke but, at most, briefly
    assert ck.incidents.store.all()[0].state == "taken"
    assert not tell(ck, "continue").ok  # nothing waits any more


@pytest.mark.parametrize("what", ["smoke", "down"])
def test_a_no_on_the_still_picture_lets_the_drive_go_on_by_itself(cockpit, what):
    yes = []

    def sees(kind, whole):
        if kind == what and not yes:
            yes.append(1)
            return "yes"
        return "no"
    ck = cockpit(sees)
    go(ck)
    live = ended(ck)
    assert yes and live.state == "done" and [s.status for s in live.steps] == ["ok"] and ck.sent == []
    assert ck.incidents.store.all() == [] and "smoke" not in said(ck).lower()


def test_what_was_none_is_not_asked_about_again_from_about_there(cockpit):
    ck = cockpit(lambda kind, whole: "no")
    seen = lo.Seen("smoke", b"", (1.0, 1.0, 0.0))
    ck.lookout._none(seen, (1.2, 1.0, 0.0))
    assert ck.lookout._seen_to("smoke", (2.0, 1.0, 0.3), 0) and not ck.lookout._seen_to("smoke", (2.0, 1.0, 1.5), 0)  # looking elsewhere
    assert not ck.lookout._seen_to("smoke", (6.0, 1.0, 0.0), 0) and not ck.lookout._seen_to("person_down", (1.0, 1.0, 0.0), 0)
    ck.lookout._none(lo.Seen("person_down", b"", (1.0, 1.0, 0.0), sides=(1,)), (1.0, 1.0, 0.0))
    assert ck.lookout._seen_to("person_down", (1.5, 1.0, 0.0), 1) and not ck.lookout._seen_to("person_down", (1.5, 1.0, 0.0), 0)
    assert not ck.lookout._seen_to("person_down", (3.0, 1.0, 0.0), 1)  # nearer: worth asking again


def test_somebody_told_about_is_left_out_only_where_they_are_in_the_picture(cockpit):
    ck = cockpit(lambda kind, whole: "no")
    ck.lookout._keep_place("person_down", (4.0, 2.0, 0.0), lying=True)
    assert ck.lookout._seen_to("person_down", (1.0, 0.0, 0.0), 0) and not ck.lookout._seen_to("person_down", (1.0, 0.0, 0.0), 1)  # to the left
    assert not ck.lookout._seen_to("person_down", (1.0, 0.0, math.pi), 0) and not ck.lookout._seen_to("smoke", (1.0, 0.0, 0.0), 0)


def test_somebody_lying_is_faced_from_three_metres(cockpit, monkeypatch):
    ck = cockpit(lambda kind, whole: "yes" if kind == "down" else "no", ROUND)
    spot = []

    def where(jpg):  # where the scene has them: 4.5 m ahead of where the robot was first
        x, y, yaw = ck._pose()
        if not spot:
            spot.append((x + 4.0 * math.cos(yaw + 0.1), y + 4.0 * math.sin(yaw + 0.1)))
        return lo.wrap(math.atan2(spot[0][1] - y, spot[0][0] - x) - yaw), math.dist(spot[0], (x, y))
    monkeypatch.setattr(ck.lookout, "_where", where)
    go(ck)
    assert until(lambda: ck.assistant.live.hold is not None), said(ck)
    x, y, yaw = ck._pose()
    assert ck.assistant.live.hold.kind == "person_down" and 2.6 < math.dist(spot[0], (x, y)) < 3.4
    assert abs(lo.wrap(math.atan2(spot[0][1] - y, spot[0][0] - x) - yaw)) < 0.25
    assert ("down", True, False) in ck.eyes.asked  # of the whole picture, standing still
    assert tell(ck, "home") is None
    live = ended(ck)
    assert (live.state, live.why) == ("stopped", "sent_home") and ck._on_dock()
    assert [(s.do, s.status) for s in live.steps] == [("goto", "stopped"), ("home", "skipped"), ("home", "ok")]
    assert "0 of 2 steps" in said(ck)


def test_the_same_spot_doubted_twice_is_told_as_perhaps(cockpit, monkeypatch):
    monkeypatch.setattr(lo, "MAYBE_S", 1.0)
    ck = cockpit(lambda kind, whole: "no")
    jpg = ck.robot.get("front")[1]
    ck.assistant.live = P.AssistantLive(goal="go", steps=[], at=0, state="running", task="20260101-000000")
    seen = lambda x, y, yaw, side=1: lo.Seen("person_down", jpg, (x, y, yaw), sides=(side,), note="legs")  # noqa: E731
    w = ck.lookout
    w._none(seen(1.0, 1.0, 0.0), None)
    w._none(seen(2.0, 1.0, math.pi / 2), None)  # looking elsewhere
    assert ck.sent == [] and len(w.doubted) == 2
    w._none(seen(2.2, 1.0, 0.0), None)  # nearer, the same way
    assert [m for m, *_ in ck.sent] == [False] and "perhaps" in ck.sent[0][1]["title"] and ck.incidents.store.all() == []
    assert w.doubted == [] and [p.kind for p in w.known] == ["person_down"]


def test_somebody_at_the_edge_is_looked_at_again_facing_them(cockpit):
    seen = []

    def sees(kind, whole):  # yes in passing, not in the same part standing still, but yes once it faces them
        if kind == "down":
            seen.append(whole)
        return "yes" if kind == "down" and len(seen) != 2 else "no"
    ck = cockpit(sees)
    go(ck)
    assert until(lambda: ck.assistant.live.hold is not None), said(ck)
    assert ck.assistant.live.hold.kind == "person_down" and seen[:4] == [False, False, False, True]


def test_somebody_seen_only_enlarged_is_told_as_perhaps(cockpit, monkeypatch):
    monkeypatch.setattr(lo, "MAYBE_S", 1.0)
    ck = cockpit(lambda kind, whole: "yes" if kind == "down" and not whole and not ck.sent else "no")
    go(ck)
    assert ended(ck).state == "done" and [m for m, *_ in ck.sent] == [False] and "may be lying" in said(ck)


def test_in_the_dark_the_second_look_has_the_light_on_and_it_is_back_before_anybody_is_waited_for(cockpit, monkeypatch):
    monkeypatch.setattr(lo, "MAYBE_S", 1.0)
    lit, seen = [], []
    monkeypatch.setattr("amr_cockpit.actions.is_dark", lambda jpg, dark: True)
    ck = cockpit(lambda kind, whole: "no" if kind == "smoke" else seen.append(ck.level) or ("no" if ck.sent or len(seen) > 1 and whole else "yes"))
    ck.level = 0

    def light(which, level):
        was, ck.level = ck.level, level
        lit.append((which, level))
        return was
    monkeypatch.setattr(ck, "_light", light)
    monkeypatch.setattr(ck.lookout, "_turn", lambda by: setattr(ck, "level", 0))  # it goes out as it turns
    fresh, taken = ck.robot.fresh, []
    monkeypatch.setattr(ck.robot, "fresh", lambda cam, age: (taken.append(ck.level) if sys._getframe(1).f_code is lo.Lookout._picture.__code__ else None) or fresh(cam, age))
    go(ck)
    assert until(lambda: len(lit) >= 2, 40), said(ck)
    assert lit[:2] == [("front", 255), ("front", 0)]
    assert until(lambda: ck.assistant.live.hold is not None, 40) and ck.level == 0
    assert len(taken) >= 2 and set(taken) == {255}  # every one, though it went out in between
    assert ended(ck).state == "done"


def perhaps(ck):
    """Somebody lies there perhaps: how the scene answers until it was told."""
    return lambda kind, whole: "no" if kind == "smoke" or ck and ck[0].sent else "unsure" if whole else "yes"


def test_not_sure_after_the_second_look_waits_a_little_and_goes_on(cockpit, monkeypatch):
    monkeypatch.setattr(lo, "MAYBE_S", 2.0)
    cks = []
    ck = cockpit(perhaps(cks))
    cks.append(ck)
    go(ck)
    assert until(lambda: ck.assistant.live.hold is not None), said(ck)
    hold, at = ck.assistant.live.hold, ck._pose()
    assert (hold.kind, hold.sure, hold.until - hold.since) == ("person_down", False, 2.0) and not any(w in hold.where for w in (" up ", " left ", "right"))
    time.sleep(1.0)
    assert ck._pose() == pytest.approx(at, abs=0.05) and not moving(ck)
    live = ended(ck)
    assert live.state == "done" and [s.status for s in live.steps] == ["ok"] and len(ck.sent) == 1
    mention, message, image = ck.sent[0]
    assert not mention and "perhaps" in message["title"] and "waits" in message["title"] and image and ck.incidents.store.all() == []
    assert "may be lying" in said(ck) and "Nobody answered" in said(ck) and "The task goes on" in said(ck)


@pytest.mark.parametrize("then", ["home", "continue"])
def test_a_perhaps_is_answered_like_a_sure_one(cockpit, then):
    cks = []
    ck = cockpit(perhaps(cks), ROUND)
    cks.append(ck)
    go(ck)
    assert until(lambda: ck.assistant.live.hold is not None), said(ck)
    assert tell(ck, then) is None
    live = ended(ck)
    assert (live.state, live.why) == (("stopped", "sent_home") if then == "home" else ("done", "")) and ck._on_dock()


def test_told_to_wait_at_a_perhaps_it_stays_until_go_on(cockpit, monkeypatch):
    monkeypatch.setattr(lo, "MAYBE_S", 3.0)
    cks = []
    ck = cockpit(perhaps(cks))
    cks.append(ck)
    go(ck)
    assert until(lambda: ck.assistant.live.hold is not None), said(ck)
    at = ck._pose()
    ck.assistant.say("p1", "ann", "wait", "en")
    assert until(lambda: ck.assistant.live.phase == "held", 5) and ck.assistant.live.hold is None
    time.sleep(4.0)
    assert ck.assistant.live.phase == "held" and ck._pose() == pytest.approx(at, abs=0.05) and "Nobody answered" not in said(ck)
    ck.assistant.say("p1", "ann", "go on", "en")
    assert ended(ck).state == "done"


def test_a_fixed_thing_marked_there_holds_nothing_up(cockpit):
    ck = cockpit(lambda kind, whole: "yes" if kind == "down" and not ck.sent else "no")
    ck.sentry_store.marked = lambda *a: True
    go(ck)
    live = ended(ck)
    assert live.state == "done" and [m for m, *_ in ck.sent] == [False] and "fixed thing" in said(ck)


def test_nobody_answers_and_it_goes_back_to_its_dock(cockpit, monkeypatch):
    monkeypatch.setattr(lo, "GUARD_S", 2.0)
    ck = cockpit(lambda kind, whole: "yes" if kind == "smoke" else "no",
                 [{"do": "goto", "place": "printer", "item": 1}, {"do": "goto", "place": "meeting", "item": 2}, {"do": "home"}], ["the printer", "the meeting room"])
    go(ck)
    assert until(lambda: ck.assistant.live.hold is not None) and [i.state for i in ck.assistant.live.items] == ["todo", "todo"]
    live = ended(ck)
    assert [i.state for i in live.items] == ["undone", "undone"]
    assert (live.state, live.why) == ("failed", "nobody_came") and ck._on_dock() and "Nobody answered" in said(ck)
    assert [m for m, *_ in ck.sent] == [True, True] and "nobody came" in ck.sent[1][1]["title"]
    assert ck.incidents.store.all()[0].state == "open"  # the robot never says it is over


def test_an_automatic_task_tells_all_the_same_and_so_does_one_with_messages_off(cockpit):
    ck = cockpit(lambda kind, whole: "yes" if kind == "smoke" else "no")
    ck.assistant.limits = ck.assistant.limits.model_copy(update={"tell": False})
    chat = ck.assistant.chats.new()
    ck.assistant.view("p1", chat)
    ck.assistant.auto("p1", chat, True)
    ck.assistant.say("p1", "ann", "go and look", "en", chat)
    assert until(lambda: ck.assistant.live.hold is not None), ck.assistant.live
    assert [m for m, *_ in ck.sent] == [True]


def test_stop_the_emergency_stop_and_driving_by_hand_end_it_as_ever(cockpit):
    for kind, why in ((P.AssistantStopMsg(t="assistant_stop"), "cancelled"), (P.EStopMsg(t="estop"), "estop"),
                      (P.AssistantSayMsg(t="assistant_say", text="end the task", lang="en"), "cancelled"), (P.KeysMsg(t="keys", up=True), "taken_over")):
        ck = cockpit(lambda kind, whole: "yes" if kind == "smoke" else "no")
        go(ck)
        assert until(lambda: ck.assistant.live.hold is not None), ck.assistant.live
        ck.handle("p1", kind)
        live = ended(ck, 5)
        assert (live.state, live.why, live.hold) == ("stopped", why, None) and not moving(ck)
        assert live.steps[-1].status == "stopped"  # and it goes nowhere by itself
        assert len(ck.sent) == 1
        ck.teleop.release_estop()  # else it holds in the next one, which starts on the same data


def test_what_is_said_while_it_waits(cockpit):
    ck = cockpit(lambda kind, whole: "yes" if kind == "smoke" else "no")
    go(ck)
    assert until(lambda: ck.assistant.live.hold is not None), ck.assistant.live
    ck.assistant.say("p1", "ann", "what is the time", "en")
    assert until(lambda: "first" in said(ck), 5) and ck.assistant.live.hold is not None  # it does not drive off for it
    ck.assistant.say("p1", "ann", "go on", "en")
    assert until(lambda: ck.assistant.live.hold is None, 5)
    live = ended(ck)  # the first sentence is heard now, and the script ends the task there
    assert live.state == "done"


def test_smoke_while_it_was_told_to_wait(cockpit):
    """It stands because somebody said so: seen to all the same, and "go on with the task" is for both."""
    see = []
    ck = cockpit(lambda kind, whole: "yes" if kind == "smoke" and see else "no")
    go(ck)
    assert until(lambda: moving(ck))
    ck.assistant.say("p1", "ann", "wait", "en")
    assert until(lambda: ck.assistant.live.phase == "held", 5) and ck.assistant.live.hold is None
    see.append(1)
    assert until(lambda: ck.assistant.live.hold is not None, 15) and [m for m, *_ in ck.sent] == [True]
    tell(ck, "continue")
    assert ended(ck).state == "done" and "Going on" in said(ck)


def test_closing_the_incident_sends_it_on_or_home(cockpit):
    ck = cockpit(lambda kind, whole: "yes" if kind == "smoke" else "no")
    go(ck)
    assert until(lambda: ck.incidents.store.all() and ck.assistant.live.hold is not None), ck.assistant.live
    inc = ck.incidents.store.all()[0]
    assert ck.close_incident(inc.id, "ann", P.IncidentClose(outcome="false_alarm", then="home"), False) == "not_allowed"
    assert ck.close_incident(inc.id, "ann", P.IncidentClose(outcome="false_alarm", then="continue"), True).state == "closed"
    assert ended(ck).state == "done"


def test_a_fixed_thing_is_marked_where_somebody_was_told_lying(cockpit):
    ck = cockpit(lambda kind, whole: "no")
    inc = ck.incidents.open("person_down", "assistant", "20260101-000000", "person_down 3.25 -1.50", "t")
    ck.close_incident(inc.id, "ann", P.IncidentClose(outcome="fixed_thing"), True)
    assert ck.sentry_store.marked(ck.map_id, (3.3, -1.4), time.time())
    assert lo.where_told("smoke 1.00 2.00") is None and lo.where_told("1700000000") is None


def test_switched_off_or_with_nothing_to_look_it_asks_nothing(cockpit):
    ck = cockpit(lambda kind, whole: "yes")
    ck.assistant.limits = ck.assistant.limits.model_copy(update={"lookout": False})
    go(ck)
    assert ended(ck).state == "done" and ck.eyes.asked == [] and ck.sent == []
    ck.assistant.limits = ck.assistant.limits.model_copy(update={"lookout": True})
    ck.models.can_look = lambda: False
    go(ck)
    assert ended(ck).state == "done" and ck.eyes.asked == []


def test_a_step_that_is_over_in_a_moment_is_not_done_twice(cockpit):
    ck = cockpit(lambda kind, whole: "yes" if kind == "smoke" else "no",
                 steps=[{"do": "goto", "place": "printer"}, {"do": "speak", "text": "hello"}])
    spoken = []
    ck.lookout.known.append(lo.Place("smoke", 0, 0, 0, time.time()))  # nothing on the way: smoke is only told again
    ck.lookout.again_at = time.time()

    def speak(text):
        spoken.append(text)
        ck.lookout.seen = lo.Seen("smoke", ck.robot.get("front")[1], ck._pose())  # while it speaks
        return type("R", (), {"ok": True, "detail": ""})()
    ck.robot.speak = speak
    go(ck)
    assert until(lambda: ck.assistant.live.hold is not None), ck.assistant.live
    tell(ck, "continue")
    live = ended(ck)
    assert spoken == ["hello"] and [s.status for s in live.steps] == ["ok", "ok"]


def test_it_gives_way_to_the_assistants_own_questions(cockpit):
    ck = cockpit(lambda kind, whole: "no")
    w = ck.lookout
    assert w._free()
    ck.models.asking = 1
    w.asked_at = time.monotonic() - lo.PAUSE_S - 1
    assert not w._free()
    w.asked_at = time.monotonic() - lo.YIELD_S - 1
    assert w._free()  # but not for ever


def test_the_models_count_the_questions_out_but_not_the_lookouts(tmp_path, monkeypatch):
    m = M.Models(tmp_path, M.Model("http://192.0.2.1/v1", "big"), look={"model": "eyes"})
    now = []
    monkeypatch.setattr(M, "chat", lambda model, *a: now.append((m.asking, model.model)) or "{}")
    m.ask("look", "", "")
    m.ask(M.WATCH, "", "")
    assert now == [(1, "eyes"), (0, "eyes")] and m.asking == 0
