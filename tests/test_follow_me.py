"""Following a person (follow_me.py): what the sensors make of them, how it drives, and the whole thing with
the simulated robot and someone walking round the simulated office."""
import math
import time

import numpy as np

from amr_cockpit import follow_me as fm
from amr_cockpit import protocol as P
from amr_cockpit import teleop
from amr_cockpit.adapters.base import Camera, Intrinsics
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.adapters.mock_world import Person
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit


def ring(cx, cy, r=0.06, n=8):
    a = np.linspace(-math.pi / 2, math.pi / 2, n) + math.atan2(-cy, -cx)  # the side facing the robot
    return np.column_stack([cx + r * np.cos(a), cy + r * np.sin(a)])


def test_two_legs_are_one_person_and_a_wall_is_nobody():
    legs = np.vstack([ring(1.5, 0.1), ring(1.5, -0.1)])
    wall = np.column_stack([np.full(60, 2.5), np.linspace(-1.5, 1.5, 60)])
    a, la = np.arctan2(wall[:, 1], wall[:, 0]), np.arctan2(legs[:, 1], legs[:, 0])
    wall = wall[(a < la.min() - 0.01) | (a > la.max() + 0.01)]  # one return a ray: the legs hide the wall behind
    found = fm.lidar_people(np.vstack([legs, wall]), np.empty((0, 2)))
    assert len(found) == 1 and np.hypot(*(found[0] - (1.44, 0.0))) < 0.08
    pillar = ring(1.0, -0.8, r=0.15)  # person-sized, but on the map
    assert len(fm.lidar_people(pillar, np.array([[1.0, -0.8]]))) == 0
    assert len(fm.lidar_people(pillar, np.empty((0, 2)))) == 1


def test_a_box_says_which_way_they_are_and_roughly_how_far():
    intr = Intrinsics(width=480, height=270, K=[201.4, 0, 240, 0, 201.4, 135, 0, 0, 1], D=[0] * 5)
    cam = Camera("front", "front", x=0.2, z=0.09)
    f = intr.K[0]
    feet = 135 + f * 0.09 / 2.0  # someone 2 m ahead, a little to the left
    bearing, dist = fm.box_ray((240 - 0.3 * f - 15, 20, 30, feet - 20), intr, cam)
    assert abs(bearing - math.atan(0.3)) < 0.01 and abs(dist - 2.0 * math.hypot(1, 0.3)) < 0.05
    _, cut = fm.box_ray((200, 0, 40, 270), intr, cam)  # feet out of the picture
    assert cut is None


def test_it_keeps_its_distance_turns_first_and_never_backs_away():
    s = P.FollowSettings(distance_m=1.0, max_speed=0.3, max_turn=0.8)
    v, w, close = fm.drive((3.0, 0.0), 3.0, 3.0, 0.0, s, 0.3, 1.2)
    assert v == 0.3 and w == 0.0 and not close
    v, w, close = fm.drive((0.8, 0.0), 0.8, 0.8, 0.0, s, 0.3, 1.2)
    assert v == 0.0 and close  # closer than the distance: it stands
    v, w, close = fm.drive((1.0, 1.0), 3.0, 0.9, 0.0, s, 0.3, 1.2)
    assert v == 0.0 and close  # round a corner they are 3 m on, but 0.9 m away through the wall: it stands
    v, w, _ = fm.drive((0.0, 2.0), 2.0, 2.0, 0.0, s, 0.3, 1.2)
    assert v == 0.0 and w == 0.8  # to the left: turn to them first
    v, _, _ = fm.drive((1.3, 0.0), 1.3, 1.3, 0.5, s, 0.3, 1.2)
    assert v > fm.drive((1.3, 0.0), 1.3, 1.3, 0.0, s, 0.3, 1.2)[0]  # walking away: it keeps up


def test_round_a_corner_it_goes_the_way_they_went():
    wall = np.column_stack([np.full(40, 2.0), np.linspace(-2.0, 0.0, 40)])  # a wall end at (2, 0)
    trail = [(1.0, 0.0), (1.8, 0.4), (2.4, 0.4), (2.6, -0.4), (2.6, -1.2)]  # round the end of it, and down
    aim, way, ahead = fm.plan_way((0.0, -0.5), (2.6, -1.6), trail, wall)
    assert aim in [(1.8, 0.4), (2.4, 0.4)] and way > math.dist((0.0, -0.5), (2.6, -1.6)) + 0.5
    assert ahead == trail  # nothing passed yet
    aim, _, ahead = fm.plan_way((2.5, 0.4), (2.6, -1.6), trail, wall)
    assert aim == (2.6, -1.6) and ahead == [(2.6, -0.4), (2.6, -1.2)]  # past the corner: straight to them


def test_with_someone_else_close_it_goes_by_their_colours():
    red, green = np.zeros((4, 4)), np.zeros((4, 4))
    red[0, 3], green[2, 3] = 1.0, 1.0
    track = fm.Track(x=2.0, y=0.0, t=time.time(), look=red)
    s = P.FollowSettings()
    them = fm.Sighting(bearing=0.0, xy=(2.3, 0.1), camera="camera", look=red)
    other = fm.Sighting(bearing=0.1, xy=(2.0, 0.2), camera="camera", look=green)
    z, sources, cam = fm.associate(track, time.time(), (0.0, 0.0, 0.0), [other, them], np.empty((0, 2)),
                                   np.empty((0, 2)), s)
    assert cam is them and z == (2.3, 0.1) and sources == ["camera"]
    alone = fm.associate(track, time.time(), (0.0, 0.0, 0.0), [other], np.empty((0, 2)), np.empty((0, 2)), s)
    assert alone[2] is other  # alone near where they were: still them (a low camera sees only their legs)


def test_the_lidar_says_where_they_really_are():
    track = fm.Track(x=2.0, y=0.0, t=time.time())
    seen = fm.Sighting(bearing=0.0, xy=(2.4, 0.0), camera="camera")  # the camera's distance is rough
    z, sources, _ = fm.associate(track, time.time(), (0.0, 0.0, 0.0), [seen], np.array([[2.05, 0.02]]),
                                 np.empty((0, 2)), P.FollowSettings())
    assert z == (2.05, 0.02) and sources == ["camera", "lidar"]


def test_steering_is_checked_like_driving_and_a_drive_key_takes_over(fake):
    r = fake()
    t = teleop.Teleop(r)
    assert t.start_steer(lambda now, odom: (0.3, 0.0))
    for _ in range(10):
        t._tick()
    assert r.sent and 0 < r.sent[-1][0] <= 0.3
    r.data["scan"] = np.array([[0.30, 0.0]])  # something right in front
    t._tick()
    assert r.sent[-1] == (0.0, 0.0) and t.note.code == "obstacle_stop" and t.steer_status()[0]  # it waits
    assert t.take("me")
    t.set_keys("me", {"left": True})
    t._tick()
    assert t.steer_status() == (False, "steer_taken_over") and r.released == 1


def test_just_off_the_dock_it_goes_on_until_it_can_turn(fake):
    from amr_cockpit import safety
    from amr_cockpit.geometry import to_world
    r = fake()
    sent = r.set_velocity

    def drive_on(v, w):  # the fake robot moves as told
        sent(v, w)
        x, y, th = r.data["odom"]["pose"]
        r.data["odom"]["pose"] = (x + v * teleop.TICK, y, th)
    r.set_velocity = drive_on
    t = teleop.Teleop(r)
    t.dock_odom = to_world(safety.dock_outline(r.body, r.dock), -0.05, 0.0, 0.0)  # just driven off it
    t._tick()
    assert len(t.dock_pts) and safety.limit(0.0, 0.5, t.dock_pts, r.body, None)[2] == 0  # a turn would hit it
    t.start()
    fm.clear_of_dock(r, t)
    assert any(v > 0 and w == 0 for v, w in r.sent) and not t.steer_status()[0]
    assert safety.limit(0.0, 0.5, t.dock_pts, r.body, None)[2] > 0 and r.data["odom"]["pose"][0] < 0.5


def test_no_steering_on_the_dock(fake):
    assert not teleop.Teleop(fake(power="charging")).start_steer(lambda now, odom: (0.1, 0.0))


def started(tmp_path, walk):
    robot = MockAdapter(walker=walk)
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), robot)
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    ck.follow_store.put(P.FollowSettings(speak=False, lost_after_s=1.0))
    assert ck.teleop.take("me")
    return robot, ck


def wait(cond, secs):
    deadline = time.time() + secs
    while not cond() and time.time() < deadline:
        time.sleep(0.1)
    return cond()


def test_it_leaves_the_dock_follows_someone_and_gives_up_when_they_are_gone(tmp_path):
    robot, ck = started(tmp_path, [(2.4, 1.2, 1.0), (4.6, 1.2, 600.0)])  # out from the dock, along, and stop
    assert "follow" in ck.robot_info().capabilities.features
    assert ck.handle("me", P.FollowStartMsg(t="follow_start", lang="en")) is not None  # a result
    assert ck.follow.live is not None
    assert wait(lambda: ck.follow.live and ck.follow.live.phase in ("following", "waiting"), 15), ck.follow.state()
    person = robot.people[0]
    assert wait(lambda: math.hypot(person.x - 4.6, person.y - 1.2) < 0.01, 25)
    assert wait(lambda: ck.follow.live and ck.follow.live.phase == "waiting", 20), ck.follow.state()
    x, y, _ = robot.pose
    gap = math.hypot(person.x - x, person.y - y)
    assert 0.8 < gap < 1.35, gap  # behind them, at its distance
    live, _ = ck.follow.state()
    assert live.target is not None and "lidar" in live.target.seen_by and abs(live.target.x - person.x) < 0.3
    assert not ck.start_patrol("r").ok and ck.departure_blocker() == ("follow_me_running", False)
    assert ck.handle("me", P.CaptureStartMsg(t="capture_start", plan="p")).error.note.code == "follow_me_running"
    robot.people.clear()  # they walk off where it cannot see
    assert wait(lambda: ck.follow.live and ck.follow.live.phase == "searching", 6), ck.follow.state()
    assert wait(lambda: ck.follow.live is None, 25)
    assert ck.follow.state()[1].reason == "lost"


def test_anyone_may_stop_it(tmp_path):
    robot, ck = started(tmp_path, [(2.4, 1.2, 600.0)])
    ck.handle("me", P.FollowStartMsg(t="follow_start", lang="zh-TW"))
    assert wait(lambda: ck.follow.live and ck.follow.live.phase in ("following", "waiting"), 15), ck.follow.state()
    ck.handle("someone else", P.FollowStopMsg(t="follow_stop"))
    assert wait(lambda: ck.follow.live is None, 3)
    assert ck.follow.state()[1].reason == "stopped" and robot.cmd[:2] == (0.0, 0.0)


def test_nobody_in_front_ends_it(tmp_path, monkeypatch):
    monkeypatch.setattr(fm, "ACQUIRE_S", 2.0)
    robot, ck = started(tmp_path, [(9.0, 9.0, 600.0)])  # far away in the meeting room
    ck.handle("me", P.FollowStartMsg(t="follow_start", lang="en"))
    assert wait(lambda: ck.follow.live is None, 15)
    assert ck.follow.state()[1].reason == "nobody"


def test_the_simulated_person_is_seen_by_lidar_and_camera():
    robot = MockAdapter(walker=[(2.0, 1.2, 600.0)])
    robot.start()
    assert wait(lambda: robot.get("detection")[1], 3)
    d = robot.get("detection")[1][0]
    assert d["label"] == "person" and abs(d["dist"] - (2.0 - 1.2 - 0.18)) < 0.1
    pts = robot.get("scan")[1]
    assert np.min(np.hypot(pts[:, 0] - 0.8, pts[:, 1])) < 0.2
    robot.people.append(Person(2.0, 3.0))  # off to the side, outside the camera's view: not detected
    time.sleep(0.4)
    assert len(robot.get("detection")[1]) == 1
