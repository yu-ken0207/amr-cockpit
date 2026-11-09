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

    def set(self, at, **status):
        self.at = at
        self.status = {"battery": 80, "power": "discharging", "command": None, "errors": [], **status}

    def get(self, name):
        return self.at, self.status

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
    c.post("/api/login", json={"token": "tok"})
    ck.health._write({"t": time.time() - 60, "up": True, "battery": 55, "power": "discharging", "errors": [],
                      "patrol": False, "command": False})
    doc = c.get("/api/health?hours=2").json()
    assert doc["samples"] == 1 and doc["points"][0]["battery"] == 55 and doc["up_share"] == 1
