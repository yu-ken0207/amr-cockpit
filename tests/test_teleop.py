"""Manual driving rules, with a fake robot."""
import math
import threading
import time

import numpy as np

from amr_cockpit import retrace, safety, teleop
from amr_cockpit.adapters.kachaka import KachakaAdapter
from amr_cockpit.protocol import Zone

KACHAKA_REAR = KachakaAdapter.body.x0


def drive(robot, keys, ticks=10, zones=()):
    t = teleop.Teleop(robot, zones=lambda: list(zones))
    assert t.take("me")
    for _ in range(ticks):
        t.set_keys("me", keys)
        t._tick()
    return t


def test_only_one_controller(fake):
    t = teleop.Teleop(fake())
    assert t.take("a") and not t.take("b")
    t.drop("a")
    assert t.take("b")


def test_forward_ramps_up_and_moves(fake):
    r = fake()
    t = drive(r, {"up": True})
    assert r.sent and 0 < r.sent[-1][0] <= t.max_v


def test_turning_ramps_up_gently(fake):
    r = fake()
    t = drive(r, {"left": True}, ticks=2)
    assert 0 < r.sent[-1][1] < t.max_w  # not full turn rate right away
    assert math.isclose(r.sent[0][1], teleop.ACCEL_W * teleop.TICK)


def test_turn_rate_is_adjustable(fake):
    r = fake()
    t = teleop.Teleop(r)
    t.take("me")
    t.set_speed("me", 0.2, 0.25)
    for _ in range(20):
        t.set_keys("me", {"left": True})
        t._tick()
    assert math.isclose(r.sent[-1][1], 0.25)


def test_a_touch_stick_pushed_halfway_drives_at_half_speed(fake):
    r = fake()
    t = teleop.Teleop(r)
    t.take("me")
    t.set_speed("me", 0.2, 0.8)
    for _ in range(40):
        t.set_keys("me", {"up": True, "left": True, "v": 0.5, "w": 0.25})
        t._tick()
    v, w = r.sent[-1]
    assert math.isclose(v, 0.1, rel_tol=1e-6) and math.isclose(w, 0.2, rel_tol=1e-6)
    t.set_keys("me", {"up": True, "v": 7})  # never past full
    t._tick()
    assert r.sent[-1][0] <= 0.2


def test_no_driving_on_charger(fake):
    r = fake(power="charging")
    t = drive(r, {"up": True})
    assert not r.sent and t.note.code == "on_dock"


def test_robot_error_blocks_and_explains(fake):
    r = fake()
    r.data["status"]["errors"] = [{"code": 21004, "texts": {}}]
    t = drive(r, {"up": True})
    assert not r.sent and t.note.code == "robot_error" and t.note.params["codes"] == "21004"


def test_no_manual_while_command_runs(fake):
    r = fake(command="return_home_command")
    t = drive(r, {"left": True})
    assert not r.sent and t.note.code == "command_running"


def test_no_manual_while_carrying_a_shelf(fake):
    r = fake()
    r.data["status"]["shelf"] = "S01"
    t = drive(r, {"up": True})
    assert not r.sent and t.note.code == "carrying_shelf"


def test_stale_scan_blocks(fake):
    r = fake(scan_age=1.0)
    t = drive(r, {"up": True})
    assert all(v == 0 and w == 0 for v, w in r.sent) and t.note.code == "scan_stale"


def wall_at(x):
    return np.array([[x, y] for y in np.linspace(-0.3, 0.3, 13)])


def test_wall_inside_margin_stops(fake):
    r = fake(pts=wall_at(0.28))  # nose 0.237 + margin 0.05 = 0.287
    t = drive(r, {"up": True})
    assert all(v == 0 for v, _ in r.sent) and t.scale == 0.0 and t.note.code == "obstacle_stop"


def test_wall_ahead_slows_down(fake):
    r = fake(pts=wall_at(0.45))
    t = drive(r, {"up": True}, ticks=30)
    assert 0 < r.sent[-1][0] < t.max_v and t.scale < 1.0


def test_key_timeout_stops(fake):
    r = fake()
    t = drive(r, {"up": True})
    t.keys_at -= 1.0
    t._tick()
    assert r.sent[-1] == (0.0, 0.0)


def test_reverses_anywhere_but_slowly_when_the_rear_is_blind(fake):
    # 2026-11-08: reversing used to be allowed only back along the straight way just driven, at most 30 cm
    r = fake()
    t = drive(r, {"down": True}, ticks=20)
    assert math.isclose(r.sent[-1][0], -min(t.max_v / 2, teleop.BLIND_REVERSE_MAX))


def test_reversing_steers_like_a_car(fake):
    # left while reversing swings the rear to the left, as with a steering wheel; it felt mirrored before
    r = fake()
    drive(r, {"down": True, "left": True}, ticks=20)
    v, w = r.sent[-1]
    assert v < 0 and w < 0


def _with_walls(fake, wall):
    r = fake(pose=(0.0, 0.0, 0.0))
    t = teleop.Teleop(r, walls=lambda: wall)
    assert t.take("me")
    return r, t


def test_reversing_avoids_walls_on_the_map(fake):
    wall = np.array([[KACHAKA_REAR - 0.10, y] for y in np.linspace(-0.3, 0.3, 13)])  # 10 cm behind the robot
    r, t = _with_walls(fake, wall)
    for _ in range(20):
        t.set_keys("me", {"down": True})
        t._tick()
    full = -min(t.max_v / 2, teleop.BLIND_REVERSE_MAX)
    assert full < r.sent[-1][0] <= 0 and t.note.code in ("obstacle_slow", "obstacle_stop")  # slower than in the open


def test_walls_behind_count_in_the_reported_blind_spot(fake):
    # the distance shown on the page left out the cabinet the robot was backing toward
    wall = np.array([[KACHAKA_REAR - 0.10, y] for y in np.linspace(-0.3, 0.3, 13)])
    _, t = _with_walls(fake, wall)
    assert len(t.blind_points()) == len(wall)


def test_map_walls_only_fill_in_where_the_lidar_cannot_see(fake):
    wall = np.array([[0.35, y] for y in np.linspace(-0.3, 0.3, 13)])  # ahead: the lidar is trusted there
    r, t = _with_walls(fake, wall)
    for _ in range(20):
        t.set_keys("me", {"up": True})
        t._tick()
    assert math.isclose(r.sent[-1][0], t.max_v)


def departed(fake, forward):
    r = fake(power="charging")
    t = teleop.Teleop(r)
    t.take("me")
    assert t.depart("me").ok
    r.data["status"]["power"] = "discharging"
    r.data["odom"]["pose"] = (forward, 0.0, 0.0)
    return r, t


def test_dock_blocks_turning_just_after_leaving(fake):
    r, t = departed(fake, 0.05)
    for _ in range(5):
        t.set_keys("me", {"left": True})
        t._tick()
    assert t.scale < 1.0 and len(t.state().dock) > 0


def test_dock_allows_turning_once_far_enough(fake):
    r, t = departed(fake, 0.5)
    for _ in range(5):
        t.set_keys("me", {"left": True})
        t._tick()
    assert t.scale == 1.0


def test_depart_records_dock_even_if_call_times_out(fake):
    r = fake(power="charging")

    def slow_depart():
        raise TimeoutError("Deadline Exceeded")

    r.depart_dock = slow_depart
    t = teleop.Teleop(r)
    t.take("me")
    try:
        t.depart("me")
    except TimeoutError:
        pass
    t._tick()
    assert t.dock_odom is not None and len(t.state().dock) > 0


def test_depart_off_dock_records_nothing(fake):
    t = teleop.Teleop(fake())
    t.take("me")
    assert t.depart("me").ok
    t._tick()
    assert t.dock_odom is None and t.state().dock == []


def test_dock_kept_when_charging_status_blips(fake):
    r, t = departed(fake, 0.15)
    t._tick()
    r.data["status"]["power"] = "charging"
    t._tick()
    r.data["status"]["power"] = "discharging"
    t._tick()
    assert t.dock_odom is not None and len(t.state().dock) > 0


def test_dock_forgotten_after_redocking(fake, monkeypatch):
    monkeypatch.setattr(teleop, "REDOCK_SEC", 0.0)
    r, t = departed(fake, 0.5)
    t._tick()
    r.data["status"]["power"] = "charging"
    t._tick()
    assert t.dock_odom is None and t.state().dock == []


def test_retrace_ready_only_when_straight_out(fake):
    r, t = departed(fake, 0.10)
    t._tick()
    assert t.state().retrace.ready
    r.data["odom"]["pose"] = (0.10, 0.0, math.radians(10))
    ok, reason = t.start_retrace("me")
    assert not ok and reason.code == "retrace_turned"


def test_retrace_drives_back_and_hands_over_when_charging(fake):
    r, t = departed(fake, 0.10)
    assert t.start_retrace("me")[0]
    t._tick()
    assert r.sent[-1][0] < 0
    r.data["odom"]["pose"] = (-0.001, 0.0, 0.0)
    t._tick()
    assert r.sent[-1] == (0.0, 0.0) and t.state().retrace.active
    r.data["status"]["power"] = "charging"
    t._tick()
    assert not t.state().retrace.active and r.released == 1 and t.note.code == "retrace_done"


def test_retrace_gives_up_if_no_charging_after_arriving(fake, monkeypatch):
    monkeypatch.setattr(retrace, "WAIT_CHARGE_SEC", 0.0)
    r, t = departed(fake, 0.10)
    t.start_retrace("me")
    r.data["odom"]["pose"] = (-0.001, 0.0, 0.0)
    t._tick()
    t._tick()
    assert not t.state().retrace.active and t.note.code == "retrace_no_charge"


def test_retrace_cancelled_by_drive_key(fake):
    r, t = departed(fake, 0.10)
    t.start_retrace("me")
    t.set_keys("me", {"up": True})
    t._tick()
    assert not t.state().retrace.active and t.note.code == "retrace_cancelled"


def test_retrace_stops_for_obstacle_behind(fake):
    r, t = departed(fake, 0.10)
    r.data["scan"] = np.array([[-0.20, 0.15]])
    t.start_retrace("me")
    t._tick()
    assert not t.state().retrace.active and t.note.code == "retrace_obstacle"
    assert all(v >= 0 for v, _ in r.sent)


def test_drop_releases_robot(fake):
    r = fake()
    t = drive(r, {"up": True})
    t.drop("me")
    assert r.released == 1 and t.owner is None


# ---------- keep-out zones ----------

ZONE = Zone(id="z1", x1=0.40, y1=-1.0, x2=1.0, y2=1.0)  # starts 40 cm ahead of the robot center


def test_zone_ahead_stops_manual_driving(fake):
    r = fake(pose=(0.0, 0.0, 0.0))
    t = drive(r, {"up": True}, ticks=10, zones=[ZONE])
    assert t.scale < 1.0 and t.note.code in ("zone_slow", "zone_stop")
    r.data["pose"] = (0.10, 0.0, 0.0)  # nose at 0.337, margin reaches 0.387
    t.set_keys("me", {"up": True})
    t._tick()
    assert r.sent[-1][0] == 0.0 and t.note.code == "zone_stop"


def test_can_drive_out_of_a_zone_it_is_inside(fake):
    r = fake(pose=(0.7, 0.0, 0.0))
    t = drive(r, {"up": True}, zones=[ZONE])
    assert r.sent[-1][0] > 0 and t.note.code == "zone_inside"


def test_navigation_cancelled_when_touching_a_zone(fake):
    r = fake(command="move_to_pose_command", pose=(0.0, 0.0, 0.0))
    t = teleop.Teleop(r, zones=lambda: [ZONE])
    t._tick()
    assert r.cancelled == 0
    r.data["pose"] = (0.2, 0.0, 0.0)  # nose at 0.437, inside the zone
    t._tick()
    assert r.cancelled == 1 and t.state().zone_alert.code == "nav_zone_stop"
    t._tick()
    assert r.cancelled == 1  # only once


def test_navigation_cancelled_before_the_body_reaches_a_zone(fake):
    # 2026-11-08: cancelled on contact at 0.40 m/s, a Kachaka going home stopped 38 cm inside the zone.
    r = fake(command="return_home_command", pose=(-0.2, 0.0, 0.0))  # nose 36 cm from the zone
    r.data["odom"]["v"] = 0.1
    t = teleop.Teleop(r, zones=lambda: [ZONE])
    t._tick()
    assert r.cancelled == 0  # slow: a second of driving does not reach it
    r.data["odom"]["v"] = 0.4
    t._tick()
    assert r.cancelled == 1 and t.state().zone_alert.code == "nav_zone_stop"


def test_with_a_shelf_on_board_the_wider_load_counts(fake):
    # Driving along x past a zone 15 cm to the left: the robot (12 cm half width) clears it, a 37 cm shelf does not.
    beside = Zone(id="side", x1=0.5, y1=0.15, x2=1.0, y2=1.0)
    for shelf, cancelled in ((None, 0), ("s1", 1)):
        r = fake(command="move_to_pose_command", pose=(0.0, 0.0, 0.0))
        r.data["odom"]["v"] = 0.3
        r.data["status"]["shelf"] = shelf
        t = teleop.Teleop(r, zones=lambda: [beside],
                          shelf_body=lambda sid: safety.carrying(r.body, 0.37, 0.32) if sid == "s1" else None)
        t._tick()
        assert r.cancelled == cancelled


def test_navigation_cancelled_early_enough_to_stop_outside(fake):
    # 2026-11-09: cancelled once one second of driving at 0.40 m/s reached a zone, a Kachaka carrying a shelf took
    # 0.37 m to stop and ended 9 cm inside. Half a metre short of a zone at that speed is the time to cancel.
    nose_gap = 0.5
    for v, cancelled in ((0.1, 0), (0.4, 1)):
        r = fake(command="move_to_pose_command", pose=(ZONE.x1 - nose_gap - KachakaAdapter.body.x1, 0.0, 0.0))
        r.data["odom"]["v"] = v
        t = teleop.Teleop(r, zones=lambda: [ZONE])
        t._tick()
        assert r.cancelled == cancelled, v


def test_look_ahead_stops_where_the_command_ends(fake):
    # A route corner 25 cm ahead with the zone beyond it: the robot stops and turns there, no reason to cancel.
    r = fake(command="move_to_pose_command", pose=(-0.2, 0.0, 0.0))
    r.data["odom"]["v"] = 0.4
    t = teleop.Teleop(r, zones=lambda: [ZONE], nav_goal=lambda: (0.05, 0.0))
    t._tick()
    assert r.cancelled == 0


def test_turning_onto_the_next_leg_beside_a_zone_is_not_cancelled(fake):
    # A shelf move cancelled now and then at a route corner 0.65 m from a zone: turning at 0.9 rad/s onto the next
    # leg, the look-ahead went on turning past the leg's heading and swung the body into the zone.
    low = Zone(id="low", x1=3.5, y1=0.0, x2=4.5, y2=2.0)
    for goal, cancelled in (((5.65, 2.05), 0), (None, 1)):  # without the leg's end, the full turn is assumed
        r = fake(command="move_to_pose_command", pose=(3.6, 2.51, 0.09))
        r.data["odom"].update(v=0.3, w=-0.9)
        t = teleop.Teleop(r, zones=lambda: [low], nav_goal=lambda: goal)
        t._tick()
        assert r.cancelled == cancelled, goal
    r = fake(command="move_to_pose_command", pose=(3.6, 2.51, 0.09))  # turning away from the leg's end: no cap
    r.data["odom"].update(v=0.3, w=-0.9)
    t = teleop.Teleop(r, zones=lambda: [low], nav_goal=lambda: (5.0, 4.0))
    t._tick()
    assert r.cancelled == 1


def test_can_drive_away_after_being_stopped_next_to_a_zone(fake):
    # 2026-11-08: stopped 1 cm from a zone, every later command was cancelled at once: turning to leave swings a
    # corner over the edge. Grazing is allowed now; driving in is not.
    r = fake(command=None, pose=(0.153, 0.0, 0.0))  # nose 1 cm from the zone
    t = teleop.Teleop(r, zones=lambda: [ZONE])
    t._tick()
    r.data["status"]["command"] = "move_to_pose_command"
    r.data["odom"].update(v=0.0, w=1.0)  # turning on the spot: a front corner swings about 2 cm in
    t._tick()
    assert r.cancelled == 0
    r.data["odom"].update(v=0.4, w=0.0)  # straight in
    t._tick()
    assert r.cancelled == 1


def test_a_corner_already_over_the_edge_may_swing_while_turning_away(fake):
    # The second command after such a stop started with the nose 10 cm over the edge and was cancelled at once.
    r = fake(command=None, pose=(0.25, 0.0, 0.0))  # nose 8.7 cm into the zone
    t = teleop.Teleop(r, zones=lambda: [ZONE])
    t._tick()
    r.data["status"]["command"] = "move_to_pose_command"
    r.data["odom"].update(v=0.0, w=1.0)
    t._tick()
    assert r.cancelled == 0


def test_navigation_out_of_a_zone_is_allowed(fake):
    r = fake(command="move_to_pose_command", pose=(0.7, 0.0, 0.0))
    t = teleop.Teleop(r, zones=lambda: [ZONE])
    t._tick()
    r.data["pose"] = (0.9, 0.0, 0.0)
    t._tick()
    assert r.cancelled == 0


# ---------- emergency stop ----------

def test_emergency_stop_latches_until_released(fake):
    r = fake()
    t = drive(r, {"up": True})
    assert r.sent[-1][0] > 0
    t.emergency_stop("viewer")
    assert r.released == 1 and t.state().sent == (0.0, 0.0)
    sent_before = len(r.sent)
    for _ in range(5):
        t.set_keys("me", {"up": True})
        t._tick()
    assert len(r.sent) == sent_before and t.note.code == "estop_active"  # keys do nothing while stopped
    t.release_estop()
    assert t.note is None
    for _ in range(5):
        t.set_keys("me", {"up": True})
        t._tick()
    assert r.sent[-1][0] > 0


def test_no_speed_goes_out_after_an_emergency_stop_or_after_letting_go(fake):
    """A speed on its way as somebody stops: the end of manual control goes out after it, and nothing after that."""
    for stop in (lambda t: t.emergency_stop("viewer"), lambda t: t.drop("me")):
        r = fake()
        t = teleop.Teleop(r)
        t.take("me")
        order, going, let = [], threading.Event(), threading.Event()

        def send(v, w):
            going.set()
            let.wait(5)
            order.append("speed")
        r.set_velocity, r.release = send, lambda: order.append("release")
        t.set_keys("me", {"up": True})
        tick = threading.Thread(target=t._tick)
        tick.start()
        assert going.wait(5)
        stopping = threading.Thread(target=stop, args=(t,))
        stopping.start()
        time.sleep(0.1)
        let.set()
        tick.join(5)
        stopping.join(5)
        assert order == ["speed", "release"]
        # one worked out before the stop, and not yet sent
        assert t._send(0.2, 0.0) == (0.0, 0.0) and order == ["speed", "release"]


def test_an_emergency_stop_ends_steering_for_good(fake):
    r = fake()
    t = teleop.Teleop(r)
    assert t.start_steer(lambda now, odom: (0.2, 0.0))
    t._tick()
    t.emergency_stop("viewer")
    t.release_estop()
    n = len(r.sent)
    t._tick()
    assert len(r.sent) == n and t.steer_status() == (False, "steer_estop")


def test_a_command_that_runs_on_in_an_emergency_stop_is_cancelled_again(fake, monkeypatch):
    monkeypatch.setattr(teleop, "ESTOP_AGAIN_S", 0.05)
    r = fake()
    t = teleop.Teleop(r)
    t.emergency_stop("viewer")
    r.data["status"]["command"] = "move_to_pose_command"
    t._tick()
    time.sleep(0.1)
    t._tick()  # the first cancel was lost
    assert r.cancelled == 2
    r.data["status"]["command"] = None
    t._tick()
    r.data["status"]["command"] = "move_to_pose_command"  # another one, of the same kind
    t._tick()
    assert r.cancelled == 3


def test_emergency_stop_cancels_commands_the_robot_starts(fake):
    r = fake()
    t = teleop.Teleop(r)
    t.emergency_stop("viewer")
    r.data["status"]["command"] = "return_home_command"  # e.g. the robot's own auto homing
    t._tick()
    t._tick()
    assert r.cancelled == 1
