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
