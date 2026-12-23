"""Auto re-shoot (reshoot.py): the series' rounds with a stand-in for the capture runner, then one with the
simulated robot."""
import math
import threading
import time

import pytest

from amr_cockpit import capture as cap
from amr_cockpit import capture_plans as cp
from amr_cockpit import protocol as P
from amr_cockpit import reshoot as rs
from amr_cockpit.adapters.base import CommandResult
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit


def wait(cond, secs):
    deadline = time.time() + secs
    while not cond() and time.time() < deadline:
        time.sleep(0.05)
    return cond()


def test_points_are_taken_nearest_first():
    assert rs.nearest_first([(5, 0), (1, 0), (3, 0)], (0, 0)) == [(1, 0), (3, 0), (5, 0)]
    assert rs.nearest_first([], (0, 0)) == []


class Robot:
    def __init__(self, battery=90, power="discharging"):
        self.status = {"battery": battery, "power": power, "command": None, "errors": [], "shelf": None, "manual": False}

    def get(self, what):
        if what == "status":
            return time.time(), dict(self.status)
        if what == "pose":
            return time.time(), (0.0, 0.0, 0.0)
        return 0.0, None


class Store:
    def __init__(self):
        self.kept = {}

    def run(self, run_id):
        return self.kept.get(run_id)


class Capture:
    """Each run is over a moment after it starts, with the share of surfaces clear that `shares` says next, all
    runs so far together; the merged set carries the same."""

    def __init__(self, shares, respins=((2.0, 0.0), (1.0, 0.0))):
        self.shares, self.respins = list(shares), [tuple(p) for p in respins]
        self.live, self.store, self.n, self.started = None, Store(), 0, []
        self.merges = []

    def quality(self, share):
        return P.CaptureQuality(targets=100, clear=round(share * 100), respins=self.respins)

    def start(self, settings, points=(), parent=None, plan_id=None, stay=False, outcome="completed"):
        self.n += 1
        rid = f"20261112-00000{self.n}"
        self.started.append((list(points), parent, plan_id, stay))
        share = self.shares.pop(0)
        run = P.CaptureRun(id=rid, route="", name="Office", settings=P.CaptureSettings(), started=time.time(),
                           ended=time.time(), outcome=outcome, quality=self.quality(share), photos=10)
        self.live = P.CaptureLive(run=rid, name="Office", phase="driving", started=time.time(), photos=0, bytes=0,
                                  dropped=0, spins_done=0, spins_planned=1)

        def end():
            time.sleep(0.2)
            self.store.kept[rid] = run
            self.live = None
        threading.Thread(target=end, daemon=True).start()
        return CommandResult(ok=True)

    def merge(self, runs, into=None):
        self.merges.append([r.id for r in runs])
        last = runs[-1]
        merged = last.model_copy(update={"id": into or "20261112-009999", "merged": [r.id for r in runs]})
        self.store.kept[merged.id] = merged  # kept, as the runner keeps its sets
        return merged


def series(capture, robot=None, auto=None, homes=None):
    homes = [] if homes is None else homes

    def go_home():
        homes.append(time.time())
        if robot is not None:
            robot.status["power"] = "charging"
        return CommandResult(ok=True)
    a = rs.AutoReshoot(robot or Robot(), capture, rs.SeriesStore(series.tmp), start_capture=capture.start,
                       go_home=go_home, route_done=lambda timeout: "arrived")
    assert a.start("office", auto or P.CaptureAuto()).ok
    return a, homes


def done(a):
    assert wait(lambda: a.live is None, 10)
    return a.store.all()[0]


def test_it_re_shoots_until_enough_is_clear_and_then_goes_home(tmp_path):
    series.tmp = tmp_path
    c = Capture([0.5, 0.7, 0.85])
    a, homes = series(c)
    s = done(a)
    assert s.outcome == "reached" and s.shares == [0.5, 0.7, 0.85] and len(s.runs) == 3
    assert c.started[0] == ([], None, "office", True)  # the plan's run, staying where it ends
    first = s.runs[0]
    assert all(st == ([(1.0, 0.0), (2.0, 0.0)], first, None, True) for st in c.started[1:])  # nearest first
    assert c.merges == [s.runs[:2], s.runs] and s.merged == "20261112-009999" and len(homes) == 1


def test_the_rounds_run_out(tmp_path):
    series.tmp = tmp_path
    c = Capture([0.5, 0.6])
    s = done(series(c, auto=P.CaptureAuto(rounds=1))[0])
    assert s.outcome == "rounds_used" and len(s.runs) == 2


def test_nothing_left_to_turn_at(tmp_path):
    series.tmp = tmp_path
    c = Capture([0.5], respins=())
    s = done(series(c)[0])
    assert s.outcome == "no_more" and len(s.runs) == 1 and s.merged == s.runs[0]  # the plan's run is the set


def test_under_charge_below_it_charges_up_first(tmp_path):
    series.tmp = tmp_path
    robot = Robot(battery=30)
    c = Capture([0.5, 0.9])
    a, homes = series(c, robot)
    assert wait(lambda: a.live is not None and a.live.phase == "charging", 5)
    assert len(homes) == 1 and c.n == 1  # home, and no re-shoot yet
    robot.status["battery"] = 79
    time.sleep(0.8)
    assert c.n == 1
    robot.status["battery"] = 80
    s = done(a)
    assert s.outcome == "reached" and c.n == 2 and len(homes) == 1  # off the dock it went, and home again: docked


def test_a_stopped_run_ends_it_where_it_is(tmp_path):
    series.tmp = tmp_path
    c = Capture([0.5])
    start = c.start
    c.start = lambda *a, **k: start(*a, **k, outcome="stopped")
    s, homes = series(c)
    s = done(s)
    assert s.outcome == "stopped" and not homes


def test_a_re_shoot_stopped_short_still_joins_the_set(tmp_path):
    series.tmp = tmp_path
    c = Capture([0.5, 0.6])
    start = c.start
    c.start = lambda *a, **k: start(*a, **k, outcome="stopped" if c.n == 1 else "completed")
    s = done(series(c)[0])
    assert s.outcome == "stopped" and len(s.runs) == 2 and s.shares == [0.5]
    assert c.merges == [s.runs] and s.merged == "20261112-009999"  # its photos are in the set all the same


@pytest.mark.slow
def test_a_plan_and_a_re_shoot_with_the_simulated_robot(tmp_path, monkeypatch):
    monkeypatch.setattr(cap, "RESPIN_MAX", 2)
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    assert ck.teleop.take("me")
    area = P.CaptureArea(x1=3.0, y1=0.5, x2=7.5, y2=6.0, lane_every_m=3.0, single_every_m=3.0)
    lay = ck.capture_layout(area)
    turns = [t.model_copy(update={"rounds": 1}) for t in lay.turns[:2]]
    first = lay.path[0].points
    end = max(cp.on_line(first, t.x, t.y)[0] for t in turns) + 0.5
    path = [lay.path[0].model_copy(update={"points": cp.stretch(first, 0.0, end)})]
    ck.save_capture_plan(P.CapturePlan(id="office", name="Office", map_id="mock-office", area=area, path=path,
                                       turns=turns, settings=P.CaptureSettings(spin_speed=0.8, drive_speed=0.3)))
    r = ck.handle("me", P.CaptureAutoStartMsg(t="capture_auto_start", plan="office",
                                              auto=P.CaptureAuto(target=1.0, rounds=1)))
    assert r is not None and r.ok, r
    assert ck.departure_blocker() == ("capture_running", False)
    assert wait(lambda: ck.reshoot.live is not None and ck.reshoot.live.round == 1, 240), ck.reshoot.state()
    one = ck.capture_store.run(ck.series_store.all()[0].runs[0])
    assert one.outcome == "completed" and one.quality is not None and one.quality.respins
    assert ck.capture.live is not None and ck.capture.live.run != one.id  # the re-shoot, straight on from there
    assert wait(lambda: ck.reshoot.live is None, 300), ck.reshoot.state()
    s = ck.series_store.all()[0]
    assert s.outcome == "rounds_used" and len(s.runs) == 2 and len(s.shares) == 2
    again = ck.capture_store.run(s.runs[1])
    assert again.parent == one.id and len(again.points) <= 2
    merged = ck.capture_store.run(s.merged)
    assert merged.merged == s.runs and merged.photos == one.photos + again.photos > 0
    assert merged.quality is not None and merged.quality.clear >= one.quality.clear  # more seen, not less
    photos = list((ck.capture_store.dir(merged.id) / "photos").iterdir())
    assert len(photos) == merged.photos and all(p.stat().st_nlink >= 2 for p in photos)  # hard links
    assert math.isclose(s.shares[-1], merged.quality.clear / merged.quality.targets, abs_tol=0.001)
    assert wait(lambda: ck.robot.get("status")[1]["power"] in ("charging", "full"), 60)  # home once done
