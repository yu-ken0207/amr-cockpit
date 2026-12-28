"""Answering from a photo taken earlier, and offering to go and look now (earlier.py, assistant.py)."""
import json
import math
import time

import pytest

from amr_cockpit import assistant as A
from amr_cockpit import earlier
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.patrol import PatrolStore
from amr_cockpit.server import Cockpit
from test_assistant import CTX, Robot, Scripted, jpeg, proposed, until

NOW = 0.0  # set anew for each test: a full run takes long enough to age it
SEEN = '{"seen": true, "answer": "Two boxes.", "sure": true}'
NOT_SEEN = '{"seen": false, "answer": "A wall.", "sure": true}'


@pytest.fixture(autouse=True)
def now(monkeypatch):
    monkeypatch.setitem(globals(), "NOW", time.time())


def run(store, at, frames, map_id="m"):
    """A patrol at `at` with photos (x, y, yaw, brightness, areas masked)."""
    rid = time.strftime("%Y%m%d-%H%M%S", time.localtime(at))
    (store.runs_dir / rid / "photos").mkdir(parents=True)
    store.save_run(P.PatrolRun(id=rid, route="r", name="r", map_id=map_id, trigger="manual", started=at, ended=at + 60,
                               outcome="completed", trial=False, docked=True, stops=[], distance=0))
    out = []
    for i, (x, y, yaw, level, masked) in enumerate(frames):
        store.save_photo(rid, f"f{i}.jpg", jpeg(level))
        out.append(P.PatrolFrame(t=at + i, camera="front", x=x, y=y, yaw=yaw, photo=f"f{i}.jpg", masked=[(0, 0, 9, 9)] * masked))
    store.save_track(rid, P.PatrolTrack(frames=out))
    return rid


def test_a_photo_counts_when_it_shows_what_the_robot_would_see_there(tmp_path):
    store, own = PatrolStore(tmp_path), tmp_path / "own"
    run(store, NOW - 30 * 3600, [(0, 0, 0, 90, 0)])  # too old
    run(store, NOW - 7200, [(0.8, 0, 0, 90, 0), (0.1, 0, math.tau, 90, 1), (1.4, 0, 0, 90, 0), (0, 0, math.pi, 90, 0)])
    run(store, NOW - 3600, [(0, 0, 0, 90, 0)], map_id="another")

    def got(hours=24.0, **kw):
        return [(round((NOW - s.at) / 60), s.path.name, s.masked) for s in earlier.of_place(store, own, "m", 0, 0, 0, hours, **kw)]

    assert got() == [(120, "f1.jpg", 1)]  # the nearest view of a visit, not the ones off to the side or behind
    assert got(light=lambda p: float(p.name == "f0.jpg")) == [(120, "f0.jpg", 0)]  # unless another is better lit
    assert got(0) == [] and got(1) == [] and earlier.of_place(store, own, None, 0, 0, 0, 24) == []
    (own / "t").mkdir(parents=True)
    (own / "t" / "01.jpg").write_bytes(jpeg(90))
    earlier.keep(own / "t" / "01.jpg", NOW - 600, 0.2, 0, 0.1, "m", 0)
    (own / "t" / "02.json").write_text("{")
    assert got() == [(10, "01.jpg", 0), (120, "f1.jpg", 1)]  # what the assistant looked at counts too, latest first


@pytest.fixture
def cockpit(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    ck.start()
    assert until(lambda: ck.map_id is not None)  # set last, after the places
    place = next(p for p in ck.places if p.id != "home")

    def set_up(recent=True, plan=(), look=(), photo=(), hours=24.0):
        for at, level, masked in photo:
            run(ck.patrol_store, NOW - at, [(place.x, place.y, place.theta, level, masked)], ck.map_id)
        steps = [{"do": "goto", "place": place.id}, {"do": "look", "question": "Any boxes?"}, {"do": "home"}]
        first = json.dumps({"reply": "I go and see.", "recent": recent, "steps": steps})
        models = Scripted([first, *plan], [json.dumps({"reply": "Done.", "steps": [], "done": True})], look)
        robot = Robot({"look": P.StepReport(result="ok", found="Any boxes? None now.", note="None now.", new=True)})
        ck.assistant.models, ck.assistant.do = models, robot
        robot.let_go = lambda *a: None
        ck.assistant.context = lambda: {**CTX, "places": [(place.id, place.name, "")]}
        ck.assistant.limits = A.Limits(photo_hours=hours)
        return models, robot

    yield ck, place, set_up
    ck.close()


def said(ck):
    return ck.assistant.live.turns[-1]


def test_it_answers_from_the_photo_says_when_and_goes_only_when_told(cockpit):
    ck, place, set_up = cockpit
    models, robot = set_up(photo=[(3 * 3600 + 20 * 60, 90, 2)], look=[SEEN])
    live = proposed(ck.assistant, f"any boxes at {place.name}?")
    assert live.state == "proposed" and live.offer and robot.done == []
    assert said(ck).text.startswith("Two boxes.\nThat photo is from") and "3 h 20 min ago. Shall I go and look now?" in said(ck).text
    assert abs(said(ck).taken - (NOW - 12000)) < 2 and (ck.assistant.photos / said(ck).photo).is_file()
    assert "2 area(s)" in models.asked[-1][1] and place.name in models.asked[-1][1]  # masked people are still people
    assert ck.teleop.owner is None  # nobody's controls were taken for an answer
    ck.teleop.take("p1")
    assert ck.handle("p1", P.AssistantStartMsg(t="assistant_start")).ok
    assert until(lambda: ck.assistant.live.state == "done") and robot.done == ["goto", "look"] and not ck.assistant.live.offer


def test_yes_in_words_goes_no_does_not_and_a_new_question_is_one(cockpit):
    ck, place, set_up = cockpit
    models, robot = set_up(plan=['{"reply": "", "go": true, "steps": []}'], photo=[(3600, 90, 0)], look=[SEEN])
    proposed(ck.assistant)
    ck.teleop.take("p2")
    ck.assistant.say("p1", "ann", "yes", "en")  # somebody else drives: it says so, and still offers
    assert until(lambda: "cannot set off" in said(ck).text) and ck.assistant.live.offer and robot.done == []
    ck.teleop.drop("p2")
    models.script["plan"] = ['{"reply": "", "go": true, "steps": []}']
    ck.assistant.say("p1", "ann", "yes", "en")
    assert until(lambda: ck.assistant.live.state == "done") and robot.done == ["goto", "look"]
    assert ck.assistant.live.goal == "go and do it" and "They say: yes" in models.asked[-2][2]

    models, robot = set_up(plan=['{"reply": "All right.", "steps": []}'], look=[SEEN])
    proposed(ck.assistant)
    ck.assistant.say("p1", "ann", "no thanks", "en")
    assert until(lambda: ck.assistant.live.state == "idle") and not ck.assistant.live.offer and robot.done == []
    models, robot = set_up(look=[SEEN])
    models.script["plan"] = ['{"reply": "", "go": true, "steps": []}']
    proposed(ck.assistant, "go on")  # yes, to nothing that was offered
    assert ck.assistant.live.state == "idle" and robot.done == []


def test_dark_or_without_the_thing_it_says_so_and_never_guesses(cockpit):
    ck, place, set_up = cockpit
    models, _ = set_up(look=[])
    assert proposed(ck.assistant).offer and said(ck).text.startswith(f"There is no recent photo of {place.name}")
    models, _ = set_up(photo=[(3600, 10, 0), (7200, 90, 0)], look=[NOT_SEEN])
    assert proposed(ck.assistant).offer and "is too dark or does not show it" in said(ck).text and said(ck).photo is None
    assert [j for j, *_ in models.asked] == ["plan", "look"]  # the dark one was not asked about
    models, _ = set_up(look=[SEEN])
    assert proposed(ck.assistant).offer and said(ck).text.startswith("Two boxes.")  # the lit one, from before


def test_told_to_go_or_switched_off_or_no_answer_it_plans_the_drive(cockpit):
    ck, place, set_up = cockpit
    for kw in ({"recent": False}, {"hours": 0.0}, {"look": []}):
        models, robot = set_up(**{"look": [SEEN], **kw}, photo=[(3600 + 60 * len(str(kw)), 90, 0)])
        live = proposed(ck.assistant)
        assert live.state == "proposed" and not live.offer and said(ck).text == "I go and see." and robot.done == [], kw


@pytest.mark.parametrize("lang, ago, want", [
    ("zh-TW", 200 * 60, ("今天 12:40", "3 小時 20 分鐘")), ("zh-TW", 20, ("今天 15:59", "不到 1 分鐘")),
    ("en", 20 * 3600, ("yesterday 20:00", "20 h")), ("ja", 50 * 3600, ("12/21 14:00", "50時間"))])
def test_when_and_how_long_ago_in_words(lang, ago, want):
    now = time.mktime((2026, 12, 23, 16, 0, 0, 0, 0, -1))
    assert A.said_when(now - ago, now, A.EARLIER[lang]) == want


def test_a_photo_it_looks_at_is_kept_with_where_its_camera_stood(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    ck.start()
    try:
        assert until(lambda: ck.map_id is not None)
        doer = ck.assistant.earlier.__self__
        assert until(lambda: doer._frame() is not None)
        jpg, pose = doer._frame()
        name = doer._keep("20261223-090000", jpg, pose)
        shots = earlier.of_place(ck.patrol_store, doer.photos, ck.map_id, pose[0], pose[1], pose[2], 1)
        assert [s.path.name for s in shots] == [name]  # found again by its place
    finally:
        ck.close()
