"""Looking for something or someone (finder.py) with the simulated robot."""
import threading
import time

from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit


def started(tmp_path, **mock):
    robot = MockAdapter(**mock)
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), robot)
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    assert ck.teleop.take("me")
    return robot, ck


def wait_end(ck, secs=240):
    deadline = time.time() + secs
    while ck.finder.live is not None and time.time() < deadline:
        time.sleep(0.2)
    assert ck.finder.live is None, ck.finder.state()
    return ck.find_store.runs()[0]


# The lower left room, by the dock: lanes along its walls and between them, so turns to look from.
AREA = P.CaptureArea(x1=0.5, y1=0.5, x2=7.9, y2=4.0, lane_every_m=3.0, single_every_m=3.0)


def test_someone_is_found_by_the_detector_alone_and_it_stays_there(tmp_path):
    robot, ck = started(tmp_path, caller=(4.6, 2.2))
    req = P.FindRequest(what="someone", kind="person", source="area", area=AREA, headings=6)
    r = ck.handle("me", P.FindStartMsg(t="find_start", request=req))
    assert r is not None and r.ok, r
    assert not ck.start_patrol("r").ok  # nothing else drives meanwhile
    run = wait_end(ck)
    assert run.outcome == "found" and len(run.found) == 1 and run.found[0].by == "detector"
    hit = run.found[0]
    assert hit.x is not None and abs(hit.x - 4.6) < 0.6 and abs(hit.y - 2.2) < 0.6  # about where they are
    assert ck.find_store.photo(run.id, hit.photo) is not None
    assert robot.get("status")[1]["power"] != "charging"  # it stayed there


def test_something_else_needs_an_agent_and_its_yes(tmp_path):
    robot, ck = started(tmp_path)
    req = P.FindRequest(what="a cardboard box", source="area", area=AREA, headings=4, stay=False)
    assert ck.handle("me", P.FindStartMsg(t="find_start", request=req)).error.note.code == "no_agent"
    ck.asks.agents(+1)
    asked = []

    def agent():  # says yes the third time it is asked
        seen = 0
        while ck.finder.live is not None or seen == 0:
            for e in ck.events.since(seen):
                seen = e.seq
                if e.t == "ask":
                    asked.append(e.question)
                    ck.asks.answer(e.id, P.AskAnswer(answer="yes" if len(asked) == 3 else "no", note="a box"))
            time.sleep(0.05)
    threading.Thread(target=agent, daemon=True).start()
    assert ck.handle("me", P.FindStartMsg(t="find_start", request=req)).ok
    run = wait_end(ck)
    assert run.outcome == "found" and len(asked) == 3 and run.found[0].note == "a box"
    assert "cardboard box" in asked[0]
    assert wait_charging(robot)  # stay off: home again


def wait_charging(robot, secs=60):
    deadline = time.time() + secs
    while time.time() < deadline:
        if robot.get("status")[1]["power"] == "charging":
            return True
        time.sleep(0.2)
    return False
