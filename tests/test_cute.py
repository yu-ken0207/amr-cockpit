"""Cute mode (cute.py): seeing someone crouch and clap toward the robot, and the greeting it answers with, with
the simulated robot and someone calling it in the simulated office."""
import math
import time

import numpy as np

from amr_cockpit import cute
from amr_cockpit import protocol as P
from amr_cockpit.adapters.base import Camera, Intrinsics
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit

INTR = Intrinsics(width=480, height=270, K=[201.4, 0, 240, 0, 201.4, 135, 0, 0, 1], D=[0] * 5)
CAM = Camera("front", "front", x=0.2, z=0.09)


def test_how_high_their_head_is():
    f = INTR.K[0]
    top = 135 - f * (1.0 - 0.09) / 2.0  # a head 1 m up, 2 m away
    assert abs(cute.head_height((200, top, 60, 200), INTR, CAM, 2.0) - 1.0) < 0.01
    assert cute.head_height((200, 0, 60, 270), INTR, CAM, 1.0) is None  # cut off at the top: cannot say


def frames(changes):
    """Crops whose thirds (top, middle, bottom) change as `changes` says, frame by frame."""
    rng = np.random.default_rng(1)
    base = rng.integers(0, 255, (3 * cute.CROP, cute.CROP)).astype(np.uint8)
    out, cur = [], base.copy()
    for parts in changes:
        cur = cur.copy()
        for k in parts:
            cur[k * cute.CROP:(k + 1) * cute.CROP] = 255 - cur[k * cute.CROP:(k + 1) * cute.CROP]
        out.append(cur)
    return out


def meter_for(changes, dt=0.125):
    m = cute.ClapMeter()
    t0 = 100.0
    for i, c in enumerate(frames(changes)):
        m.add(t0 + i * dt, c)
    return m, t0 + len(changes) * dt


def test_clapping_is_beats_in_the_middle_while_the_rest_keeps_still():
    m, now = meter_for([[], [1], [], [1], [], [1], [], [1], [], [1], []])  # hands together and apart, 4 a second
    assert m.beats(now, 3.0) >= 4
    m, now = meter_for([[], [1], [], [], [], [], [], [], [], [], []])  # one movement
    assert m.beats(now, 3.0) <= 1
    m, now = meter_for([[], [0, 1, 2], [], [0, 1, 2], [], [0, 1, 2], [], [0, 1, 2], []])  # all of them moving
    assert m.beats(now, 3.0) == 0


def test_a_turn_eases_in_and_out_and_comes_to_its_angle():
    T, a = 0.7, math.radians(12)
    ts = np.linspace(0, T, 701)
    w = [cute.swing(a, T, t) for t in ts]
    assert abs(np.trapezoid(w, ts) - a) < 1e-3 and w[0] == 0.0 and abs(w[-1]) < 1e-9


def started(tmp_path, caller, **settings):
    robot = MockAdapter(caller=caller)
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), robot)
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    assert ck.teleop.take("me")
    ck.handle("me", P.DepartMsg(t="depart"))
    # The map can be there before the first status (seen on a slow runner): wait for both.
    assert wait(lambda: (s := robot.get("status")[1]) is not None and s["power"] == "discharging"
                and not s["command"], 10)
    ck.teleop.drop("me")
    s = P.CuteSettings(enabled=True, speak=False, hold_s=0.5, cooldown_s=60, linger_s=0.5, **settings)
    ck.cute_store.put(s)
    ck.cute.settings_changed(s)
    return robot, ck


def wait(cond, secs):
    deadline = time.time() + secs
    while not cond() and time.time() < deadline:
        time.sleep(0.05)
    return cond()


def test_called_it_comes_over_and_plays_then_puts_its_lights_back(tmp_path):
    robot, ck = started(tmp_path, (3.4, 1.4))
    assert "cute" in ck.robot_info().capabilities.features
    steps = set()
    assert wait(lambda: ck.cute.playing, 15), ck.cute.state()
    assert ck.departure_blocker() == ("someone_driving", False)
    while ck.cute.playing:
        live = ck.cute.state()
        if live and live.step:
            steps.add(live.step)
        time.sleep(0.05)
    assert {"notice", "turn", "tilt", "come", "bow", "wag", "paw", "linger"} <= steps
    x, y, yaw = robot.pose
    caller = robot.people[0]
    assert abs(math.hypot(caller.x - x, caller.y - y) - 0.7 - 0.18) < 0.3  # came over, to its distance from them
    assert abs(math.atan2(caller.y - y, caller.x - x) - yaw) < math.radians(12)  # facing them
    assert ck.lights.front == 0 and ck.lights.back == 0  # as they were
    assert ck.cute.state().last is not None
    time.sleep(3)
    assert not ck.cute.playing  # not again within the cool-down


def test_someone_standing_and_clapping_is_not_calling(tmp_path):
    robot, ck = started(tmp_path, (3.4, 1.4))
    robot.people[0].height = 1.7
    assert not wait(lambda: ck.cute.playing, 6)
    live = ck.cute.state()
    assert live is not None and live.person is not None and not live.person.crouched


def test_anyone_may_stop_a_greeting_and_driving_ends_it(tmp_path):
    robot, ck = started(tmp_path, (3.4, 1.4), approach=False, wags=6)
    assert wait(lambda: ck.cute.playing, 15)
    ck.handle("someone else", P.CuteStopMsg(t="cute_stop"))
    assert wait(lambda: not ck.cute.playing, 3) and robot.cmd[:2] == (0.0, 0.0)
    assert ck.cute.try_now() and wait(lambda: ck.cute.playing, 2)
    assert ck.teleop.take("me")
    ck.handle("me", P.KeysMsg(t="keys", up=False, down=False, left=True, right=False))
    assert wait(lambda: not ck.cute.playing, 3)


def test_a_stop_at_the_very_start_of_a_greeting_counts(tmp_path, monkeypatch):
    robot, ck = started(tmp_path, (3.4, 1.4), approach=False, wags=6)
    play = ck.cute._play
    monkeypatch.setattr(ck.cute, "_play", lambda seen: (time.sleep(0.3), play(seen)))  # a busy machine: its thread runs late
    assert wait(lambda: ck.cute.playing, 15)
    ck.handle("someone else", P.CuteStopMsg(t="cute_stop"))
    assert wait(lambda: not ck.cute.playing, 3) and robot.cmd[:2] == (0.0, 0.0)
