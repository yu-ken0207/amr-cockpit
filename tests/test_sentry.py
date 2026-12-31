"""The sentry (sentry.py): its hours, its records, and walking the simulated office."""
import inspect
import io
import json
import math
import threading
import time
from datetime import datetime, timedelta

import numpy as np
import pytest
from PIL import Image

from amr_cockpit import lights
from amr_cockpit import protocol as P
from amr_cockpit import sentry as sn
from amr_cockpit import server as srv
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.adapters.mock_world import Person as MockPerson
from amr_cockpit.config import Config
from amr_cockpit.patrol_settings import at_work
from amr_cockpit.server import Cockpit

S = P.SentrySettings(scheduled=True)  # work days 22:00 to 06:00, days off all day
H = P.WorkHours(holidays=["2026-12-25"])  # Monday to Friday; Christmas Day, a Friday, off


def t(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp()


def test_its_hours_are_work_nights_and_whole_days_off():
    assert sn.in_hours(t("2026-11-17 23:00"), S, H)  # a Tuesday night
    assert not sn.in_hours(t("2026-11-17 12:00"), S, H)
    assert sn.in_hours(t("2026-11-18 05:59"), S, H) and not sn.in_hours(t("2026-11-18 06:00"), S, H)
    assert sn.in_hours(t("2026-11-21 12:00"), S, H)  # Saturday
    assert sn.in_hours(t("2026-12-25 12:00"), S, H)  # a holiday on a Friday
    assert not sn.in_hours(t("2026-12-24 12:00"), S, H)
    # from Friday night through the weekend to Monday morning, in one stretch
    assert sn.hours_end(t("2026-11-20 22:30"), S, H) == t("2026-11-23 06:00")
    assert sn.hours_end(t("2026-11-17 12:00"), S, H) == t("2026-11-18 06:00")  # comes to tonight's
    # Christmas Eve (Thursday) night runs on through the holiday and the weekend
    assert sn.hours_end(t("2026-12-24 23:00"), S, H) == t("2026-12-28 06:00")


def test_nobody_works_on_holidays():
    assert at_work(H, t("2026-12-24 10:00")) and not at_work(H, t("2026-12-25 10:00"))


def test_it_looks_round_from_the_fewest_headings():
    deg = math.radians
    assert sn.look_headings([(0.0, deg(103)), (math.pi, deg(103))]) == [0.0, math.pi / 2]  # front and back
    assert sn.look_headings([(0.0, deg(103))]) == [0.0, math.pi / 2, math.pi, 3 * math.pi / 2]  # a front one alone
    assert len(sn.look_headings([(0.0, deg(90)), (math.pi, deg(90))])) == 3  # narrower: more
    assert sn.look_headings([]) == [0.0]


def test_records_keep_thirty_days(tmp_path):
    store = sn.SentryStore(tmp_path)
    old = P.SentrySession(id="20261001-220000", trigger="schedule", started=t("2026-10-01 22:00"), until=0)
    new = P.SentrySession(id="20261117-220000", trigger="manual", started=t("2026-11-17 22:00"), until=0)
    store.save(old)
    store.save(new)
    store.save_photo(new.id, "e01-front.jpg", b"jpg")
    assert [s.id for s in store.sessions()] == [new.id, old.id]
    assert store.photo(new.id, "e01-front.jpg") is not None and store.photo(new.id, "../x.jpg") is None
    store.prune(t("2026-11-18 06:00"))
    assert [s.id for s in store.sessions()] == [new.id]


# ---------- walking the simulated office ----------
class Told:
    """The messages it would send."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def call(*args):
            self.calls.append((name, args))
            return True
        return call

    def kinds(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def quick(monkeypatch):
    for name, value in (("START_S", 0.5), ("TICK_S", 0.2), ("SETTLE_S", 0.2), ("IDLE_S", 2.0),
                        ("PATROL_QUIET_S", 1.0), ("ASK_S", 0.2), ("UNREACHABLE_S", (5.0, 20.0)), ("HOME_RETRY_S", 3.0)):
        monkeypatch.setattr(sn, name, value)
    monkeypatch.setattr(srv, "QUIET_S", 1.0)


def hours_now(now=None) -> dict:
    """Hours that end long after the test: with the usual ones, a stretch started at 05:59 is over at 06:00."""
    now = time.time() if now is None else now
    return {k: time.strftime("%H:%M", time.localtime(now + h * 3600)) for k, h in (("start", -1), ("end", 12))}


def started(tmp_path, walk_min=2, rest_min=1, **mock):
    robot = MockAdapter(**mock)
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), robot)
    ck.sentry.minute_s = 10.0  # a minute of the settings is ten seconds here
    told = Told()
    ck.sentry.alerts = told
    u = ck.patrol_settings.get()
    ck.patrol_settings.update(P.PatrolSettingsUpdate(events=u.events, sentry=P.SentrySettings(
        walk_min=walk_min, rest_min=rest_min, **hours_now())))
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    assert ck.teleop.take("me")
    return robot, ck, told


def frame_size(robot) -> tuple[int, int]:
    """The front camera's picture size: the whole picture asked about (a part of the floor band is another size)."""
    _, jpg = robot.get("front")
    return Image.open(io.BytesIO(jpg)).size


def wait_for(cond, secs=120.0, what=""):
    deadline = time.time() + secs
    while time.time() < deadline:
        if cond():
            return
        time.sleep(0.1)
    raise AssertionError(f"waited {secs} s for {what}")


def phase(ck):
    s = ck.sentry.state()
    return s.phase if s else None


def docked(robot):
    return robot.get("status")[1]["power"] in ("charging", "full")


def test_the_hours_of_these_tests_never_end_during_one():
    day = t("2026-11-18 00:00")
    for m in range(0, 24 * 60, 7):
        now = day + m * 60
        hours = P.SentrySettings(**hours_now(now))
        assert sn.in_hours(now, hours, H) and sn.hours_end(now, hours, H) - now > 3600


@pytest.mark.slow
def test_it_walks_turns_round_rests_and_stops_on_stop(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=2, rest_min=1)
    try:
        r = ck.handle("me", P.SentryMsg(t="sentry_start"))
        assert r is not None and r.ok, r
        assert not ck.handle("me", P.SentryMsg(t="sentry_start")).ok  # one at a time
        wait_for(lambda: phase(ck) == "walking", 30, "walking")
        live = ck.sentry.state()
        assert live.points > 10 and live.trigger == "manual"
        wait_for(lambda: phase(ck) == "resting" and docked(robot), 90, "back on the dock to rest")
        session = ck.sentry.session
        walk = session.walks[0]
        assert walk.points >= 1 and walk.distance > 1.0 and walk.ended is not None
        assert walk.photos > 0 and ck.sentry_store.photo(session.id, "w01-trail-front-0001.jpg") is not None
        assert ck.sentry.state().seen >= 2
        wait_for(lambda: phase(ck) == "walking", 30, "the next walk")  # its rest is over
        ck.handle("me", P.SentryMsg(t="sentry_stop"))
        wait_for(lambda: ck.sentry.state() is None, 60, "the stretch to end")
        done = ck.sentry_store.sessions()[0]
        assert done.outcome == "stopped" and len(done.walks) >= 2
        assert done.unseen_s and done.unseen_s > 0 and done.unseen_at is not None  # a point passed on both walks
        wait_for(lambda: docked(robot), 60, "home after Stop")
        assert told.kinds()[0] == "sentry_started"
        assert "sentry_no_agent" in told.kinds()  # nobody answers questions here
    finally:
        ck.close()


def test_somebody_there_is_photographed_spoken_to_and_told_once(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1, caller=(3.2, 6.4))
    said = []
    robot.speak = lambda text: said.append(text) or P.ResultMsg(what="speak", ok=True)
    ck.sentry.say = robot.speak
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: ck.sentry.session is not None and ck.sentry.session.events, 150, "somebody seen")
        wait_for(lambda: ck.sentry.session.events[0].told, 10, "it told")  # kept first, then told
        ev = ck.sentry.session.events[0]
        assert ev.kind == "person" and ev.photo == "e01-front.jpg"
        assert ev.x is not None and abs(ev.x - 3.2) < 1.0 and abs(ev.y - 6.4) < 1.0
        assert ck.sentry_store.photo(ck.sentry.session.id, ev.photo) is not None
        wait_for(lambda: said, 10, "words to them")
        time.sleep(15)  # it walks on past them again and again: told once
        assert sum(1 for k in told.kinds() if k == "sentry_event") == 1
        assert phase(ck) in ("walking", "looking", "resting", "returning")
    finally:
        ck.sentry.stop()
        ck.close()


def test_it_says_nothing_with_speaking_off(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1, caller=(3.2, 6.4))
    u = ck.patrol_settings.get()
    ck.patrol_settings.update(P.PatrolSettingsUpdate(events=u.events, sentry=u.sentry.model_copy(update={"speak": False})))
    said = []
    ck.sentry.say = lambda text: said.append(text)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: ck.sentry.session is not None and ck.sentry.session.events and ck.sentry.session.events[0].told, 150, "somebody told about")
        assert ck.sentry.session.events[0].kind == "person"
        time.sleep(2)
        assert said == []  # photographed and told, not spoken to
    finally:
        ck.sentry.stop()
        ck.close()


def agent(ck, answer):
    """Answers the sentry's questions: answer(question) -> "yes" or "no", or answer(question, ask) to go by where it
    was asked (ask.x, ask.y, ask.yaw)."""
    ck.asks.agents(+1)
    asked = []
    where = len(inspect.signature(answer).parameters) == 2

    def loop():
        seen = 0
        while not ck.closed.is_set():
            for e in ck.events.since(seen):
                seen = e.seq
                if e.t == "ask":
                    asked.append(e.question)
                    said = answer(e.question, e) if where else answer(e.question)
                    ck.asks.answer(e.id, P.AskAnswer(answer=said, note="seen"))
            time.sleep(0.05)
    threading.Thread(target=loop, daemon=True).start()
    return asked


def test_somebody_the_agent_does_not_see_is_not_told(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1, caller=(3.2, 6.4))
    phases = []

    def answer(q):  # the detector sees somebody; the agent sees nobody in that picture
        if "real person" in q:
            phases.append(ck.sentry.live.phase)
        return "no"
    asked = agent(ck, answer)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: any("real person" in q for q in asked), 150, "asked whether somebody is there")
        time.sleep(10)
        assert not ck.sentry.session.events and "sentry_event" not in told.kinds()
        assert phases[0] == "walking"  # asked while it walks on: it stops only for a yes
        assert ck.sentry.asked_people  # and not asked of that place again at once
        n = sum("real person" in q for q in asked)
        time.sleep(5)
        assert sum("real person" in q for q in asked) == n
    finally:
        ck.sentry.stop()
        ck.close()


def test_somebody_the_agent_does_not_see_from_nearer_is_not_told(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1, caller=(3.2, 6.4))
    said = []

    def answer(q):  # somebody, it says of the picture taken moving; nobody, of the still one from nearer
        if "real person" not in q:
            return "no"
        said.append("yes" if not said else "no")
        return said[-1]
    agent(ck, answer)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: len(said) >= 2, 150, "asked again from nearer")
        time.sleep(5)
        assert said[:2] == ["yes", "no"]
        assert not ck.sentry.session.events and "sentry_event" not in told.kinds()
    finally:
        ck.sentry.stop()
        ck.close()


def test_what_is_told_again_and_again_at_one_place_is_taken_to_stand_there(tmp_path):
    store, now, h = sn.SentryStore(tmp_path), t("2026-11-22 20:00"), 3600
    assert store.stands("m", (-3.0, -4.7), now) is None
    store.seen_standing("m", (-2.56, -4.96), now, told=True)
    store.seen_standing("m", (-2.92, -4.62), now + h / 2, told=True)  # the same thing, seen half a metre off
    # told twice within the hour, and not seen since: somebody was there, whenever it is asked
    assert store.stands("m", (-3.1, -4.9), now + 4 * h) is None and store.stands("m", (-3.1, -4.9), now + 30 * h) is None
    store.seen_standing("m", (-3.1, -4.9), now + 5 * h, told=True)  # still there late that night: somebody working late
    assert store.stands("m", (-3.1, -4.9), now + 6 * h) is None
    store.seen_standing("m", (-3.1, -4.9), now + 26 * h, told=True)  # and there the night after: it stands there
    assert store.stands("m", (-3.1, -4.9), now + 27 * h)["times"] == 4
    assert store.stands("m", (3.0, 6.0), now + 27 * h) is None and store.stands("other", (-3.1, -4.9), now + 27 * h) is None
    store.seen_standing("m", (-3.6, -4.78), now + 27 * h, told=False)  # seen and not told: it goes on standing there
    store.seen_standing("m", (5.0, 5.0), now + 27 * h, told=False)  # nothing is kept of a place nothing was told of
    assert len(store._standing()) == 1 and store._standing()[0]["times"] == 4
    week = now + 27 * h + sn.STANDS_KEEP_S
    assert store.stands("m", (-3.1, -4.9), week - 60) is not None and store.stands("m", (-3.1, -4.9), week + 60) is None
    store.seen_standing("m", (-3.1, -4.9), week + 60, told=True)  # gone a week and seen again: told of afresh
    assert store._standing()[0]["times"] == 1 and store.stands("m", (-3.1, -4.9), week + 9 * h) is None


def test_somebody_seen_where_a_thing_stands_is_not_told_and_the_walk_goes_on(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1, caller=(3.2, 6.4))
    ck.sentry.store.seen_standing(ck.map_id, (3.2, 6.4), time.time() - 30 * 3600, told=True)  # the night before,
    ck.sentry.store.seen_standing(ck.map_id, (3.2, 6.4), time.time() - 2 * 3600, told=True)  # and earlier tonight
    phases = []

    def answer(q):  # the agent takes it for somebody, as the detector does
        if "real person" in q:
            phases.append(ck.sentry.live.phase)
        return "yes" if "real person" in q else "no"
    asked = agent(ck, answer)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: any("real person" in q for q in asked), 150, "asked whether somebody is there")
        time.sleep(10)
        assert not ck.sentry.session.events and "sentry_event" not in told.kinds()
        assert set(phases) == {"walking"}  # it never went nearer to look
        assert time.time() - ck.sentry.store._standing()[0]["last"] < 60  # and the thing goes on standing there
    finally:
        ck.sentry.stop()
        ck.close()


def test_smoke_the_agent_does_not_see_standing_still_is_not_told(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    said = []

    def answer(q):  # flames, it says twice of pictures taken moving (a lamp); none, of the still one
        if "smoke" not in q:
            return "no"
        said.append("yes" if len(said) < 2 else "no")
        return said[-1]
    agent(ck, answer)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: len(said) >= 3, 150, "asked again standing still")
        time.sleep(5)
        assert said[:3] == ["yes", "yes", "no"]
        assert not ck.sentry.session.events and "sentry_event" not in told.kinds()
        assert ck.sentry.no_smoke and ck.sentry.live.phase in ("walking", "resting")
    finally:
        ck.sentry.stop()
        ck.close()


def test_smoke_twice_running_is_guarded_until_continue(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    smoky = {"on": False}
    asked = agent(ck, lambda q: "yes" if smoky["on"] and "smoke" in q else "no")
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking" and len(asked) >= 2, 60, "asked about smoke while walking")
        smoky["on"] = True
        wait_for(lambda: phase(ck) == "guarding", 60, "guarding the smoke")
        ev = ck.sentry.state().event
        assert ev.kind == "smoke" and ev.photo is not None
        assert told.kinds().count("sentry_event") == 1
        time.sleep(3)
        assert phase(ck) == "guarding"  # it stays
        assert ck.handle("someone", P.SentryMsg(t="sentry_continue")) is None  # anyone may press it
        wait_for(lambda: phase(ck) == "walking", 30, "walking on")
        assert ck.sentry.session.events[0].guarded_until is not None
        # seen to, it is not told again seen from about there that way; seen from elsewhere or another way it is
        # (the distance to smoke being unknown, it cannot tell the same smoke from other smoke)
        kind, x, y, way, _ = ck.sentry.known[0]
        assert kind == "smoke" and way is not None
        assert ck.sentry._is_known("smoke", x + 1.0, y, way + math.radians(30))
        assert not ck.sentry._is_known("smoke", x, y, way + math.radians(90))
        assert not ck.sentry._is_known("smoke", x + 4.0, y, way)
        # the agent sees smoke in every picture: from elsewhere or another way it is told again, briefly (maybe the
        # same smoke), and it walks on; then not again for AGAIN_S
        wait_for(lambda: len(ck.sentry.session.events) == 2, 120, "the smoke told again seen from elsewhere")
        e2 = ck.sentry.session.events[1]
        assert e2.kind == "smoke" and e2.again and e2.guarded_until is None
        (_, x1, y1, w1, _), (_, x2, y2, w2, _) = ck.sentry.known[:2]
        assert math.hypot(x2 - x1, y2 - y1) > 2.5 or abs(math.remainder(w2 - w1, math.tau)) > math.radians(35)
        assert told.kinds().count("sentry_event") == 2
        time.sleep(5)
        assert len(ck.sentry.session.events) == 2 and phase(ck) != "guarding"
    finally:
        ck.sentry.stop()
        ck.close()


def test_the_floor_band_is_asked_about_in_two_parts_at_twice_the_size():
    buf = io.BytesIO()
    Image.new("RGB", (640, 360), (90, 90, 90)).save(buf, "JPEG")
    (left, lbox), (right, rbox) = sn.floor_halves(buf.getvalue())
    assert lbox == (0, 72, 358, 180) and rbox == (282, 72, 358, 180)  # 20 % to 70 % of the height, overlapping
    assert Image.open(io.BytesIO(left)).size == (716, 360) == Image.open(io.BytesIO(right)).size


def test_somebody_lying_the_detectors_miss_is_found_asking_about_the_floor(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)  # nobody the detectors see
    spot = (3.2, 6.4)

    def answer(q, ask):  # somebody lying there, made out only in the floor band's parts, from within 4 m
        near = ask.x is not None and math.hypot(ask.x - spot[0], ask.y - spot[1]) < 4.0
        return "yes" if near and "on the floor in this picture" in q else "no"
    asked = agent(ck, answer)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "guarding", 150, "guarding somebody lying down")
        ev = ck.sentry.state().event
        assert ev.kind == "person_down" and "sentry_event" in told.kinds()
        assert sum("on the floor in this picture" in q for q in asked) >= 2  # yes twice running
        assert not any("real person" in q for q in asked)  # the detectors saw nobody
    finally:
        ck.sentry.stop()
        ck.close()


@pytest.mark.slow
def test_somebody_lying_down_is_guarded_from_three_metres(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1, caller=(3.2, 6.4))
    agent(ck, lambda q: "yes" if "lying" in q or "real person" in q else "no")
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "guarding", 150, "guarding somebody lying down")
        ev = ck.sentry.state().event
        assert ev.kind == "person_down"
        _, pose = robot.get("pose")
        # from farther it stops 3 m away; seen from nearer on its walk, it stays where it is
        assert 1.0 < math.hypot(pose[0] - 3.2, pose[1] - 6.4) < 4.0 or ev.x is None
        assert ck.handle("me", P.SentryMsg(t="sentry_home")) is None
        wait_for(lambda: phase(ck) == "resting" and docked(robot), 90, "home to rest")
    finally:
        ck.sentry.stop()
        ck.close()


def test_somebody_lying_seen_to_is_not_told_again(tmp_path, quick, monkeypatch):
    monkeypatch.setattr(sn, "LYING_AGAIN_S", 1.0)
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1, caller=(3.2, 6.4))
    agent(ck, lambda q: "yes" if "lying" in q or "real person" in q else "no")
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "guarding", 150, "guarding somebody lying down")
        assert ck.handle("me", P.SentryMsg(t="sentry_continue")) is None
        wait_for(lambda: phase(ck) == "walking", 30, "walking on")
        time.sleep(8)  # still lying there, in view and asked about: seen to, so not told again
        assert [e.kind for e in ck.sentry.session.events] == ["person_down"]
    finally:
        ck.sentry.stop()
        ck.close()


def test_a_picture_too_dark_shows_nobody():
    """On 2026-11-28 two all but black frames were told as somebody there (mean grey 8.6 and 15.6)."""
    def grey(level):
        buf = io.BytesIO()
        Image.new("RGB", (640, 360), (level,) * 3).save(buf, "JPEG")
        return buf.getvalue()
    assert sn.too_dark(grey(9)) and sn.too_dark(grey(16)) and not sn.too_dark(grey(64))


def test_somebody_the_agent_cannot_make_out_from_nearer_is_not_told(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1, caller=(3.2, 6.4))
    said = []

    def answer(q):  # somebody, it says of the picture taken moving; it cannot tell, of the still one from nearer
        if "real person" not in q:
            return "no"
        said.append("yes" if not said else "unsure")
        return said[-1]
    agent(ck, answer)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: len(said) >= 2, 150, "asked again from nearer")
        time.sleep(5)
        assert said[:2] == ["yes", "unsure"]
        assert not ck.sentry.session.events and "sentry_event" not in told.kinds()
    finally:
        ck.sentry.stop()
        ck.close()


def test_what_lies_on_the_floor_in_a_part_but_not_in_the_whole_picture_is_not_guarded(tmp_path, quick):
    """On 2026-11-28 shoes and bags by a wall were somebody lying there in the floor band's part, twice; of the
    whole picture from 3 m the agent says nobody is. It stood guarding them for two hours."""
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    spot = (3.2, 6.4)
    whole = []

    def answer(q, ask):
        if "on the floor in this picture" not in q:
            return "no"
        if Image.open(io.BytesIO(ck.asks.photo(ask.id))).size == frame_size(robot):  # the whole picture, from nearer
            whole.append(ask.id)
            return "no"
        near = ask.x is not None and math.hypot(ask.x - spot[0], ask.y - spot[1]) < 4.0
        return "yes" if near else "no"
    agent(ck, answer)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: whole, 150, "asked about the whole picture from nearer")
        time.sleep(5)
        assert phase(ck) != "guarding"
        assert not ck.sentry.session.events and "sentry_event" not in told.kinds()
    finally:
        ck.sentry.stop()
        ck.close()


@pytest.mark.slow
def test_guarding_nobody_answers_it_goes_home_and_tells(tmp_path, quick, monkeypatch):
    monkeypatch.setattr(sn, "GUARD_S", 3.0)
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1, caller=(3.2, 6.4))
    agent(ck, lambda q: "yes" if "lying" in q or "real person" in q else "no")
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "guarding", 150, "guarding somebody lying down")
        wait_for(lambda: "sentry_unanswered" in told.kinds(), 30, "told that nobody answered")
        wait_for(lambda: phase(ck) == "resting" and docked(robot), 90, "home to rest")
        assert [e.kind for e in ck.sentry.session.events] == ["person_down"]
    finally:
        ck.sentry.stop()
        ck.close()


def test_its_points_keep_clear_of_keep_out_zones(tmp_path, quick):
    robot, ck, _ = started(tmp_path)
    try:
        _, pts = ck._sentry_points(ck.patrol_settings.sentry().spacing_m, ck.patrol_settings.sentry().wall_m)
        x, y = pts[len(pts) // 2]
        ck.zone_store.save(ck.map_id, [P.Zone(id="z1", x1=x + 0.5, y1=y - 0.3, x2=x + 1.1, y2=y + 0.3)])
        _, after = ck._sentry_points(ck.patrol_settings.sentry().spacing_m, ck.patrol_settings.sentry().wall_m)
        assert after
        for px, py in after:
            assert math.hypot(max(x + 0.5 - px, 0.0, px - (x + 1.1)), max(y - 0.3 - py, 0.0, py - (y + 0.3))) >= srv.ZONE_ROOM_M
    finally:
        ck.close()


def test_a_command_pauses_it_and_it_goes_on_once_left_alone(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking" and ck.route.progress is not None, 60, "walking")
        r = ck.handle("me", P.GotoPoseMsg(t="goto_pose", x=1.5, y=2.0, yaw=None, name="", via=[]))
        assert r is None or r.ok, r
        wait_for(lambda: phase(ck) == "paused", 10, "paused for the command")
        wait_for(lambda: "sentry_paused" in told.kinds(), 10, "told")  # just after the pause is set
        assert ck.sentry.state().why == "someone"
        wait_for(lambda: phase(ck) == "walking", 90, "going on once left alone")
        assert "sentry_resumed" in told.kinds()
        assert ck.sentry.session.pauses[0].until is not None
    finally:
        ck.sentry.stop()
        ck.close()


def test_a_patrol_due_has_it_make_way_home(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking" and ck.route.progress is not None, 60, "walking")
        assert ck.departure_blocker() == ("sentry_making_way", False)
        assert phase(ck) == "paused" and ck.sentry.state().why == "patrol"
        wait_for(lambda: docked(robot), 90, "home for the patrol")
        assert "sentry_paused" not in told.kinds()  # a patrol is no news
        wait_for(lambda: phase(ck) == "resting", 30, "resting once no patrol runs or waits")
    finally:
        ck.sentry.stop()
        ck.close()


def test_its_range_keeps_its_points_inside(tmp_path, quick):
    robot, ck, told = started(tmp_path)
    try:
        whole = ck._sentry_points(3.0, 0.45)[1]
        ck.sentry_range.save(ck.map_id, [P.Zone(id="r", x1=0.5, y1=0.5, x2=6.0, y2=6.0)])
        inside = ck._sentry_points(3.0, 0.45)[1]
        assert 0 < len(inside) < len(whole)
        assert all(0.5 <= x <= 6.0 and 0.5 <= y <= 6.0 for x, y in inside)
    finally:
        ck.close()


def test_stuck_it_tells_once_and_waits_to_be_freed(tmp_path, quick, monkeypatch):
    monkeypatch.setattr(sn, "STUCK_RETRY_S", 3.0)
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        # off the dock first: failing there it only rests at home, which is not being stuck
        wait_for(lambda: phase(ck) == "walking" and not docked(robot), 30, "walking off the dock")
        ck.sentry.go = lambda x, y, yaw: sn.CommandResult(ok=False, detail="no_route")  # nothing moves it,
        ck.sentry.go_home = lambda: sn.CommandResult(ok=False, detail="no_route")  # not even home
        wait_for(lambda: phase(ck) == "paused" and ck.sentry.state().why == "stuck", 60, "stuck")
        wait_for(lambda: "sentry_paused" in told.kinds(), 10, "told")  # just after the pause is set
        assert [c for c in told.calls if c[0] == "sentry_paused"][0][1][1] == "stuck"
        # STUCK_RETRY_S on it tries again (walking for a moment: three legs fail at once) and is stuck again
        wait_for(lambda: sum(1 for p in ck.sentry.session.pauses if p.why == "stuck") >= 2, 60, "tried again, stuck again")
        assert len(ck.sentry.session.walks) >= 2
        assert sum(1 for c in told.calls if c[0] == "sentry_paused") == 1  # told once for the place
    finally:
        ck.sentry.stop()
        ck.close()


def test_points_out_of_reach_round_it_send_it_home_to_rest_not_stuck(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking", 30, "walking")
        ck.sentry.go = lambda x, y, yaw: sn.CommandResult(ok=False, detail="no_route")  # the points: out of reach
        wait_for(lambda: phase(ck) == "resting" and docked(robot), 120, "home to rest")
        assert not [c for c in told.calls if c[0] == "sentry_paused"]
    finally:
        ck.sentry.stop()
        ck.close()


@pytest.mark.slow
def test_a_point_out_of_reach_again_is_left_out_longer(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking", 30, "walking")
        ck.sentry.go = lambda x, y, yaw: sn.CommandResult(ok=False, detail="no_route")
        wait_for(lambda: ck.sentry.failed, 30, "a point it could not get to")
        i = next(iter(ck.sentry.failed))
        assert ck.sentry.failed[i] == 1 and ck.sentry.away[i] - time.time() <= 5.0
        ck.sentry.failed[i] = len(sn.UNREACHABLE_S)  # out of reach every time so far: the next is for the stretch
        ck.sentry.away = {j: math.inf for j in range(len(ck.sentry.pts)) if j != i}  # it is the one to go to next
        wait_for(lambda: ck.sentry.failed.get(i, 0) > len(sn.UNREACHABLE_S), 60, "out of reach again")
        assert ck.sentry.away[i] == math.inf
    finally:
        ck.sentry.stop()
        ck.close()


@pytest.mark.slow
def test_home_but_not_on_the_dock_it_goes_home_again_and_does_not_walk(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=1, rest_min=1)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking" and not docked(robot), 30, "walking off the dock")
        home, tries = ck.sentry.go_home, []

        def misses():  # 2026-11-21: the way home ended beside the dock, and it rested there without charging
            tries.append(time.time())
            return sn.CommandResult(ok=False, detail="no_route") if len(tries) < 3 else home()
        ck.sentry.go_home = misses
        wait_for(lambda: len(tries) >= 2, 60, "home tried again")
        assert len(ck.sentry.session.walks) == 1 and not docked(robot)  # no walk from where it stands
        walks = []  # how many walks by the time it is docked: the rest only starts there
        wait_for(lambda: docked(robot) and (walks.append(len(ck.sentry.session.walks)) or True), 60, "home on the third try")
        assert len(ck.sentry.session.home_failed) == 2 and walks[0] == 1
        # 2026-12-02: the rest was counted from the first try, so it was over by the time it docked and it walked at once
        time.sleep(0.5 * ck.sentry.minute_s)
        assert len(ck.sentry.session.walks) == 1 and docked(robot)
        assert "sentry_low" not in told.kinds() and "sentry_paused" not in told.kinds()
    finally:
        ck.sentry.stop()
        ck.close()


def test_somebody_behind_is_seen_by_the_back_camera_and_faced(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1, back_detection=True)
    seen_by = []
    spotted = ck.sentry._spotted
    ck.sentry._spotted = lambda s: (seen_by.append(s.camera), spotted(s))[1]
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking" and ck.sentry.walk is not None and ck.sentry.walk.distance > 1.0,
                 60, "on its way")
        assert ck.sentry.cams == ["front", "back"] and ck.sentry.headings == [0.0, math.pi / 2]
        deadline, who = time.time() + 60, None
        while who is None and time.time() < deadline:  # somebody steps in behind it as it drives
            _, pose = robot.get("pose")
            if pose is not None and not ck.sentry.turning and abs(robot.v) > 0.1:
                x, y, yaw = pose
                room = float(robot.world.raycast(x, y, np.array([yaw + math.pi]), max_range=4.0)[0])
                if room >= 1.6:
                    d = min(2.0, room - 0.5)
                    who = MockPerson(x - d * math.cos(yaw), y - d * math.sin(yaw))
                    robot.people.append(who)
                    break
            time.sleep(0.1)
        assert who is not None, "no room behind it"
        wait_for(lambda: ck.sentry.session.events, 60, "somebody seen")
        assert seen_by[0] == "back"
        ev = ck.sentry.session.events[0]
        assert ev.kind == "person" and ev.photo == "e01-front.jpg"  # turned round: the front camera's photo
        assert ev.x is not None and math.hypot(ev.x - who.x, ev.y - who.y) < 1.0
        facing = math.atan2(who.y - ev.from_y, who.x - ev.from_x)
        assert abs(math.remainder(facing - ev.heading, math.tau)) < math.radians(35)
    finally:
        ck.sentry.stop()
        ck.close()



def test_a_light_the_robot_did_not_take_does_not_end_the_watch(tmp_path, quick, monkeypatch):
    """On 2026-11-28 at 21:14 one call putting a light back as a walk ended was not answered: the sentry closed as
    failed and the robot stood where it was until it was sent home for standing there."""
    monkeypatch.setattr(lights, "WAIT_S", 0.01)
    robot, ck, _ = started(tmp_path)
    asked = []

    def light(which, level):  # every other call is not answered
        asked.append((which, level))
        if len(asked) % 2:
            raise RuntimeError("the robot does not answer")
        return 0
    ck.sentry.light = light
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking", 30, "a walk")
        ck.sentry.stop()
        wait_for(lambda: ck.sentry_store.sessions()[0].outcome != "running", 30, "the stretch closed")
        last = ck.sentry_store.sessions()[0]
        assert last.outcome == "stopped"
        assert [a for a in asked if a[1] == 0], "the lights were put back"
    finally:
        ck.close()


def test_a_walk_cut_short_by_the_robots_link_leaves_nothing_watched(tmp_path, quick):
    """On 2026-11-22 the robot's link dropped as a walk ended: putting its lights back failed before the walk let
    go of the streams it watched, and the lidar turned for 29 hours on the charger (rest_on_dock never held)."""
    robot, ck, _ = started(tmp_path)
    lit = []

    def light(which, level):  # the lights go on; putting them back, the link is down
        lit.append(level)
        if len(lit) > len([w for w in ("front", "back") if f"lights_{w}" in robot.features]):
            raise RuntimeError("the robot does not answer")
        return 0
    ck.sentry.light = light
    try:
        assert not robot.store.watched()
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking" and robot.store.watched(), 30, "a walk, watching")
        ck.sentry.stop()
        wait_for(lambda: not robot.store.watched(), 30, "nothing watched any more")
    finally:
        ck.close()


def test_it_stays_on_its_dock_while_the_robot_restarts_itself():
    # 2026-12-02: a Kachaka restarts itself every night about 03:05; that night it was 11 m out on a walk
    window, lead = ("02:50", "03:20"), 20 * 60.0  # a 15 minute walk and the way home
    assert sn.kept_in(t("2026-12-02 02:29"), window, lead) is None  # a walk begun now is home in time
    assert sn.kept_in(t("2026-12-02 02:30"), window, lead) == t("2026-12-02 03:20")
    assert sn.kept_in(t("2026-12-02 03:19"), window, lead) == t("2026-12-02 03:20")
    assert sn.kept_in(t("2026-12-02 03:20"), window, lead) is None
    assert sn.kept_in(t("2026-12-02 03:00"), None, lead) is None  # a robot that does not
    over = ("23:50", "00:10")  # past midnight
    assert sn.kept_in(t("2026-12-02 23:40"), over, lead) == t("2026-12-03 00:10")
    assert sn.kept_in(t("2026-12-03 00:05"), over, lead) == t("2026-12-03 00:10")
    assert sn.kept_in(t("2026-12-03 00:10"), over, lead) is None


def test_in_the_time_the_robot_restarts_itself_it_does_not_walk(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    now = datetime.now()
    ck.sentry.restarts = ((now - timedelta(minutes=5)).strftime("%H:%M"), (now + timedelta(minutes=30)).strftime("%H:%M"))
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "resting", 10, "resting")
        time.sleep(3.0)
        assert phase(ck) == "resting" and docked(robot) and not ck.sentry.session.walks
        ck.sentry.restarts, ck.sentry.rest_until = None, 0.0  # over: it walks
        wait_for(lambda: phase(ck) == "walking", 30, "walking")
    finally:
        ck.sentry.stop()
        ck.close()


def test_a_point_the_robot_says_is_too_narrow_is_left_out_for_the_stretch(tmp_path, quick):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    try:
        ck.sentry.go = lambda x, y, yaw: sn.CommandResult(ok=True)
        ck.sentry.wait = lambda timeout: ("failed", P.Note(code="route_stuck", params={"codes": sn.NARROW}))
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: ck.sentry.session is not None and ck.sentry.session.unreachable, 60, "a point out of reach")
        assert ck.sentry.away and all(t == float("inf") for t in ck.sentry.away.values())
    finally:
        ck.sentry.stop()
        ck.close()


def test_a_place_marked_as_a_thing_standing_there_is_not_told_again_and_can_be_taken_back(tmp_path):
    """2026-12-03: one press on the page a message's link opens stops a thing being told about; the
    automatic rule (told twice, a day apart) stays besides."""
    store = sn.SentryStore(tmp_path)
    now = time.time()
    store.seen_standing("m", (5.9, 12.4), now - 60, told=True)  # told once tonight: not a thing yet
    assert store.stands("m", (5.9, 12.4), now) is None
    store.mark_standing("m", (6.0, 12.3), now)
    assert store.stands("m", (5.9, 12.4), now) is not None and store.stands("x", (5.9, 12.4), now) is None
    store.mark_standing("m", (6.0, 12.3), now, on=False)
    assert store.stands("m", (5.9, 12.4), now) is None
    store.mark_standing("m", (1.0, 1.0), now)  # never told about there: marked all the same
    assert store.stands("m", (1.2, 1.1), now) is not None
    assert store.marked("m", (1.2, 1.1), now) and not store.marked("m", (8.0, 8.0), now)
    for _ in range(2):  # told twice a day apart: a thing standing there, yet nobody marked it
        store.seen_standing("m", (8.0, 8.0), now - 86400 if _ == 0 else now, told=True)
    assert store.stands("m", (8.0, 8.0), now) is not None and not store.marked("m", (8.0, 8.0), now)


def test_the_page_marks_what_it_told_about_as_a_thing_standing_there(tmp_path):
    robot = MockAdapter()
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok"), robot)
    from fastapi.testclient import TestClient
    from amr_cockpit.server import create_app
    c = TestClient(create_app(ck))
    c.post("/api/login", json={"password": "tok"})
    s = P.SentrySession(id="20261202-220001", trigger="schedule", started=time.time() - 3600, until=time.time() + 3600,
                        map_id="mock-office", events=[
                            P.SentryEvent(id="e1", kind="person", at=time.time(), x=5.9, y=12.4, from_x=4.0, from_y=11.0, heading=0.0),
                            P.SentryEvent(id="e2", kind="smoke", at=time.time(), from_x=4.0, from_y=11.0, heading=0.0),
                            P.SentryEvent(id="e3", kind="person_down", at=time.time(), x=4.6, y=2.0, from_x=4.0, from_y=5.0, heading=0.0)])
    ck.sentry_store.save(s)
    r = c.put(f"/api/sentry/sessions/{s.id}/events/e1/standing")
    assert r.status_code == 200 and r.json()["standing"] is True
    assert ck.sentry_store.session(s.id).events[0].standing
    assert ck.sentry_store.stands("mock-office", (5.9, 12.4), time.time()) is not None
    assert c.put(f"/api/sentry/sessions/{s.id}/events/e1/standing?on=false").json()["standing"] is False
    assert ck.sentry_store.stands("mock-office", (5.9, 12.4), time.time()) is None
    assert c.put(f"/api/sentry/sessions/{s.id}/events/e2/standing").status_code == 404  # smoke is not a thing standing
    assert c.put(f"/api/sentry/sessions/{s.id}/events/e3/standing").json()["standing"] is True  # nor lying down
    assert ck.sentry_store.marked("mock-office", (4.6, 2.0), time.time())
    assert c.put("/api/sentry/sessions/20261202-220001/events/e9/standing").status_code == 404
    ck.close()


def test_somebody_lying_down_perhaps_is_told_without_guarding_and_the_walk_goes_on(tmp_path, quick):
    """2026-12-03: the agent cannot tell from 3 m whether somebody lies there: told without the mention,
    not guarded (on 2026-11-28 shoes and bags had them woken twice and the robot standing there)."""
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    spot = (3.2, 6.4)
    phases = []

    def answer(q, ask):
        if "on the floor in this picture" not in q:
            return "no"
        if Image.open(io.BytesIO(ck.asks.photo(ask.id))).size == frame_size(robot):  # the whole picture, from nearer
            return "unsure"
        near = ask.x is not None and math.hypot(ask.x - spot[0], ask.y - spot[1]) < 4.0
        return "yes" if near else "no"
    agent(ck, answer)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: ck.sentry.session is not None and ck.sentry.session.events, 150, "told of it")
        ev = ck.sentry.session.events[0]
        assert ev.kind == "person_down" and ev.unsure
        for _ in range(30):
            phases.append(phase(ck))
            time.sleep(0.1)
        assert "guarding" not in phases
        _, (sess, told_ev, photo) = next(c for c in told.calls if c[0] == "sentry_event")
        assert told_ev.unsure
    finally:
        ck.sentry.stop()
        ck.close()


def test_somebody_lying_down_where_a_thing_is_marked_to_stand_is_told_without_guarding(tmp_path, quick):
    """2026-12-03: shoes and bags by a wall were somebody lying there on 2026-11-28 and -29, the agent saying
    yes from 3 m; marked as a thing standing there, lying down seen there is told without the mention, not guarded."""
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    spot = (3.2, 6.4)
    phases = []

    def answer(q, ask):
        if "on the floor in this picture" not in q:
            return "no"
        if Image.open(io.BytesIO(ck.asks.photo(ask.id))).size == frame_size(robot):  # the whole picture, from nearer
            ck.sentry.store.mark_standing(ck.sentry.map_id(), ck.sentry.state().target, time.time())
            return "yes"
        near = ask.x is not None and math.hypot(ask.x - spot[0], ask.y - spot[1]) < 4.0
        return "yes" if near else "no"
    agent(ck, answer)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: ck.sentry.session is not None and ck.sentry.session.events, 150, "told of it")
        ev = ck.sentry.session.events[0]
        assert ev.kind == "person_down" and ev.unsure and ev.standing
        for _ in range(30):
            phases.append(phase(ck))
            time.sleep(0.1)
        assert "guarding" not in phases
        _, (sess, told_ev, photo) = next(c for c in told.calls if c[0] == "sentry_event")
        assert told_ev.unsure and told_ev.standing
    finally:
        ck.sentry.stop()
        ck.close()


def test_a_stretch_is_handed_over_when_the_robot_goes_on_its_own(tmp_path, quick):
    """The robot's onboard agent took it (docs/onboard.md): the cockpit's stretch ends, handed over, and none starts
    again until the robot is the cockpit's."""
    robot, ck, told = started(tmp_path, walk_min=2, rest_min=1)
    own = {"now": False}
    ck.sentry.held = lambda: own["now"]
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking", 30, "walking")
        own["now"] = True
        wait_for(lambda: ck.sentry.state() is None, 60, "the stretch to end")
        assert ck.sentry_store.sessions()[0].outcome == "handed_over"
        assert not ck.sentry.onboard and not ck.sentry_store.sessions()[0].onboard
        time.sleep(1.0)
        assert ck.sentry.state() is None  # it does not start again meanwhile
    finally:
        ck.close()


def test_no_stretch_starts_before_the_map_is_in(tmp_path, quick):
    """Its points are laid on the map: a stretch begun before it came had none (2026-12-19, "0 points")."""
    robot = MockAdapter()
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), robot)
    assert ck.map is None
    ck.sentry.wanted_manual = time.time() + 600
    assert ck.sentry._wanted(time.time()) is None
    ck.refresh_map()
    assert ck.sentry._wanted(time.time())[0] == "manual"


# ---------- a false alarm known from there, and the cockpit's own model ----------
def own_model(ck, monkeypatch, says):
    """The cockpit's model for the pictures, answering `says(prompt, images)`: a dict, or None for not answering at all."""
    from amr_cockpit import judge
    ck.models.saved = {"judge": {"url": "http://192.0.2.9:11434/v1", "model": "looker"}}

    def chat(m, system, prompt, images=None, timeout=0):
        got = says(prompt, images or [])
        if got is None:
            raise OSError("no route")
        return json.dumps(got)
    monkeypatch.setattr(judge, "chat", chat)


def test_the_same_as_a_false_alarm_is_told_quietly_and_a_new_fire_there_aloud(tmp_path, quick, monkeypatch):
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    more, pairs = {"now": "no"}, []

    def says(prompt, images):
        if len(images) == 2:
            pairs.append(images[0])
            return {"seen": "", "answer": more["now"], "note": "a light on a machine"}
        return {"answer": "yes" if "smoke" in prompt else "no", "note": "a light"}
    own_model(ck, monkeypatch, says)
    monkeypatch.setattr(ck.sentry.store, "lamp", lambda *a, **k: b"then")
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: ck.sentry.no_smoke, 150, "compared with the photo of then")
        wait_for(lambda: ck.sentry.session.events, 10, "recorded")
        ev = ck.sentry.session.events[0]
        assert pairs[0] == b"then" and ev.kind == "smoke" and ev.standing and phase(ck) != "guarding"
        assert "sentry_no_agent" not in told.kinds()
        more["now"] = "yes"
        wait_for(lambda: phase(ck) == "guarding", 150, "more than then: told and guarded")
        assert not ck.sentry.session.events[-1].standing
    finally:
        ck.sentry.stop()
        ck.close()


def test_the_model_out_of_reach_is_told_once_and_told_when_back(tmp_path, quick, monkeypatch):
    from amr_cockpit import judge
    robot, ck, told = started(tmp_path, walk_min=6, rest_min=1)
    monkeypatch.setattr(judge, "RETRY_S", 0.5)
    up = {"now": False}
    own_model(ck, monkeypatch, lambda prompt, images: {"answer": "no", "note": ""} if up["now"] else None)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: "sentry_no_agent" in told.kinds(), 60, "told it does not answer")
        assert phase(ck) == "walking"
        up["now"] = True
        wait_for(lambda: "sentry_sees_again" in told.kinds(), 60, "told it answers again")
        assert told.kinds().count("sentry_no_agent") == 1
    finally:
        ck.sentry.stop()
        ck.close()


def test_what_was_closed_as_no_smoke_is_kept_with_its_photo_until_smoke_there_is_real(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    st, now = ck.sentry_store, time.time()
    ev = P.SentryEvent(id="e1", kind="smoke", at=now, from_x=4.0, from_y=11.0, heading=1.0, photo="e01-front.jpg")
    st.save(P.SentrySession(id="20261230-000000", trigger="schedule", started=now - 60, until=now + 60, map_id="mock-office", events=[ev]))
    st.save_photo("20261230-000000", "e01-front.jpg", b"lamp")
    try:
        def closed(outcome):
            inc = ck.incidents.open("smoke_fire", "sentry", "20261230-000000", "e1", "smoke")
            return ck.close_incident(inc.id, "ann", P.IncidentClose(outcome=outcome), True)
        assert st.lamp("mock-office", (4.0, 11.0, 1.0), now) is None
        assert closed("false_alarm").state == "closed"
        assert st.lamp("mock-office", (4.5, 11.5, 1.2), now) == b"lamp"  # from about there, looking about that way
        assert st.lamp("mock-office", (4.0, 11.0, 1.5), now) is None and st.lamp("mock-office", (5.2, 11.0, 1.0), now) is None and st.lamp("mock-office", (9.0, 11.0, 1.0), now) is None
        assert st.lamp("another map", (4.0, 11.0, 1.0), now) is None
        assert st.lamp("mock-office", (4.0, 11.0, 1.0), now + sn.LAMP_KEEP_S + 60) is None
        closed("fixed_thing")  # the same view: one photo, not two
        assert len(st._lamps()) == 1 and len(list((st.dir / "lamps").glob("*.jpg"))) == 1
        closed("real")
        assert st.lamp("mock-office", (4.0, 11.0, 1.0), now) is None and not list((st.dir / "lamps").glob("*.jpg"))
    finally:
        ck.close()


def test_an_answer_after_the_walk_is_told_and_stops_nobody_elses_drive(tmp_path, quick):
    """A question about a picture may take the model many seconds. Its answer came in while a patrol had the robot: the
    patrol was stopped as if somebody had taken over, and nobody was told of the smoke."""
    robot, ck, told = started(tmp_path)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking", 30, "a walk")
        ck.sentry.pause("patrol")
        wait_for(lambda: not ck.sentry.walking, 10, "the walk over")
        halts = []
        ck.sentry.halt = lambda: halts.append(1)
        _, jpg = robot.get("front")
        w, h = frame_size(robot)
        box = (w // 4, h // 4, w // 4, h // 4)
        for kind in ("smoke", "person_down", "person"):
            ck.sentry._spotted(sn.Sighting(kind, jpg, (4.0, 5.0, 0.0), None if kind == "smoke" else box, "", "front"))
        events = ck.sentry.session.events
        assert [(e.kind, e.unsure) for e in events] == [("smoke", False), ("person_down", True), ("person", False)]
        assert told.kinds().count("sentry_event") == 3 and halts == [] and ck.sentry.pending is None
    finally:
        ck.close()


def test_nothing_sets_off_once_the_sentry_was_stopped(tmp_path, quick):
    robot, ck, _ = started(tmp_path)
    try:
        assert ck.handle("me", P.SentryMsg(t="sentry_start")).ok
        wait_for(lambda: phase(ck) == "walking", 30, "a walk")
        went = []
        ck.sentry.go = lambda *a: went.append(a) or CommandResult(ok=True)
        with ck.sentry.lock:
            ck.sentry.flags.add("stop")
        ck.sentry._approach((8.0, 8.0), 1.0)
        assert went == [] and not ck.sentry._turn(0.5, 1.0)
    finally:
        ck.close()
