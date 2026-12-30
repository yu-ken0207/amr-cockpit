"""Standing orders (orders.py): said once, checked, and carried out at a time, on seeing somebody, at a battery level."""
import json
import time
from datetime import date, datetime, timedelta

import pytest

from amr_cockpit import assistant as A
from amr_cockpit import orders as O
from amr_cockpit import protocol as P
from tests.test_assistant import CTX, plan
from tests.test_modes import cockpit, step, until

KEEPS = {**CTX, "dos": [*CTX["dos"], "lights", "sentry", "order", "order_delete"], "orders": [("ab12", "photo at nine [at 09:00 on days [0, 1, 2] (0 Monday)]")]}
DAILY = {"kind": "time", "times": ["09:00"]}


def order(when, then, **kw):
    return A.checked(plan([{"do": "order", "when": when, "then": then, **kw}]), KEEPS)


def test_an_order_is_checked_as_a_plan_is_and_only_what_can_be_done_then_is_kept():
    got = order(DAILY, [{"do": "goto", "place": "Desk area"}, {"do": "look", "question": "Paper?"},
                        {"do": "notify", "text": "result"}, {"do": "home"}]).steps[0]
    assert [s.do for s in got.then] == ["goto", "look", "home"] and got.then[0].place == "desk"  # what it saw is told by itself
    assert got.when.times == ["09:00"] and got.when.days == [0, 1, 2, 3, 4, 5, 6] and got.once is False
    assert order({"kind": "person", "hours": "after_hours"}, [{"do": "notify", "text": "somebody"}]).problem is None
    assert order({"kind": "battery", "below": 30}, [{"do": "home"}], once=True).steps[0].once is True
    assert order(DAILY, [{"do": "goto", "place": "kitchen"}]).problem == "unknown_place"
    for when, then in ((DAILY, []), (DAILY, [{"do": "ask", "question": "Go?"}]), ({"kind": "time"}, [{"do": "home"}]),
                       ({"kind": "time", "times": ["9am"]}, [{"do": "home"}]),
                       ({"kind": "time", "times": ["09:00"], "date": "2020-01-01"}, [{"do": "home"}]),
                       ({"kind": "person"}, [{"do": "goto", "place": "desk"}]), ({"kind": "person"}, []),
                       ({"kind": "battery"}, [{"do": "home"}]), ({"kind": "battery", "below": 30}, [{"do": "speak", "text": "a"},
                                                                                                   {"do": "goto", "place": "desk"}]),
                       ({"kind": "door"}, [{"do": "home"}]), (None, [{"do": "home"}])):
        assert order(when, then).problem == "bad_order", (when, then)
    first = A.checked(plan([{"do": "patrol", "route": "night"}, {"do": "order", "when": {"kind": "battery", "below": 30},
                                                                 "then": [{"do": "home"}], "once": True}]), KEEPS)
    assert [s.do for s in first.steps] == ["order", "patrol"]  # kept before the round it is for, not after
    gone = A.checked(plan([{"do": "order_delete", "order": "ab12"}]), KEEPS)
    assert gone.steps[0].name == "photo at nine"
    assert A.checked(plan([{"do": "order_delete", "order": "zz"}]), KEEPS).problem == "bad_answer"
    assert "a person's" in A.vetted([step(do="order_delete", order="ab12")], KEEPS)  # not an agent's


@pytest.fixture
def ck(tmp_path):
    _, ck = cockpit(tmp_path)
    ck.posts, ck.at = [], None
    ck.alerts.channels.post = lambda mention, message, image=None: ck.posts.append((message, image))
    ck.orders.close()  # the tests give it its rounds
    time.sleep(0.1)
    yield ck
    ck.close()


def when(**kw):
    return P.OrderWhen(**kw)


def sees(ck, monkeypatch, status=None, people=1):
    """What the robot reports, as the test says."""
    real = ck.robot.get

    def get(name):
        if name == "detection":
            return ck.at or time.time(), [{"label": "person", "score": 0.9, "camera": "front", "x": 10, "y": 10, "w": 40, "h": 80}] * people
        if name == "status" and status is not None:
            return time.time(), {**real("status")[1], **status}
        return real(name)
    monkeypatch.setattr(ck.robot, "get", get)


def looks(ck, now, n=3):
    for k in range(n):
        ck.at = now + k * 0.01
        ck.orders.tick(ck.at)


def test_orders_are_kept_over_a_restart_and_changed_and_no_more_than_fit(tmp_path):
    s = O.OrderStore(tmp_path)
    o = P.StandingOrder(id="a", text="t", when=when(kind="person"), steps=[step(do="photo")], made=1.0)
    assert s.add(o) and O.OrderStore(tmp_path).all() == [o]
    assert s.change("a", on=False).on is False and O.OrderStore(tmp_path).get("a").on is False
    assert s.change("b", on=False) is None and not s.remove("b") and s.remove("a") and s.all() == []
    assert all(s.add(o.model_copy(update={"id": str(k)})) for k in range(O.MAX)) and not s.add(o)


def test_somebody_seen_is_told_with_a_photo_then_not_again_for_a_while(ck, monkeypatch):
    sees(ck, monkeypatch)
    o = ck.orders.add("tell me", when(kind="person"), [step(do="notify", text="x")], False, "ann", "en")
    late = ck.orders.add("after work", when(kind="person", hours="after_hours"), [step(do="notify", text="x")], False, "ann", "en")
    monkeypatch.setattr(ck.patrol_settings, "after_hours", lambda t: False)
    now = time.time()
    looks(ck, now, 2)
    assert ck.posts == []  # not on one look
    looks(ck, now)
    assert len(ck.posts) == 1 and ck.posts[0][0]["title"].startswith("Somebody was seen") and ck.posts[0][1][:2] == b"\xff\xd8"
    assert ck.orders.store.get(o.id).done == 1 and ck.orders.store.get(late.id).done == 0
    looks(ck, now + 60)
    assert len(ck.posts) == 1
    monkeypatch.setattr(ck.patrol_settings, "after_hours", lambda t: True)
    looks(ck, now + O.QUIET_S + 1)
    assert len(ck.posts) == 3
    ck.sentry.live = object()  # the sentry tells of people itself
    looks(ck, now + 5 * O.QUIET_S)
    ck.sentry.live = None
    assert len(ck.posts) == 3


def test_at_the_battery_level_it_goes_home_once_and_not_from_its_dock(ck, monkeypatch):
    went, down = [], []
    monkeypatch.setattr(ck, "go_home", lambda: went.append(1) or O.CommandResult(ok=True))
    monkeypatch.setattr(ck, "stand_down", down.append)
    o = ck.orders.add("home at 30", when(kind="battery", below=30), [step(do="home")], True, "ann", "zh-TW")
    ck.teleop.drove_at = 0
    sees(ck, monkeypatch, {"power": "charging", "battery": 25}, 0)
    ck.orders.tick()
    assert went == [] and ck.orders.store.get(o.id)  # on its dock: the time out it is for has not begun
    sees(ck, monkeypatch, {"power": "discharging", "battery": 31}, 0)
    ck.orders.tick()
    assert went == []
    sees(ck, monkeypatch, {"power": "discharging", "battery": 30}, 0)
    ck.teleop.drove_at = time.time()
    ck.orders.tick()
    assert went == []  # driven by hand
    ck.teleop.drove_at = 0
    ck.orders.tick()
    ck.orders.tick()
    assert went == [1] and down == ["battery"] and ck.orders.store.all() == []
    low = ck.orders.add("home at 5", when(kind="battery", below=5), [step(do="home")], True, "ann", "en")
    assert low.when.below == ck.cfg.autohome_battery + 1  # its own level always holds
    ck.orders.tick()
    sees(ck, monkeypatch, {"power": "charging", "battery": 60}, 0)
    ck.orders.tick()
    assert ck.orders.store.all() == []  # back without needing it: that time out is over


def test_its_time_comes_and_the_steps_run_without_a_model_and_what_was_seen_is_sent(ck, monkeypatch):
    class Look:
        def close(self):
            pass

        def job(self, name):
            return None

        def can_look(self):
            return True

        def ask(self, job, system, user, images=None):
            assert job == "look", "no model decides"
            return json.dumps({"answer": "There is paper"})
    ck.models = ck.assistant.models = Look()
    ck.teleop.drove_at = 0
    assert ck.teleop.take("an open page")
    o = ck.orders.add("paper?", when(kind="time", times=["09:00"], date=(date.today() + timedelta(1)).isoformat()),
                      [step(do="look", question="Paper?")], False, "ann", "en")
    assert o.once and [t.schedule.once for t in ck.orders.timed()] == [[f"{o.when.date}T09:00"]]
    assert ck.departure_blocker() is None and ck.orders.run(o.id).ok
    assert until(lambda: ck.posts, 30)
    said, photo = ck.posts[0]
    assert said["title"] == "Done: paper?" and "There is paper" in said["description"] and photo[:2] == b"\xff\xd8"
    assert until(lambda: ck.orders.store.all() == [], 5) and ck.teleop.owner is None


def test_a_time_that_went_by_or_a_place_gone_is_told(ck):
    o = ck.orders.add("desk at nine", when(kind="time", times=["09:00"]), [step(do="goto", place="nowhere")], False, "ann", "zh-TW")
    assert ck.orders.run(o.id).ok
    assert ck.posts[-1][0]["title"] == "未完成：desk at nine" and "已不存在" in ck.posts[-1][0]["description"]
    ck.orders.skipped(o, datetime(2026, 3, 2, 9, 0), "skipped", "battery_low")
    assert ck.posts[-1][0]["description"] == "電量不足" and ck.orders.store.get(o.id).last_why == "battery_low"


def test_an_order_said_waits_for_start_and_is_seen_and_ended_in_the_settings(ck):
    from fastapi.testclient import TestClient

    from amr_cockpit.server import create_app
    ck.assistant.models = type("M", (), {"ready": True, "can_look": lambda s: True, "close": lambda s: None, "ask": lambda s, *a, **k: plan(
        [{"do": "order", "when": {"kind": "battery", "below": 40}, "then": [{"do": "home"}]}])})()
    assert ck.assistant.say("p", "ann", "always home at 40%", "en") is None
    assert until(lambda: ck.assistant.live.state == "proposed", 10) and ck.orders.store.all() == []
    ck.names["p"] = "ann"
    assert ck.assistant.start("p", "ann") is None and until(lambda: ck.assistant.live.state == "done", 10)
    o = ck.orders.store.all()[0]
    assert (o.text, o.by, o.when.below, o.once) == ("always home at 40%", "ann", 40, False)
    assert "always home at 40% [at 40% battery]" in dict(ck._assistant_context()["orders"]).values()
    web = TestClient(create_app(ck), client=("127.0.0.1", 5000))
    assert web.get("/api/orders").json()["orders"][0]["id"] == o.id
    assert web.put(f"/api/orders/{o.id}", json={"on": False}).json()["on"] is False
    assert web.put("/api/orders/none", json={"on": False}).status_code == 404
    assert web.delete(f"/api/orders/{o.id}").status_code == 200 and web.delete(f"/api/orders/{o.id}").status_code == 404


def test_what_an_order_only_reads_is_in_the_message(ck, monkeypatch):
    got = order(DAILY, [{"do": "status"}], text="Tell me the battery every day at nine")  # nothing of it was said, only "done"
    o = ck.orders.add("Tell me the battery every day at nine", P.OrderWhen(**DAILY), [step(do="status")], False, "", "en")
    asked = []
    monkeypatch.setattr(ck.models, "ask", lambda job, system, q, images=None: asked.append(q) or '{"answer": "The battery is at 80%."}')
    assert not got.problem and ck.orders.run(o.id).ok and until(lambda: ck.posts, 20) and "The battery is at 80%." in ck.posts[0][0]["description"] and "battery 80%" in asked[0]
    monkeypatch.setattr(ck.models, "ask", lambda *a, **k: 1 / 0)
    assert until(lambda: ck.assistant.live.state == "done" and ck.teleop.owner is None, 10) and ck.orders.run(o.id).ok and until(lambda: len(ck.posts) == 2, 20)
    assert "battery 80%" in ck.posts[1][0]["description"]  # as it was read
