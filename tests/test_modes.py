"""The cockpit's modes as steps of the assistant's, changed for one run only (modes.py, actions.py), and the sentry
planned once (sentry.py)."""
import json
import threading
import time
from datetime import datetime

import pytest

from amr_cockpit import modes
from amr_cockpit import assistant as A
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit
from tests.test_assistant import CTX, plan

ALL = {**CTX, "dos": [*CTX["dos"], "find", "deliver", "guide", "sentry", "guard"]}


def step(**kw):
    return P.AssistantStep(**kw)


def cockpit(tmp_path, **mock):
    robot = MockAdapter(**mock)
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", voice=False), robot)
    ck.start()
    end = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < end:
        time.sleep(0.1)
    return robot, ck


def until(cond, secs=60.0):
    end = time.time() + secs
    while not cond() and time.time() < end:
        time.sleep(0.1)
    return cond()


def test_what_may_be_changed_for_one_run_and_what_never():
    assert modes.fit("sentry", {"walk_min": 500, "speak": False, "areas": [{"place": "a", "every_min": 5}]}) == (
        {"walk_min": 120, "speak": False, "areas": [{"place": "a", "every_min": 5}]}, [])  # out of range: the nearest end
    for do, key in (("sentry", "mask_sent"), ("sentry", "spacing_m"), ("guard", "mention_sure"), ("guard", "home_at"),
                    ("guide", "wait_m"), ("deliver", "speed"), ("find", "headings")):
        assert modes.fit(do, {key: 1}) == ({}, [key]), (do, key)
    kept = P.SentrySettings(walk_min=15)
    now = modes.apply(kept, P.SentryChange(walk_min=30))
    assert (now.walk_min, kept.walk_min, now.rest_min) == (30, 15, kept.rest_min)
    assert modes.changed(kept, P.SentryChange(walk_min=30, rest_min=15)) == [P.ChangedSetting(key="walk_min", now=30, was=15)]
    ten = datetime(2026, 3, 2, 22, 0).timestamp()
    assert modes.next_time("06:00", ten) == datetime(2026, 3, 3, 6, 0).timestamp()
    assert modes.next_time("22:00", ten) == ten + 86400 and modes.next_time("23:30", ten) == ten + 5400


def test_a_models_change_is_checked_and_a_sentry_that_starts_now_comes_last():
    got = A.checked(plan([{"do": "sentry", "start": "22:00", "until": "06:00",
                           "change": {"areas": [{"place": "Meeting room", "every_min": 1}]}}]), ALL)
    assert got.problem is None and got.steps[0].change == {"areas": [{"place": "meeting", "every_min": 2, "name": "Meeting room"}]}
    assert A.checked(plan([{"do": "sentry", "change": {"mask_sent": False}}]), ALL).problem == "not_changeable"
    assert A.checked(plan([{"do": "sentry", "change": {"areas": [{"place": "kitchen"}]}}]), ALL).problem == "unknown_place"
    assert A.checked(plan([{"do": "goto", "place": "desk", "change": {"speed": 1}}]), ALL).problem == "not_changeable"
    assert A.checked(plan([{"do": "deliver", "shelf": "S1"}]), ALL).problem == "bad_answer"
    dos = [s.do for s in A.checked(plan([{"do": "guard"}, {"do": "speak", "text": "hi"}, {"do": "home"}]), ALL).steps]
    assert dos == ["speak", "guard"]
    dos = [s.do for s in A.checked(plan([{"do": "sentry", "start": "22:00"}, {"do": "home"}]), ALL).steps]
    assert dos == ["sentry", "home"]  # tonight's: the plan goes on now


def test_the_sentry_once_from_a_time_with_a_change_kept_over_a_restart(tmp_path):
    robot, ck = cockpit(tmp_path)
    try:
        kept = ck.patrol_settings.sentry()
        now = time.time()
        once = P.SentryOnce(at=now + 3, until=now + 3600, change=P.SentryChange(rest_min=60, areas=[
            P.SentryAreaOnce(place="meeting", every_min=5)]))
        assert not ck.sentry.plan_once(once.model_copy(update={"until": now})).ok
        assert ck.sentry.plan_once(once).ok and ck.sentry.planned() == once and ck.sentry.state() is None
        assert ck.sentry.store.once() == once  # a restart finds it
        assert until(lambda: ck.sentry.state() is not None, 15)
        live = ck.sentry.state()
        assert abs(live.until - once.until) < 1 and ck.sentry.planned() is None
        assert [(c.key, c.now, c.was) for c in live.changed] == [("rest_min", 60, kept.rest_min)]
        assert [a.place for a in live.areas] == ["meeting"] and ck.sentry.settings()[0].rest_min == 60
        assert until(lambda: any(a.id == "once-meeting" and idx for a, idx in ck.sentry.areas), 5)
        assert ck.patrol_settings.sentry() == kept and ck.sentry_areas.get(ck.map_id) == []  # nothing written
        ck.sentry.stop()
        assert until(lambda: ck.sentry.state() is None, 60)
        assert ck.sentry.store.once() is None and ck.sentry.settings()[0].rest_min == kept.rest_min
        assert ck.sentry.plan_once(P.SentryOnce(at=now + 999, until=now + 3600)).ok and ck.sentry.cancel_once()
        assert ck.sentry.planned() is None and not ck.sentry.cancel_once()
    finally:
        ck.close()


def test_a_stretch_already_on_takes_the_change_and_a_restart_goes_on(tmp_path):
    robot, ck = cockpit(tmp_path)
    try:
        assert ck.sentry.begin().ok and until(lambda: ck.sentry.state() is not None, 10)
        end = ck.sentry.state().until
        now = time.time()
        assert ck.sentry.plan_once(P.SentryOnce(at=now, until=now + 60, change=P.SentryChange(walk_min=33))).ok
        assert until(lambda: ck.sentry.state().changed, 5) and ck.sentry.state().until == end  # the later end
    finally:
        ck.close()
    assert until(lambda: ck.sentry.state() is None, 30)
    assert ck.sentry.store.once() is not None  # a restart is not its end


@pytest.mark.slow
def test_find_looks_round_the_saved_places_with_the_looking_model(tmp_path):
    robot, ck = cockpit(tmp_path)
    try:
        asked = []

        class Look:
            ready = True

            def close(self):
                pass

            def job(self, name):
                return None

            def can_look(self):
                return True

            def ask(self, job, system, user, images=None):
                asked.append(user)
                return json.dumps({"answer": "yes" if len(asked) > 2 else "no", "note": "a blue cup on the floor"})
        ck.models = ck.assistant.models = Look()
        assert "find" in ck.assistant_modes()
        assert ck.teleop.take("me")
        rep = ck.assistant.do("me", step(do="find", what="a blue cup", place="printer"), lambda: False, "20260101-000000")
        assert rep.result == "ok" and rep.new and "a blue cup on the floor" in rep.found and rep.photo == "01.jpg", rep
        assert "blue cup" in asked[0] and ck.find_store.runs()[0].places == 1
    finally:
        ck.close()


@pytest.mark.slow
def test_saying_something_pauses_a_patrol_and_the_same_step_goes_on(tmp_path):
    robot, ck = cockpit(tmp_path)
    try:
        p = {x.id: x for x in ck.places}
        ck.patrol_store.save_route(P.PatrolRoute(id="r", name="Round", map_id=ck.map_id, stops=[
            P.PatrolStop(id="s1", name="Printer", x=p["printer"].x, y=p["printer"].y)]))
        assert ck.teleop.take("me")
        said = threading.Event()
        got = {}
        go = step(do="patrol", route="r", name="Round")

        def run(key):
            got[key] = ck.assistant.do("me", go, said.is_set, "20260101-000000")
        th = threading.Thread(target=run, args=("first",))
        th.start()
        assert until(lambda: ck.patrol.live is not None and ck.route.progress is not None, 40), got
        said.set()
        th.join(10)
        assert got["first"].reason == "interrupted" and "paused" in got["first"].note
        assert ck.patrol.live is not None and ck.patrol.live.paused is not None and ck.assistant.do.paused == "r"
        said.clear()
        run("second")
        assert got["second"].result == "ok" and "1 of 1" in got["second"].found, got["second"]
        assert ck.assistant.do.paused is None and len(ck.patrol_store.runs()) == 1  # the same run went on
    finally:
        ck.close()


def test_a_step_sets_the_sentry_and_the_guard_for_this_time(tmp_path):
    robot, ck = cockpit(tmp_path)
    try:
        assert ck.teleop.take("me")
        rep = ck.assistant.do("me", step(do="sentry", start="22:00", until="06:00", change={"walk_min": 20}), lambda: False, "")
        once = ck.sentry.planned()
        assert rep.result == "ok" and once.change.walk_min == 20
        assert [time.strftime("%H:%M", time.localtime(t)) for t in (once.at, once.until)] == ["22:00", "06:00"]
        assert 0 < once.until - once.at <= 86400
        rep = ck.assistant.do("me", step(do="guard", change={"lights": False}), lambda: False, "")
        assert rep.result == "ok" and ck.guard.state().where == "dock"
        assert [(c.key, c.now) for c in ck.guard.state().changed] == [("lights", False)] and not ck.guard.settings()[0].lights
        rep = ck.assistant.do("me", step(do="patrol", route="none"), lambda: False, "")
        assert rep.result == "failed" and rep.reason == "busy"
        ck.guard.stop()
        assert until(lambda: ck.guard.state() is None, 30) and ck.guard.settings()[0].lights
    finally:
        ck.close()


def test_ending_a_mode_by_a_sentence_ends_it_at_once_and_says_so_only_then(tmp_path):
    from amr_cockpit.actions import catalog
    from tests.test_assistant import Scripted
    robot, ck = cockpit(tmp_path)
    try:
        assert "stop_mode" in {a.do for a in catalog(robot, True, True, ck.assistant_modes())}
        rep = ck.assistant.do("me", step(do="stop_mode"), lambda: False, "")
        assert (rep.result, rep.reason) == ("failed", "not_on") and "nothing to end" in rep.found
        assert ck.teleop.take("me")
        assert ck.assistant.do("me", step(do="guard"), lambda: False, "").result == "ok" and ck.guard.live is not None
        ck.teleop.drop("me")
        ck.assistant.models = Scripted([plan([{"do": "stop_mode"}], "I will end the guard.")])
        ck.handle("other", P.AssistantSayMsg(t="assistant_say", text="turn the guard off", lang="en"))
        assert until(lambda: ck.guard.live is None, 10)  # nobody pressed Start, and it is anyone's
        assert until(lambda: ck.assistant.live.state == "done", 5) and ck.teleop.owner != "other"
    finally:
        ck.close()


def test_a_guard_away_from_the_dock_is_over_when_told_so_and_guards_where_it_stands_when_asked(tmp_path):
    from tests.test_assistant import Scripted
    robot, ck = cockpit(tmp_path)
    try:
        assert ck.teleop.take("me")
        to = max(ck.places, key=lambda p: abs(p.x) + abs(p.y))
        assert ck.assistant.do("me", step(do="goto", place=to.id), lambda: False, "").result == "ok"
        ck.assistant.models = Scripted([plan([{"do": "guard"}], "I will guard here."), plan([{"do": "stop_mode"}], "I will end it.")])
        ck.handle("me", P.AssistantSayMsg(t="assistant_say", text="guard where you are", lang="en"))
        assert until(lambda: ck.assistant.live.state == "proposed", 10)
        at = robot.get("pose")[1]
        assert ck.assistant.live.steps[0].name == "where it stands" and ck.assistant.live.steps[0].x == pytest.approx(at[0], abs=0.01)
        assert ck.handle("me", P.AssistantStartMsg(t="assistant_start")).ok
        assert until(lambda: ck.guard.live is not None and ck.guard.live.phase != "going", 20) and ck.guard.live.where == "spot"
        t0 = time.monotonic()
        ck.handle("me", P.AssistantSayMsg(t="assistant_say", text="turn the guard off", lang="en"))
        assert until(lambda: [s.do for s in ck.assistant.live.steps] == ["stop_mode"] and ck.assistant.live.state == "done", 15)
        assert ck.guard.live is None or ck.guard.live.phase == "going_home"  # and no page says it is on guard
        assert ck.assistant.live.steps[0].status == "ok" and time.monotonic() - t0 < 10  # not once it is home again
        assert until(lambda: ck.guard.live is None and ck._on_dock(), 90)
        # told to end while it drives to its dock to guard from there
        assert ck.assistant.do("me", step(do="goto", place=to.id), lambda: False, "").result == "ok"
        assert ck.assistant.do("me", step(do="guard"), lambda: False, "").result == "ok"
        time.sleep(1.0)
        assert ck.assistant.do("me", step(do="stop_mode"), lambda: False, "").result == "ok"
        assert until(lambda: ck.guard.live is None and ck._on_dock(), 90)
    finally:
        ck.close()
