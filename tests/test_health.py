"""The robot's health over time: what is written down, and a window of it."""
import time

from fastapi.testclient import TestClient

from amr_cockpit import health
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app


class Robot:
    def __init__(self):
        self.status, self.at = None, 0.0
        self.pose, self.pose_at = None, 0.0

    def set(self, at, **status):
        self.at = at
        self.status = {"battery": 80, "power": "discharging", "command": None, "errors": [], **status}

    def get(self, name):
        return (self.at, self.status) if name == "status" else (self.pose_at, self.pose)

    def error_texts(self, code):
        return {"en": f"error {code}"}


def test_changes_are_written_down_as_they_happen(tmp_path):
    r = Robot()
    log = health.HealthLog(tmp_path, r, lambda: False)
    t = 1_000_000.0
    r.set(t)
    log.check(t)
    r.set(t + 10, errors=[{"code": 22002}])
    log.check(t + 10)
    r.set(t + 20, errors=[])
    log.check(t + 20)
    log.check(t + 40)  # nothing from the robot for 20 s: it cannot be reached
    r.set(t + 50, power="charging")
    log.check(t + 50)  # back, and on the dock
    r.set(t + 60, power="full")
    log.check(t + 60)
    rows = log.rows(t - 1, t + 100)
    assert [(row["event"], row.get("codes")) for row in rows] == [
        ("error", [22002]), ("error_cleared", [22002]), ("unreachable", None), ("reachable", None)]
    assert rows[0]["texts"] == {"22002": {"en": "error 22002"}}
    r.set(t + 70, power="discharging")
    log.check(t + 70)
    assert log.rows(t + 65, t + 100)[-1]["event"] == "discharging"


def test_a_window_counts_reachability_patrols_and_errors_that_come_back():
    t0 = 1_000_000.0
    rows = []
    for i in range(120):  # two hours of samples, the robot unreachable for the last 30 minutes
        rows.append({"t": t0 + i * 60, "up": i < 90, "battery": 90 - i // 6 if i < 90 else None,
                     "power": "charging" if i < 30 else "discharging", "errors": [], "patrol": 40 <= i < 70})
    rows += [{"t": t0 + 600, "event": "error", "codes": [7], "texts": {"7": {"en": "bumper"}}},
             {"t": t0 + 4000, "event": "error", "codes": [7, 9]}]
    doc = health.summarize(rows, t0, t0 + 7200)
    assert doc.samples == 120 and abs(doc.up_share - 0.75) < 1e-9 and doc.patrol_minutes == 30
    assert doc.battery_low == 90 - 89 // 6
    assert len(doc.points) == 120 and doc.step == 60  # a two-hour window: one point a minute
    assert doc.points[0].charging == 1 and doc.points[100].up == 0 and doc.points[100].battery is None
    assert [(e.code, e.times, e.texts) for e in doc.errors] == [(7, 2, {"en": "bumper"}), (9, 1, {})]
    assert [e.t for e in doc.events] == [t0 + 4000, t0 + 600]  # newest first
    week = health.summarize(rows, t0, t0 + 7 * 86400)
    assert week.step == 600 and len(week.points) == 12  # ten-minute steps for a week


def test_the_page_gets_a_window(tmp_path):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok")
    ck = Cockpit(cfg, MockAdapter())
    c = TestClient(create_app(ck))
    c.post("/api/login", json={"password": "tok"})
    ck.health._write({"t": time.time() - 60, "up": True, "battery": 55, "power": "discharging", "errors": [],
                      "patrol": False, "command": False})
    doc = c.get("/api/health?hours=2").json()
    assert doc["samples"] == 1 and doc["points"][0]["battery"] == 55 and doc["up_share"] == 1


def test_a_robot_silent_for_a_while_is_told_and_so_is_its_return(tmp_path):
    r, told = Robot(), []
    log = health.HealthLog(tmp_path, r, lambda: False, offline=lambda back, since: told.append((back, since)))
    t = 1_000_000.0
    r.set(t)
    log.check(t)
    log.check(t + 30)  # silent from here on
    log.check(t + 30 + health.OFFLINE_TELL_S - 1)
    assert told == []  # not long enough: a reboot or a short Wi-Fi drop
    log.check(t + 30 + health.OFFLINE_TELL_S)
    log.check(t + 30 + health.OFFLINE_TELL_S + 60)
    assert told == [(False, t + 30)]  # once
    r.set(t + 2000)
    log.check(t + 2000)
    assert told == [(False, t + 30), (True, t + 30)]


def test_a_robot_that_never_answered_since_the_start_is_told_too(tmp_path):
    r, told = Robot(), []
    log = health.HealthLog(tmp_path, r, lambda: False, offline=lambda back, since: told.append((back, since)))
    t = 1_000_000.0
    log.check(t)
    log.check(t + health.OFFLINE_TELL_S)
    assert told == [(False, t)]


def test_a_short_drop_is_not_told_when_it_comes_back(tmp_path):
    r, told = Robot(), []
    log = health.HealthLog(tmp_path, r, lambda: False, offline=lambda back, since: told.append((back, since)))
    t = 1_000_000.0
    r.set(t)
    log.check(t)
    log.check(t + 60)
    r.set(t + 120)
    log.check(t + 120)
    assert told == []


def test_while_the_robot_is_silent_the_schedule_keeps_its_routes_and_waits_for_it(tmp_path):
    from amr_cockpit import protocol as P
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())  # not started: silent
    ck.map_archive.mark_current("office-map")
    stop = P.PatrolStop(id="a", name="A", x=1.0, y=2.0)
    trial = P.PatrolTrial(run="r0", at=0.0, geometry="g")
    ck.patrol_store.save_route(P.PatrolRoute(id="night", name="Night", map_id="office-map", stops=[stop], trial=trial))
    ck.patrol_store.save_route(P.PatrolRoute(id="other", name="Other", map_id="another-map", stops=[stop]))
    assert ck.map is None and [(r.id, r.validated) for r in ck._schedulable()] == [("night", True)]
    assert ck.departure_blocker() == ("robot_unreachable", False)


def test_back_from_a_restart_somewhere_else_than_it_stood_it_may_be_lost(tmp_path):
    # 2026-12-02 03:07: out of reach for four minutes at (0.60, 12.11), then at (-10.46, 8.75) and no way home
    r = Robot()
    log = health.HealthLog(tmp_path, r, lambda: False)
    t = 1_000_000.0

    def at(now, pose, **status):
        r.set(now, **status)
        r.pose, r.pose_at = pose, now
        log.check(now)

    at(t, (0.6, 12.1, 0.0))
    log.check(t + 30)
    log.check(t + 280)  # silent for four minutes
    at(t + 290, (-10.46, 8.75, 0.0))
    assert log.jumped["m"] == 11.6 and log.jumped["minutes"] == 4
    at(t + 300, (-10.46, 8.75, 0.0))
    assert log.jumped is not None  # until it charges again
    at(t + 900, (0.9, 1.3, 0.0), power="charging")
    assert log.jumped is None
    # back where it stood, or after a short drop, or onto its dock: not lost
    at(t + 1000, (3.0, 3.0, 0.0))
    log.check(t + 1300)
    at(t + 1310, (3.5, 3.0, 0.0))
    assert log.jumped is None
    log.check(t + 1330)
    at(t + 1340, (9.0, 3.0, 0.0))  # 20 s: it drove on meanwhile
    assert log.jumped is None
    log.check(t + 1700)
    at(t + 1710, (0.9, 1.3, 0.0), power="charging")
    assert log.jumped is None


def test_how_long_charging_takes_goes_by_each_percent(tmp_path):
    log = health.HealthLog(tmp_path, Robot(), lambda: False)
    t, now = time.time() - 40000, time.time()
    for b in [*range(55, 90), *(b for b in range(90, 100) for _ in range(3)), 100, 100, 100]:  # the last ones take three times as long
        log._write({"t": t, "up": True, "battery": b, "power": "charging"})
        t += 60
    assert 60 < log.minutes_to_full(55, now) < 70 and 27 < log.minutes_to_full(90, now) <= 30
    assert log.minutes_to_full(1, now) is None  # hardly any of it seen
    assert health.HealthLog(tmp_path / "new", Robot(), lambda: False).minutes_to_full(50) is None
