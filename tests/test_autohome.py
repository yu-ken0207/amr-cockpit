"""Low-battery return home."""
import time

from amr_cockpit import teleop
from amr_cockpit.autohome import AutoHomeWatch


from amr_cockpit.adapters.base import CommandResult


def low_battery(fake):
    r = fake()
    r.data["status"]["battery"] = 10
    calls = []
    t = teleop.Teleop(r)
    t.drove_at = time.time() - 120
    return r, t, calls


def watch(r, t, calls, busy=lambda: False):
    # the cockpit's way home: routed around keep-out zones, not the robot's own return_home
    return AutoHomeWatch(r, t, lambda: calls.append(1) or CommandResult(ok=True), busy=busy, threshold=15, idle_sec=60)


def test_goes_home_when_low_and_nobody_drives(fake):
    r, t, calls = low_battery(fake)
    w = watch(r, t, calls)
    w.check()
    assert calls == [1] and w.state.state == "sent"


def test_waits_while_someone_drives(fake):
    r, t, calls = low_battery(fake)
    t.drove_at = time.time()
    w = watch(r, t, calls)
    w.check()
    assert calls == [] and w.state.reason == "idle_wait"


def test_waits_while_a_route_is_being_driven(fake):
    # between two legs of a route the robot has no command of its own, but it is busy
    r, t, calls = low_battery(fake)
    w = watch(r, t, calls, busy=lambda: True)
    w.check()
    assert calls == [] and w.state.reason == "command_running"


def test_waits_the_idle_time_after_a_restart(fake):
    # 2026-11-08 on a real robot: the cockpit sent it home 6 s after a restart, without the idle wait.
    r, _, calls = low_battery(fake)
    w = watch(r, teleop.Teleop(r), calls)
    w.check()
    assert calls == [] and w.state.reason == "idle_wait"


def test_not_during_an_emergency_stop(fake):
    r, t, calls = low_battery(fake)
    t.emergency_stop("viewer")
    watch(r, t, calls).check()
    assert calls == []


# ---------- off the dock with nothing driving it; told what was done ----------
def away(fake, battery=80):
    """A robot off its dock, the watch over it with what it did kept: stood down, sent home, told."""
    r = fake()
    r.data["status"]["battery"] = battery
    t = teleop.Teleop(r)
    t.drove_at = time.time() - 3600
    did = []
    w = AutoHomeWatch(r, t, lambda: did.append("home") or CommandResult(ok=True), busy=lambda: bool(r.mode),
                      driving=lambda: False, stand_down=lambda why: did.append(f"stand_down {why}"),
                      kept=lambda: r.kept, tell=lambda kind, **what: did.append((kind, what.get("why"), what.get("tries"))),
                      threshold=20, idle_sec=60, away_sec=600, retry_sec=300, flat=10)
    r.mode, r.kept = None, None
    return r, t, w, did


def test_a_patrol_left_running_with_nothing_driving_is_stood_down_and_the_robot_goes_home(fake):
    # 2026-11-25: a patrol's route died between two stops; the patrol stayed "running" and the robot stood there
    r, _, w, did = away(fake)
    r.mode = "patrol_running"
    w.active_at = time.time() - 599
    w.check()
    assert did == []
    w.active_at = time.time() - 601
    w.check()
    assert did == ["stand_down idle", "home", ("going_home", "idle", None)]


def test_being_driven_is_not_left_standing(fake):
    for how in ("command", "speed", "hand"):
        r, t, w, did = away(fake)
        w.active_at = time.time() - 3600
        if how == "command":
            r.data["status"]["command"] = "move_to_pose"
        elif how == "speed":  # following somebody sends speeds: no command, no route
            r.data["odom"]["v"] = 0.2
        else:
            t.drove_at = time.time()
        w.check()
        assert did == [] and time.time() - w.active_at < 1, how


def test_parked_by_hand_it_goes_home_as_well_and_an_emergency_stop_keeps_it(fake):
    r, t, w, did = away(fake)
    w.active_at = time.time() - 601
    t.emergency_stop("viewer")
    w.check()
    assert did == []
    t.estop = None
    w.check()
    assert did[:2] == ["stand_down idle", "home"]


def test_the_sentry_by_somebody_lying_down_is_left_where_it_stands(fake):
    r, _, w, did = away(fake)
    w.active_at, r.kept = time.time() - 3600, "guarding"
    w.check()
    assert did == []


def test_low_on_battery_a_mode_is_stood_down_once_it_had_a_minute_to_end_by_itself(fake):
    r, _, w, did = away(fake, battery=20)
    r.mode = "patrol_running"
    w.check()
    assert did == [] and w.state.reason == "command_running"
    w.low_since = time.time() - 61
    w.check()
    assert did == ["stand_down battery", "home", ("going_home", "battery", None)] and w.state.state == "sent"


def test_low_on_battery_a_drive_home_already_under_way_is_left(fake):
    r, _, w, did = away(fake, battery=18)
    w.homing = lambda: True
    w.low_since = time.time() - 600
    w.check()
    assert did == []


def test_not_home_five_minutes_after_it_was_sent_it_is_sent_again_and_the_first_time_that_is_told(fake):
    r, _, w, did = away(fake)
    w.active_at = time.time() - 601
    w.check()
    del did[:]
    w.check()  # just sent: not again yet
    assert did == []
    w.tried_at = w.active_at = time.time() - 301
    w.check()
    assert did == [("home_failed", "idle", 1), "stand_down idle", "home"]
    del did[:]
    w.tried_at = w.active_at = time.time() - 301
    w.check()  # and again, which is not told each time (2026-12-02: forty messages in a night)
    assert did == ["stand_down idle", "home"] and w.tries == 3
    r.data["status"]["power"] = "charging"  # home: the next time off the dock starts afresh
    w.check()
    assert w.tries == 0


def test_nearly_flat_off_the_dock_is_told_once_even_under_an_emergency_stop(fake):
    r, t, w, did = away(fake, battery=9)
    t.emergency_stop("viewer")
    w.check()
    w.check()
    assert did == [("flat", None, None)]


def test_a_robot_that_does_not_answer_is_asked_nothing(fake):
    r, _, w, did = away(fake)
    w.active_at = time.time() - 3600
    r.get = lambda name: (time.time() - 60, r.data.get(name))  # its last word a minute old
    w.check()
    assert did == []


def test_asked_to_stay_it_stands_until_the_morning_or_the_dock_and_low_battery_still_takes_it_home(fake, tmp_path):
    r, _, w, did = away(fake)
    w.kept_in = tmp_path / "autohome.json"
    w.active_at = time.time() - 300
    w.check()
    assert did == [] and 295 <= w.view().away_in <= 300  # five minutes of the ten are left
    night = time.mktime((2026, 11, 26, 23, 0, 0, 0, 0, -1))
    w.stay(True, now=night)
    assert time.localtime(w.stay_until)[:5] == (2026, 11, 27, 6, 0)
    w.stay(True, now=night + 4 * 3600)  # asked at three in the morning: the same morning's six
    assert time.localtime(w.stay_until)[:5] == (2026, 11, 27, 6, 0)
    w.stay(True)
    w.active_at = time.time() - 3600
    w.check()
    assert did == [] and w.view().away_in is None and w.view().stay_until == w.stay_until
    again = AutoHomeWatch(r, teleop.Teleop(r), lambda: CommandResult(ok=True), kept_in=w.kept_in)
    assert again.stay_until == w.stay_until  # kept over a restart
    r.data["status"]["battery"] = 20  # low: home, asked to stay or not
    w.low_since = time.time() - 61
    w.check()
    assert did[:2] == ["stand_down battery", "home"]
    r.data["status"]["power"] = "charging"
    w.check()
    assert w.stay_until is None  # back on the dock, it is no longer asked
    w.stay(True)
    w.stay_until = time.time() - 1  # the morning has come
    r.data["status"].update(power="discharging", battery=80)
    w.check()
    assert w.stay_until is None


def test_each_round_of_the_watch_tells_systemd_it_is_alive(fake, tmp_path, monkeypatch):
    import socket

    from amr_cockpit import autohome
    heard = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    heard.bind(str(tmp_path / "notify"))
    heard.settimeout(5)
    monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "notify"))
    autohome.alive()
    assert heard.recv(64) == b"WATCHDOG=1"
    monkeypatch.delenv("NOTIFY_SOCKET")
    autohome.alive()  # not run by systemd: nothing, and no error
    heard.close()

