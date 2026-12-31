"""Capture runs (capture.py): where it turns, what it comes to, what counts as photographed clearly, turning on
the spot, and a whole run with the simulated robot."""
import math
import time

import numpy as np
import pytest

from amr_cockpit import capture as cap
from amr_cockpit import coverage as cv
from amr_cockpit import protocol as P
from amr_cockpit import teleop
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit


def straight(x, y, start):
    return [start, (x, y)]


def test_turns_are_spaced_along_the_way_and_not_repeated_on_the_way_back():
    taken = []
    out = cap.spin_points([(0, 0), (5, 0)], 1.0, taken)
    assert [round(x, 2) for x, _, _ in out] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert all(abs(yaw) < 1e-6 for *_, yaw in out)  # facing the way on
    assert cap.spin_points([(5, 0), (1, 0)], 1.0, taken) == []  # the same aisle again: turned there already


def test_turns_face_the_way_the_path_goes():
    out = cap.spin_points([(0, 0), (0, 3)], 1.0, [])
    assert len(out) == 3 and all(abs(yaw - math.pi / 2) < 1e-6 for *_, yaw in out)


def stops():
    return [P.PatrolStop(id="a", name="A", x=3.0, y=0.0), P.PatrolStop(id="b", name="B", x=3.0, y=3.0)]


def test_a_run_turns_on_the_way_at_each_stop_and_not_next_to_the_dock():
    s = P.CaptureSettings(route="r", spin_every_m=1.0)
    actions, path_m = cap.layout(s, stops(), (0.0, 0.0), (0.0, 0.0), straight, lambda x, y: True)
    kinds = [a.kind for a in actions]
    assert kinds[-1] == "home" and kinds.count("stop") == 2
    assert all(a.turn for a in actions if a.kind == "stop")
    spins = [a for a in actions if a.kind == "spin"]
    assert path_m == pytest.approx(6 + math.hypot(3, 3))
    assert [(round(a.x, 2), round(a.y, 2)) for a in spins[:4]] == [(1.0, 0.0), (2.0, 0.0), (3.0, 1.0), (3.0, 2.0)]
    assert all(math.hypot(a.x, a.y) > cap.ROOM_M + 0.3 for a in spins)  # never right by the dock
    for i, a in enumerate(spins):  # never within the spacing of another turn
        assert all(math.hypot(a.x - b.x, a.y - b.y) >= 1.0 - 1e-6 for b in spins[i + 1:])
    assert cap.spins_in(actions) == len(spins) + 2


def test_no_turn_where_there_is_no_room():
    s = P.CaptureSettings(route="r", spin_every_m=1.0, spin_at_stops=False)
    actions, _ = cap.layout(s, stops()[:1], (0.0, 0.0), None, straight, lambda x, y: x > 1.5)
    assert [round(a.x, 1) for a in actions if a.kind == "spin"] == [2.0, 3.0]
    assert [a.kind for a in actions][-1] == "stop" and not actions[-1].turn


def test_a_reshoot_never_turns_next_to_the_dock():
    s = P.CaptureSettings(route="r")
    actions, _ = cap.layout(s, [], (0.0, 0.0), (0.0, 0.0), straight, lambda x, y: True, [(0.4, 0.0), (2.0, 0.0)])
    assert [(a.kind, a.x) for a in actions] == [("spin", 2.0), ("home", 0.0)]


def test_a_reshoot_only_turns_at_its_places_then_goes_home():
    s = P.CaptureSettings(route="r")
    actions, path_m = cap.layout(s, [], (0.0, 0.0), (0.0, 0.0), straight, lambda x, y: True, [(2.0, 0.0), (2.0, 2.0)])
    assert [(a.kind, a.x, a.y) for a in actions] == [("spin", 2.0, 0.0), ("spin", 2.0, 2.0), ("home", 0.0, 0.0)]
    assert path_m == pytest.approx(2 + 2 + math.hypot(2, 2))


class TwoCameras:
    cameras = [type("C", (), {"id": "front"})(), type("C", (), {"id": "back"})()]
    nav_speed = 0.2

    def fps(self, cam):
        return 0.0  # not running: the usual camera rate is assumed


def test_the_estimate_counts_driving_and_turning():
    s = P.CaptureSettings(route="r", spin_speed=0.3, frame_hz=9.0)
    actions = [cap.Action("spin"), cap.Action("spin"), cap.Action("stop", turn=True), cap.Action("home")]
    e = cap.estimate(actions, 10.0, s, TwoCameras(), patrol_photos=300, photo_bytes=100_000)
    turn = math.tau / 0.3
    assert e.spins == 3 and e.fps == cap.CAMERA_FPS
    assert e.seconds == round(10 / 0.2 + 2 * cap.LEG_EXTRA_S + 3 * (turn + cap.SPIN_EXTRA_S) + cap.STOP_EXTRA_S)
    assert e.photos == int(2 * cap.CAMERA_FPS * (10 / 0.2 + 3 * turn))
    assert e.bytes == e.photos * 100_000 and e.patrol_photos == 300
    fewer = cap.estimate(actions, 10.0, s.model_copy(update={"frame_hz": 2.0, "cameras": ["front"]}), TwoCameras(),
                         None, 100_000)
    assert fewer.photos == int(2.0 * (10 / 0.2 + 3 * turn)) and fewer.fps == 2.0


# ---------- what is clear ----------
def wall_scans(n_hits=cv.MIN_HITS):
    s = cv.Scans((-20, -20, 60, 60))
    wall = np.array([[x, 1.0] for x in np.arange(0.0, 2.01, 0.05)])
    for _ in range(n_hits):
        s.add(wall)
    return s


def frame(x, y, sharp=100.0):
    return {"x": x, "y": y, "yaw": math.pi / 2, "camera": "front", "sharp": sharp}


FOV = math.radians(100)


def check(frames, settings=None):
    settings = settings or P.CaptureSettings(route="r")
    return cap.quality(frames, {"front": FOV}, wall_scans(), set(), np.array([[0.0, 0.0], [2.0, 0.0]]),
                       [cv.Mount(0.0, 0.0, 0.0, FOV)], settings, lambda x, y: True)


def test_a_wall_seen_from_one_place_only_is_not_clear_and_a_reshoot_is_suggested():
    q, cells = check([frame(1.0, 0.0)] * 5)
    assert q.targets > 30 and q.clear == 0 and len(cells.target) == q.targets
    assert q.respins and q.blind


def test_a_wall_seen_from_three_directions_is_clear():
    q, cells = check([frame(0.0, 0.0), frame(1.0, 0.0), frame(2.0, 0.0)])
    assert q.clear >= 0.7 * q.targets and len(cells.covered) == q.clear
    # only the ends are not: the camera at the other end looks 62 degrees off them, past half its 100
    assert q.blind and all(b.x < 0.4 or b.x > 1.6 for b in q.blind)


def test_blurred_frames_do_not_count():
    frames = [frame(1.0, 0.0)] * 4 + [frame(0.0, 0.0, sharp=10.0), frame(2.0, 0.0, sharp=10.0)]
    assert check(frames)[0].clear == 0
    assert check(frames, P.CaptureSettings(route="r", sharp_min=0.0))[0].clear > 0  # unless asked to take them all


def test_how_far_counts():
    near_only = P.CaptureSettings(route="r", clear_within_m=0.5)  # the wall is 1 m off
    assert check([frame(0.0, 0.0), frame(1.0, 0.0), frame(2.0, 0.0)], near_only)[0].clear == 0


# ---------- turning on the spot ----------
def turn(t, r, ticks=3000):
    """Run teleop's loop with the fake robot turning as told."""
    yaw = 0.0
    for _ in range(ticks):
        t._tick()
        if not t.spin_status()[0]:
            break
        w = r.sent[-1][1] if r.sent else 0.0
        yaw += w * teleop.TICK
        r.data["odom"] = {"pose": (0.0, 0.0, math.remainder(yaw, math.tau)), "v": 0.0, "w": w}


def test_turning_on_the_spot_goes_round_once_and_hands_back(fake):
    r = fake()
    t = teleop.Teleop(r)
    assert t.start_spin(0.5, math.tau)
    turn(t, r)
    active, turned, result = t.spin_status()
    assert not active and result == "spin_done" and turned == pytest.approx(math.tau, abs=0.05)
    assert max(w for _, w in r.sent) <= 0.5 and r.sent[-1] == (0.0, 0.0) and r.released >= 1


def test_a_turn_is_over_only_once_the_robot_is_released(fake):
    # 2026-11-10: a command started the moment a turn looked over was cut off by the release that came after it
    r = fake()
    t = teleop.Teleop(r)
    turning_at_release = []
    release = r.release
    r.release = lambda: (turning_at_release.append(t.spin_status()[0]), release())
    assert t.start_spin(0.5, math.tau)
    turn(t, r)
    assert turning_at_release == [True] and not t.spin_status()[0]


def test_stopping_a_turn_from_elsewhere_leaves_it_to_the_control_loop(fake):
    r = fake()
    t = teleop.Teleop(r)
    t.start()
    assert t.start_spin(0.5)
    time.sleep(0.2)
    t.stop_spin()
    assert t.spin_status()[0::2] == (False, "spin_cancelled") and r.released >= 1


def test_a_turn_waits_for_what_is_in_the_way_then_gives_up(fake, monkeypatch):
    monkeypatch.setattr(teleop, "SPIN_BLOCKED_S", 0.05)
    r = fake(pts=np.array([[0.22, 0.13]]))  # by the front corner, which sweeps past it
    t = teleop.Teleop(r)
    assert t.start_spin(0.5)
    deadline = time.time() + 2
    while t.spin_status()[0] and time.time() < deadline:
        turn(t, r, ticks=1)
        time.sleep(0.01)
    assert t.spin_status()[2] == "spin_blocked" and all(w == 0 for _, w in r.sent)


def test_a_drive_key_or_an_emergency_stop_ends_a_turn(fake):
    r = fake()
    t = teleop.Teleop(r)
    assert t.take("me") and t.start_spin(0.5)
    turn(t, r, ticks=5)
    t.set_keys("me", {"up": True})
    turn(t, r, ticks=1)
    assert t.spin_status()[2] == "spin_cancelled"
    assert t.start_spin(0.5)
    t.emergency_stop("someone")
    assert t.spin_status()[0::2] == (False, "spin_estop")


def test_no_turn_on_the_dock_or_while_the_robot_runs_a_command(fake):
    assert not teleop.Teleop(fake(power="charging")).start_spin(0.5)
    assert not teleop.Teleop(fake(command="move_to_pose_command")).start_spin(0.5)


# ---------- a whole run ----------
def test_the_lights_are_on_for_the_dark_and_off_otherwise():
    both = ("front", "back")
    assert cap.light_levels(P.CaptureSettings(), both, ["front", "back"]) == {"front": 0, "back": 0}
    dark = P.CaptureSettings(lights=True)
    assert cap.light_levels(dark, both, ["front", "back"]) == {"front": 255, "back": 255}
    assert cap.light_levels(dark, both, ["front"]) == {"front": 255, "back": 0}  # nothing to light at the back
    assert cap.light_levels(dark, ("front",), ["front", "back"]) == {"front": 255}  # only the lights it has


@pytest.mark.slow
def test_a_capture_run_with_the_simulated_robot(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    ck.save_patrol_route(P.PatrolRoute(id="r", name="Round", map_id="mock-office", stops=[
        P.PatrolStop(id="a", name="Middle", x=3.0, y=2.5, yaw=0.0, dwell=0.5)]))
    s = P.CaptureSettings(route="r", spin_every_m=10.0, spin_speed=0.8, lights=True, tof=True)
    set_light, lit = ck.capture.set_light, []
    ck.capture.set_light = lambda which, level: lit.append((which, level)) or set_light(which, level)
    est = ck.capture_estimate(s)
    assert isinstance(est, P.CaptureEstimate) and est.spins >= 1 and est.photos > 0 and est.path_m > 1
    assert ck.start_capture(s).ok
    assert ck.capture.live is not None
    assert ck.departure_blocker() == ("capture_running", False)  # no scheduled patrol meanwhile
    assert not ck.start_patrol("r").ok and not ck.start_capture(s).ok
    deadline = time.time() + 150
    while ck.capture.live is not None and time.time() < deadline:
        time.sleep(0.5)
    run = ck.capture_store.runs()[0]
    assert run.outcome == "completed", run
    assert lit == [("front", 255), ("back", 255), ("front", 0), ("back", 0)]  # on for the run, then as they were
    assert run.spins_done == run.spins_planned >= 1 and run.photos > 20 and run.bytes > 0
    folder = tmp_path / "capture" / "runs" / run.id
    assert len(list((folder / "photos").glob("*.jpg"))) == run.photos
    track = ck.capture_store.load_json(run.id, "track.json")
    assert len(track["frames"]) == run.photos and len(track["points"]) > 5
    assert {"front", "back"} <= {f["camera"] for f in track["frames"]}
    assert all(f["bright"] is not None for f in track["frames"])  # how dark each one is, for the summary
    assert run.summary is not None and 0 < run.summary.usable <= run.photos and run.summary.dark == 0.0
    assert track["tof"] and track["tof_camera"]["width"] == 160  # depth frames, with where the robot was
    assert all((folder / "tof" / f["file"]).exists() for f in track["tof"])
    assert (folder / "tof_points.ply").stat().st_size > 1000  # and a point cloud of them on the map
    assert est.tof_frames > 0
    assert run.quality is not None and (folder / "cells.json").exists() and (folder / "scans.npz").exists()
    assert ck.patrol_store.runs() == []  # not a patrol, and not the route's trial
    assert not ck.route_view(ck.patrol_store.route("r")).validated
    again = ck.capture_requality(run.id, run.settings.model_copy(update={"clear_views": 12}))
    assert again.quality.clear <= run.quality.clear and again.settings.clear_views == 12



def test_a_capture_that_cannot_write_its_record_is_over_and_lets_the_robot_go(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    ck.start()
    try:
        deadline = time.time() + 5
        while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
            time.sleep(0.1)
        ck.save_patrol_route(P.PatrolRoute(id="r", name="Round", map_id="mock-office", stops=[
            P.PatrolStop(id="a", name="Middle", x=3.0, y=2.5, yaw=0.0, dwell=0.5)]))
        keep, full = ck.capture_store.save_run, []

        def save(run):
            if full:
                raise OSError(28, "No space left on device")
            keep(run)
        ck.capture_store.save_run = save
        assert ck.start_capture(P.CaptureSettings(route="r", spin_every_m=10.0, spin_speed=0.8, tof=False)).ok
        full.append(1)
        ck.capture.stop("capture_stopped", home=False)
        deadline = time.time() + 30
        while ck.capture.live is not None and time.time() < deadline:
            time.sleep(0.1)
        assert ck.capture.live is None
        deadline = time.time() + 30
        while ck.departure_blocker() is not None and time.time() < deadline:  # a while after it last drove
            time.sleep(0.2)
        with pytest.raises(OSError):
            ck.start_capture(P.CaptureSettings(route="r", spin_every_m=10.0, spin_speed=0.8, tof=False))
        assert ck.capture.live is None
    finally:
        ck.close()


def test_the_frame_ceiling_keeps_every_frame_of_a_camera_that_jitters():
    s = P.CaptureSettings(route="r", frame_hz=9.0, skip_still=False)
    times = np.cumsum([0.0] + [0.1136 + (0.012 if k % 2 else -0.012) for k in range(60)])  # 8.8 a second, jittery
    last, kept = None, 0
    for k, t in enumerate(times):
        v = cv.View(0.01 * k, 0.0, 0.0, 1.0)
        if cap.keep_frame(last, t, v, s):
            last, kept = (t, v.x, v.y, v.yaw), kept + 1
    assert kept == len(times)  # though half of them come 102 ms after the one before


def test_the_frame_ceiling_holds_a_lower_rate():
    s = P.CaptureSettings(route="r", frame_hz=2.0, skip_still=False)
    last, kept = None, 0
    for t in np.arange(0.0, 10.0, 0.1136):
        v = cv.View(t, 0.0, 0.0, 1.0)
        if cap.keep_frame(last, t, v, s):
            last, kept = (t, v.x, v.y, v.yaw), kept + 1
    assert 18 <= kept <= 25  # about 2 a second over 10 s


def test_standing_still_keeps_no_new_frames_but_turning_does():
    s = P.CaptureSettings(route="r")
    last = (0.0, 1.0, 2.0, 0.5)
    assert not cap.keep_frame(last, 1.0, cv.View(1.0, 2.0, 0.5, 1.0), s)
    assert cap.keep_frame(last, 1.0, cv.View(1.0, 2.0, 0.5 + math.radians(3), 1.0), s)
    assert cap.keep_frame(last, 1.0, cv.View(1.05, 2.0, 0.5, 1.0), s)
    assert cap.keep_frame(last, 1.0, cv.View(1.0, 2.0, 0.5, 1.0), s.model_copy(update={"skip_still": False}))


# ---------- driving along a line ----------
def follow(t, r, ticks=6000):
    """Run teleop's loop with the fake robot moving as told (map pose and odometry alike); where it went."""
    x, y, th = r.data["pose"]
    track = [(x, y)]
    for _ in range(ticks):
        t._tick()
        if not t.follow_status()[0]:
            break
        v, w = r.sent[-1] if r.sent else (0.0, 0.0)
        th = math.remainder(th + w * teleop.TICK, math.tau)
        x, y = x + v * math.cos(th) * teleop.TICK, y + v * math.sin(th) * teleop.TICK
        r.data["pose"] = (x, y, th)
        r.data["odom"] = {"pose": (x, y, th), "v": v, "w": w}
        track.append((x, y))
    return track


def off_line(track, line) -> float:
    from amr_cockpit.area import onto
    return max(math.hypot(o.x - x, o.y - y) for x, y in track for o in [onto(line, x, y)])


def test_it_drives_along_a_line_round_its_corners_and_hands_back(fake):
    r = fake(pose=(0.0, 0.0, 0.0))
    t = teleop.Teleop(r)
    line = [(0.0, 0.0), (2.0, 0.0), (2.0, 1.5)]
    assert t.start_follow(line, 0.2)
    track = follow(t, r)
    assert t.follow_status() == (False, "follow_done")
    assert math.dist(track[-1], (2.0, 1.5)) < 0.15 and off_line(track, line) < 0.2
    assert max(v for v, _ in r.sent) <= 0.2 + 1e-9 and r.sent[-1] == (0.0, 0.0) and r.released >= 1


def test_it_turns_on_the_spot_where_the_line_turns_back(fake):
    r = fake(pose=(0.0, 0.0, 0.0))
    t = teleop.Teleop(r)
    line = [(0.0, 0.0), (2.0, 0.0), (2.0, 0.5), (0.0, 0.5)]  # out along one lane, back along the other
    assert t.start_follow(line, 0.2)
    track = follow(t, r)
    assert t.follow_status()[1] == "follow_done" and math.dist(track[-1], (0.0, 0.5)) < 0.15
    assert off_line(track, line) < 0.25
    r = fake(pose=(0.0, 0.0, 0.0))
    t = teleop.Teleop(r)
    hairpin = [(0.0, 0.0), (2.0, 0.0), (2.0, 0.3), (0.0, 0.3)]
    assert t.start_follow(hairpin, 0.2)
    track = follow(t, r)
    assert t.follow_status()[1] == "follow_done" and off_line(track, hairpin) < 0.25
    assert any(v == 0 and w != 0 for v, w in r.sent)  # too tight to swing round: it stopped and turned


def test_where_the_line_crosses_itself_it_keeps_its_place(fake):
    r = fake(pose=(0.0, 0.0, math.pi / 4))
    t = teleop.Teleop(r)
    line = [(0.0, 0.0), (2.0, 2.0), (2.0, 0.0), (0.0, 2.0)]  # an X: the last stretch crosses the first
    assert t.start_follow(line, 0.2)
    track = follow(t, r)
    assert t.follow_status()[1] == "follow_done" and math.dist(track[-1], (0.0, 2.0)) < 0.15
    assert sum(math.dist(a, b) for a, b in zip(track, track[1:])) > 0.8 * (2 * math.hypot(2, 2) + 2)


def test_it_gives_up_off_the_line_or_held_up_and_never_on_the_dock(fake, monkeypatch):
    r = fake(pose=(0.0, 1.0, 0.0))  # a metre off the line
    t = teleop.Teleop(r)
    assert t.start_follow([(0.0, 0.0), (3.0, 0.0)], 0.2)
    follow(t, r, ticks=5)
    assert t.follow_status() == (False, "follow_off")
    monkeypatch.setattr(teleop, "FOLLOW_BLOCKED_S", 0.05)
    r = fake(pose=(0.0, 0.0, 0.0), pts=np.array([[0.30, 0.0]]))  # right in front
    t = teleop.Teleop(r)
    assert t.start_follow([(0.0, 0.0), (3.0, 0.0)], 0.2)
    deadline = time.time() + 2
    while t.follow_status()[0] and time.time() < deadline:
        follow(t, r, ticks=1)
        time.sleep(0.01)
    assert t.follow_status()[1] == "follow_blocked" and max(v for v, _ in r.sent) < 0.05  # crept, then stopped
    assert not teleop.Teleop(fake(power="charging", pose=(0.0, 0.0, 0.0))).start_follow([(0, 0), (1, 0)], 0.2)
    r = fake(pose=(0.0, 0.0, 0.0))
    t = teleop.Teleop(r)
    assert t.take("me") and t.start_follow([(0, 0), (3, 0)], 0.2)
    assert not t.start_spin(0.5)  # one thing at a time
    follow(t, r, ticks=5)
    t.set_keys("me", {"up": True})
    follow(t, r, ticks=1)
    assert t.follow_status()[1] == "follow_cancelled"
