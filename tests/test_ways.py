"""Places the robot has often not got to lately, found from its own drives (docs/assistant.md, What it finds out by itself)."""
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import protocol as P
from amr_cockpit import ways as W
from amr_cockpit.adapters.base import CommandResult
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.route_runner import Finish
from amr_cockpit.server import Cockpit, create_app

DAY = 86400
NOON = datetime(2026, 12, 10, 14, 0).timestamp()
NAMES = {"meeting": "Meeting room", "printer": "Printer"}


def drives(tmp_path, *went):
    """`went`: (day, reason) of drives to the meeting room."""
    w = W.Ways(tmp_path)
    for day, reason in went:
        w.went("m", "meeting", reason, NOON + day * DAY)
    return w


def often(w, day, map_id="m"):
    return w.often(map_id, NAMES, NOON + day * DAY + 3600)


def test_three_in_a_week_are_often_and_two_are_not(tmp_path):
    w = drives(tmp_path, (0, "blocked"), (1, ""), (2, "blocked"))
    assert often(w, 2) == []
    w.went("m", "meeting", "stuck", NOON + 3 * DAY)
    (o,) = often(w, 3)
    assert (o.name, o.went, len(o.missed), o.reason, o.part) == ("Meeting room", 4, 3, "blocked", "afternoon")
    assert W.said([o], "en") == "Lately I often did not get to Meeting room in the afternoon: 3 of 4 times."
    assert W.said([o], "zh-TW") == "「Meeting room」最近下午常過不去，4 次有 3 次沒到。"
    assert often(w, 3, "another map") == [] and w.often("m", {"printer": "Printer"}) == []


def test_spread_over_weeks_they_are_not_often(tmp_path):
    assert often(drives(tmp_path, (0, "blocked"), (6, "blocked"), (12, "blocked")), 12) == []


@pytest.mark.parametrize(("then", "day", "told"), [([(3, "")], 3, True), ([(3, ""), (4, "")], 4, False), ([], 15, True), ([], 17, False),
                                                    ([(3, ""), (4, ""), (5, "blocked")], 5, False)])
def test_it_goes_away_by_itself(tmp_path, then, day, told):
    w = drives(tmp_path, (0, "blocked"), (1, "blocked"), (2, "blocked"), *then)
    assert bool(often(w, day)) is told


def test_tries_of_one_and_the_same_count_once(tmp_path):
    w = W.Ways(tmp_path)
    for k in range(4):
        w.went("m", "meeting", "blocked", NOON + k * 60)
    assert len(w._read().drives) == 1
    w.went("m", "meeting", "", NOON + 300)  # it got there after all
    assert [d.reason for d in w._read().drives] == [""]


def test_deleted_it_takes_three_more_and_deleting_can_be_taken_back(tmp_path):
    w = drives(tmp_path, (0, "blocked"), (1, "blocked"), (2, "blocked"))
    w.forget("m", "meeting", NOON + 2 * DAY + 1)
    assert often(w, 2) == []
    w.forget("m", "meeting", None)
    assert len(often(w, 2)) == 1
    w.forget("m", "meeting", NOON + 2 * DAY + 1)
    for day in (3, 4, 5):
        assert often(w, day) == []
        w.went("m", "meeting", "blocked", NOON + day * DAY)
    assert len(often(w, 5)) == 1


@pytest.fixture
def ck(tmp_path):
    c = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8"], voice=False), MockAdapter())
    c.start()
    end = time.monotonic() + 20
    while (c.map is None or not c.places) and time.monotonic() < end:
        time.sleep(0.05)
    yield c
    c.close()


def test_only_what_the_way_did_is_noted(ck, monkeypatch):
    place, ends = ck.places[0], []
    monkeypatch.setattr(ck, "_drive", lambda *a, **k: ends.pop(0)[0])
    result = {}
    monkeypatch.setattr(ck.route, "wait", lambda run, timeout=None: result["now"])
    for start, end in ((True, ("arrived", None)), (True, ("cancelled", None)), (True, ("failed", P.Note(code="battery_low"))),
                       (True, ("failed", P.Note(code="robot_unreachable"))), (True, ("failed", P.Note(code="route_blocked")))):
        ends.append((CommandResult(ok=start), end))
        result["now"] = end
        before = len(ck.ways._read().drives)
        ck.go(place.x, place.y, Finish(kind="place", place=place.id), place.name)
        time.sleep(0.2)
        assert (len(ck.ways._read().drives) > before) is (end[0] == "arrived" or end[1] is not None and end[1].code == "route_blocked"), end
    ends += [(CommandResult(ok=True), None), (CommandResult(ok=False, detail="goal_in_zone"), None)]
    n = len(ck.ways._read().drives)
    ck.go(1, 1, Finish(kind="point", yaw=None), "")
    ck.go(place.x, place.y, Finish(kind="place", place=place.id), place.name)
    time.sleep(0.2)
    assert len(ck.ways._read().drives) == n and [d.reason for d in ck.ways._read().drives] == ["", "blocked"]


def test_it_is_said_with_the_plan_and_listed_in_the_settings(ck):
    place, other = ck.places[0], ck.places[1]
    for k in range(3):
        ck.ways.went(ck.map_id, place.id, "blocked", time.time() - (3 - k) * DAY)
    step = P.AssistantStep(do="goto", place=place.id)
    assert place.name in ck._ways_ahead([step], "en") and ck._ways_ahead([step.model_copy(update={"place": other.id})], "en") == ""
    http = TestClient(create_app(ck), client=("127.0.0.1", 5000))
    (way,) = http.get("/api/assistant/memory").json()["ways"]
    assert way["place"] == place.id and len(way["missed"]) == 3
    assert http.delete(f"/api/assistant/ways/{place.id}").status_code == 200 and http.get("/api/assistant/memory").json()["ways"] == []
    http.put(f"/api/assistant/ways/{place.id}")
    assert len(http.get("/api/assistant/memory").json()["ways"]) == 1
