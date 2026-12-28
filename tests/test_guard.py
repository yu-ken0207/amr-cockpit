"""The guard (guard.py, docs/guard.md): what counts as somebody, its records, and standing guard in the simulated
office, on the dock and at a spot."""
import json
import math
import threading
import time
from datetime import datetime

import numpy as np
import pytest

from amr_cockpit import guard as gd
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.adapters.mock_world import Person as MockPerson
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit


def t(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp()


S = P.GuardSettings()


def leg(x: float, y: float, r: float = 0.18, n: int = 9) -> np.ndarray:
    """The near side of somebody standing at (x, y), as a lidar at the origin sees it."""
    a = math.atan2(y, x)
    return np.array([(x - r * math.cos(a + k), y - r * math.sin(a + k)) for k in np.linspace(-1.2, 1.2, n)])


# ---------- what counts as somebody ----------
def test_a_clump_the_size_of_somebody_counts_once_it_keeps_moving():
    room = gd.Room()
    wall = np.column_stack((np.full(40, 4.0), np.linspace(-2, 2, 40)))
    room.learn(wall)
    room.settle()
    tracks = gd.Tracks()
    counted = None
    for k in range(8):  # walking across in front of the wall, 0.05 m a scan
        scan = np.vstack((wall, leg(2.0, -0.2 + 0.05 * k)))
        got = tracks.update(gd.clumps(room.new(scan)), S, now=100.0 + 0.2 * k)
        counted = counted or got
    assert counted is not None and math.dist(counted.at, (2.0, 0.15)) < 0.3


def test_what_stands_still_or_is_too_big_or_was_there_does_not():
    room = gd.Room()
    wall = np.column_stack((np.full(40, 4.0), np.linspace(-2, 2, 40)))
    room.learn(wall)
    room.settle()
    tracks = gd.Tracks()
    box = np.column_stack((np.full(30, 2.0), np.linspace(-0.8, 0.8, 30)))  # 1.6 m across: a table, not somebody
    for k in range(20):
        scan = np.vstack((wall, leg(2.0, 1.0), box))  # somebody (or a coat stand) standing still, and a table
        assert tracks.update(gd.clumps(room.new(scan)), S, now=100.0 + 0.2 * k) is None
    assert len(room.new(wall)) == 0  # the room itself is never new


def test_records_keep_thirty_days(tmp_path):
    store = gd.GuardStore(tmp_path)
    old = P.GuardSession(id="20261001-220000", started=t("2026-10-01 22:00"), where="dock")
    new = P.GuardSession(id="20261202-220000", started=t("2026-12-02 22:00"), where="spot", spot=(3.0, 2.0, 1.57))
    store.save(old)
    store.save(new)
    store.save_photo(new.id, "g1.jpg", b"jpg")
    assert [s.id for s in store.sessions()] == [new.id, old.id]
    assert store.photo(new.id, "g1.jpg") is not None and store.photo(new.id, "../session.json") is None
    store.prune(t("2026-12-03 06:00"))
    assert [s.id for s in store.sessions()] == [new.id]


def test_the_original_is_kept_beside_the_masked_one_for_admins_only(tmp_path):
    from fastapi.testclient import TestClient

    from amr_cockpit.server import create_app
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    s = P.GuardSession(id=time.strftime("%Y%m%d-%H%M%S"), started=time.time(), where="dock")
    ck.guard.session = s
    ck.guard_store.save(s)
    ck.guard._masked = lambda jpg, settings: b"masked"
    assert ck.guard._keep("g1.jpg", b"people", S) == (b"masked", ["g1.jpg"])
    ck.guard._masked = lambda jpg, settings: jpg  # nobody in it, or masking is off
    assert ck.guard._keep("g2.jpg", b"empty", S) == (b"empty", [])
    kept = tmp_path / "guard" / s.id / "originals" / "g1.jpg"
    assert kept.stat().st_mode & 0o077 == 0 and kept.parent.stat().st_mode & 0o077 == 0 and [f.name for f in kept.parent.iterdir()] == ["g1.jpg"]
    ck.auth.accounts.add("boss", "admin", "a-long-password-1")
    ck.auth.accounts.add("guest", "operator", "a-long-password-2")
    url = f"/api/guard/sessions/{s.id}"
    app = create_app(ck)
    seen = {}
    for name, pw in (("boss", "a-long-password-1"), ("guest", "a-long-password-2")):
        c = TestClient(app, client=("198.51.100.7", 5000))
        assert c.get(f"{url}/originals/g1.jpg").status_code == 401
        assert c.post("/api/login", json={"name": name, "password": pw}).status_code == 200
        assert c.get(f"{url}/photos/g1.jpg").content == b"masked"
        seen[name] = c.get(f"{url}/originals/g1.jpg")
    assert seen["guest"].status_code == 403
    assert seen["boss"].content == b"people" and seen["boss"].headers["cache-control"] == "no-store"
    looked = [(e.who, e.ok) for e in ck.audit.entries(0, time.time() + 1, None, "request") if "originals" in e.what]
    assert sorted(looked) == [("boss", True), ("guest", False)]
    ck.guard_store.prune(time.time() + 31 * 86400)
    assert not kept.exists()
    ck.guard.session = None


# ---------- standing guard in the simulated office ----------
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


QUICK = P.GuardSettings.model_construct(**{**S.model_dump(), "learn_s": 2, "gone_s": 2, "moving_s": 0.5})


def started(tmp_path, settings=QUICK, **mock):
    robot = MockAdapter(back_detection=True, **mock)  # its person detector runs from the start
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), robot)
    told = Told()
    ck.guard.alerts = told
    ck.guard.settings = lambda: (settings, P.SentrySettings())
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    assert ck.teleop.take("me")
    return robot, ck, told


def wait_for(cond, secs=60.0, what=""):
    deadline = time.time() + secs
    while time.time() < deadline:
        if cond():
            return
        time.sleep(0.1)
    raise AssertionError(f"waited {secs} s for {what}")


def phase(ck):
    g = ck.guard.state()
    return g.phase if g else None


def walk(person: MockPerson, to: tuple[float, float], secs: float) -> threading.Thread:
    """Somebody walks to `to` in `secs`, in the background."""
    def go():
        x0, y0, steps = person.x, person.y, max(1, int(secs / 0.1))
        for k in range(1, steps + 1):
            person.x, person.y = x0 + (to[0] - x0) * k / steps, y0 + (to[1] - y0) * k / steps
            time.sleep(0.1)
    th = threading.Thread(target=go, daemon=True)
    th.start()
    return th


def test_on_the_dock_somebody_coming_is_told_then_lit_and_the_light_goes_off_once_they_are_gone(tmp_path):
    robot, ck, told = started(tmp_path)
    try:
        r = ck.handle("me", P.GuardStartMsg(t="guard_start", where="dock"))
        assert r is not None and r.ok
        wait_for(lambda: phase(ck) == "watching", 30, "watching")
        assert not robot.light.get("front")  # nothing lit while it watches
        someone = MockPerson(3.0, 0.7)
        robot.people.append(someone)
        walk(someone, (3.0, 1.6), 3.0)
        wait_for(lambda: "guard_event" in told.kinds(), 30, "told")
        session = ck.guard.session
        g = session.sightings[0]
        assert g.verdict == "person" and g.by == "detector" and g.photo and g.told  # no agent: the robot's detector
        _, (sess, sighting, photo, mention) = next(c for c in told.calls if c[0] == "guard_event")
        assert mention and photo  # somebody seen: with the mention
        wait_for(lambda: "guard_lit" in told.kinds(), 15, "the second picture, lit")
        assert ck.guard.state().lit and robot.light["front"] > 0
        robot.people.remove(someone)
        wait_for(lambda: phase(ck) == "watching" and not ck.guard.state().lit, 15, "the light off once gone")
        assert ck.guard.session.sightings[0].left is not None
        assert ck.handle("you", P.GuardStopMsg(t="guard_stop")) is None  # anyone may stop it
        wait_for(lambda: ck.guard.state() is None, 15, "stopped")
        kept = ck.guard_store.sessions()[0]
        assert kept.outcome == "stopped" and kept.sightings[0].lit_photo and kept.where == "dock"
    finally:
        ck.guard.stop()
        ck.close()


def test_while_it_guards_nobody_else_has_the_robot_and_the_emergency_stop_still_works(tmp_path):
    robot, ck, told = started(tmp_path)
    try:
        assert ck.handle("me", P.GuardStartMsg(t="guard_start", where="dock")).ok
        wait_for(lambda: phase(ck) in ("learning", "watching"), 30, "guarding")
        assert ck.handle("me", P.GuardStartMsg(t="guard_start", where="dock")).error.note.code == "guard_running"
        for msg in (P.DepartMsg(t="depart"), P.GotoMsg(t="goto", id="printer"), P.LightsMsg(t="lights", which="front", intensity=255)):
            r = ck.handle("me", msg)
            assert r is not None and not r.ok and r.error.note.code == "guard_running", msg.t
        ck.handle("me", P.KeysMsg(t="keys", up=True))
        assert ck.teleop.keys["up"] is False  # drive keys go nowhere
        ck.handle("you", P.EStopMsg(t="estop"))
        assert ck.teleop.estop is not None and ck.guard.state() is not None  # it waits out the stop
        ck.handle("you", P.EStopReleaseMsg(t="estop_release"))
        assert ck.busy_with() == "guard_running"  # a scheduled patrol waits and is then skipped for this
    finally:
        ck.guard.stop()
        ck.close()


@pytest.mark.slow
def test_at_a_spot_it_faces_the_way_set_turns_to_somebody_and_goes_to_charge_and_back(tmp_path):
    robot, ck, told = started(tmp_path)
    spot = (3.0, 2.5, math.pi / 2)
    try:
        r = ck.handle("me", P.GuardStartMsg(t="guard_start", where="spot", x=spot[0], y=spot[1], yaw=spot[2]))
        assert r.ok
        wait_for(lambda: phase(ck) == "watching", 60, "at the spot, watching")
        _, pose = robot.get("pose")
        assert math.dist(pose[:2], spot[:2]) < 0.3 and abs(math.remainder(pose[2] - spot[2], math.tau)) < 0.3
        someone = MockPerson(4.5, 2.2)  # to its right, out of the front camera's view
        robot.people.append(someone)
        walk(someone, (4.5, 3.0), 3.0)
        wait_for(lambda: "guard_event" in told.kinds(), 30, "turned to them and told")
        robot.people.remove(someone)
        wait_for(lambda: phase(ck) == "watching" and not ck.guard.state().lit, 20, "gone, the light off")
        wait_for(lambda: abs(math.remainder(robot.get("pose")[1][2] - spot[2], math.tau)) < 0.3, 15, "facing back")
        robot.battery = 25.0  # low: home to charge, watching from the dock meanwhile
        wait_for(lambda: phase(ck) == "charging", 60, "charging on the dock")
        assert ck.guard.session.charges == 1
        robot.battery = 95.0
        wait_for(lambda: phase(ck) == "watching" and math.dist(robot.get("pose")[1][:2], spot[:2]) < 0.3, 90,
                 "back at the spot")
    finally:
        ck.guard.stop()
        wait_for(lambda: ck.guard.state() is None, 60, "home after stop")
        ck.close()


def test_a_spot_it_cannot_reach_is_refused(tmp_path):
    robot, ck, told = started(tmp_path)
    try:
        r = ck.handle("me", P.GuardStartMsg(t="guard_start", where="spot", x=-50.0, y=-50.0, yaw=0.0))
        assert not r.ok and r.error.note.code == "guard_unreachable"
        r = ck.handle("me", P.GuardStartMsg(t="guard_start", where="spot", x=3.0, y=2.5))
        assert not r.ok and r.error.note.code == "guard_bad_spot"
    finally:
        ck.close()


def test_the_settings_are_kept_with_the_patrol_settings(tmp_path):
    robot = MockAdapter()
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), robot)
    u = ck.patrol_settings.get()
    saved = ck.patrol_settings.update(P.PatrolSettingsUpdate(events=u.events, guard=P.GuardSettings(home_at=40, speak=True)))
    assert saved.guard.home_at == 40 and saved.guard.speak
    assert json.loads((tmp_path / "patrol" / "settings.json").read_text())["guard"]["home_at"] == 40
    again = ck.patrol_settings.update(P.PatrolSettingsUpdate(events=u.events))  # a page that sends none keeps them
    assert again.guard.home_at == 40


def test_the_sentry_stands_down_while_it_guards_and_goes_on_after(tmp_path, monkeypatch):
    from amr_cockpit import sentry as sn
    from amr_cockpit import server as srv
    for name, value in (("START_S", 0.5), ("TICK_S", 0.2), ("SETTLE_S", 0.2), ("PATROL_QUIET_S", 1.0)):
        monkeypatch.setattr(sn, name, value)
    monkeypatch.setattr(srv, "QUIET_S", 1.0)
    robot, ck, told = started(tmp_path)
    ck.sentry.alerts = Told()
    ck.sentry.minute_s = 10.0
    try:
        assert ck.sentry.begin().ok
        wait_for(lambda: ck.sentry.state() is not None, 30, "the sentry on")
        assert ck.handle("me", P.GuardStartMsg(t="guard_start", where="dock")).ok
        wait_for(lambda: ck.sentry.state().phase == "paused" and ck.sentry.state().why == "guard", 30, "standing down")
        assert ck.handle("me", P.GuardStopMsg(t="guard_stop")) is None
        wait_for(lambda: ck.guard.state() is None, 30, "the guard over")
        wait_for(lambda: ck.sentry.state() is not None and ck.sentry.state().phase != "paused", 60, "the sentry going on")
    finally:
        ck.sentry.stop()
        ck.guard.stop()
        ck.close()
